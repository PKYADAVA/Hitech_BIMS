import axios, {
  AxiosError,
  AxiosInstance,
  AxiosResponse,
  InternalAxiosRequestConfig,
} from "axios";

import { API_BASE_URL, REQUEST_TIMEOUT_MS } from "@/config";
import { reportApiFailure, reportSlowRequest } from "@/monitoring";
import { phoneHeaders } from "./phone";
import { sessionRejected } from "./session";
import { defaultAdapter, singleFlight } from "./singleFlight";
import { tokenStore } from "./tokenStore";
import { ApiError, ApiErrorBody, Envelope, LoginResult } from "./types";

/**
 * The single axios instance for the whole app.
 *
 * Request interceptor  -> attaches `Authorization: Bearer <access>`.
 * Response interceptor -> on a 401 it performs a *single-flight* refresh
 *   (concurrent 401s share one refresh call), updates the stored tokens, and
 *   replays the original request. If the server rejects the refresh, it clears the
 *   session and notifies the app to route back to Login; a refresh that merely got
 *   no answer keeps the session. All other errors are normalized
 *   into an `ApiError` carrying the envelope's {code, message, fields}.
 */
export const http: AxiosInstance = axios.create({
  baseURL: API_BASE_URL,
  timeout: REQUEST_TIMEOUT_MS,
  headers: { "Content-Type": "application/json" },
  // Identical writes go out once: see singleFlight.ts.
  adapter: singleFlight(defaultAdapter()),
});

// --- session-expiry callback (registered by the auth store) --------------- //
let onSessionExpired: ((why?: string) => void) | null = null;
export function setSessionExpiredHandler(fn: (why?: string) => void): void {
  onSessionExpired = fn;
}

/** The server's reason when it refuses this phone (signed out, or the account is locked to another). */
function refusal(error: unknown): string | undefined {
  const response = (error as AxiosError<Envelope<unknown>> | undefined)?.response;
  return response?.status === 403 ? (response.data?.error as ApiErrorBody | undefined)?.message : undefined;
}

// --- request: attach bearer and say which phone ---------------------------- //
http.interceptors.request.use(async (config: InternalAxiosRequestConfig) => {
  for (const [name, value] of Object.entries(await phoneHeaders())) config.headers[name] = value;
  const token = tokenStore.getAccess();
  if (token) config.headers.Authorization = `Bearer ${token}`;
  // When it left, so a slow answer can be told from a fast one.
  (config as TimedConfig)._startedAt = Date.now();
  return config;
});

type TimedConfig = InternalAxiosRequestConfig & { _startedAt?: number };

/** How long a request took, if it was timed. */
function elapsed(config?: TimedConfig): number | undefined {
  return config?._startedAt ? Date.now() - config._startedAt : undefined;
}

// --- single-flight refresh ------------------------------------------------- //
let renewing: Promise<string> | null = null;

/** One renewal at a time: every caller that arrives while it is out shares it. */
function renewAccess(): Promise<string> {
  renewing ??= refreshAccessToken()
    .catch(async (error) => {
      // Signed out here, so once however many requests were waiting.
      if (sessionRejected(error)) {
        await tokenStore.clear();
        onSessionExpired?.(refusal(error));
      }
      throw error;
    })
    .finally(() => {
      renewing = null;
    });
  return renewing;
}

async function refreshAccessToken(): Promise<string> {
  const refresh = tokenStore.getRefresh();
  if (!refresh) throw new Error("No refresh token");

  // A bare axios call (no interceptors) avoids recursion on the refresh call.
  const resp = await axios.post<Envelope<{ access: string; refresh?: string }>>(
    `${API_BASE_URL}/auth/refresh`,
    { refresh },
    { timeout: REQUEST_TIMEOUT_MS, headers: await phoneHeaders() }
  );
  const data = resp.data.data;
  // Signed out, or signed in again, while this was out: the answer is not wanted.
  if (tokenStore.getRefresh() !== refresh) throw new Error("Session changed");
  await tokenStore.set(data.access, data.refresh);
  return data.access;
}

// --- response: envelope errors + auto refresh ------------------------------ //
http.interceptors.response.use(
  (response: AxiosResponse) => {
    // Reported for the administrator's diagnostics; never allowed to affect
    // the response (it only records, scrubbed, and swallows its own errors).
    reportSlowRequest({
      method: response.config?.method?.toUpperCase(), url: response.config?.url,
      status: response.status, durationMs: elapsed(response.config as TimedConfig),
    });
    return response;
  },
  async (error: AxiosError<Envelope<unknown>>) => {
    const original = error.config as InternalAxiosRequestConfig & { _retried?: boolean };
    const status = error.response?.status;

    reportApiFailure({
      method: original?.method?.toUpperCase(), url: original?.url, status,
      durationMs: elapsed(original as TimedConfig), code: error.code,
    });

    // Attempt one transparent refresh + replay on 401.
    if (status === 401 && original && !original._retried && tokenStore.getRefresh()) {
      original._retried = true;
      try {
        // A renewal that finished while this request was out has done the work.
        const held = tokenStore.getAccess();
        const access = held && original.headers.Authorization !== `Bearer ${held}`
          ? held : await renewAccess();
        original.headers.Authorization = `Bearer ${access}`;
        return http(original);
      } catch (refreshError) {
        if (!sessionRejected(refreshError)) {
          // No signal, a timeout or a server restarting: still signed in. Not
          // thrown as the 401, which callers take to mean the session is over.
          throw new ApiError({ code: "network_error", message: "Network error", fields: {} });
        }
      }
    }

    throw toApiError(error);
  }
);

function toApiError(error: AxiosError<Envelope<unknown>>): ApiError {
  const body = error.response?.data?.error as ApiErrorBody | undefined;
  if (body) return new ApiError(body, error.response?.status);
  return new ApiError(
    { code: "network_error", message: error.message || "Network error", fields: {} },
    error.response?.status
  );
}

/** Login hits the token endpoint directly (no bearer yet). */
export async function requestLogin(username: string, password: string): Promise<LoginResult> {
  const resp = await http.post<Envelope<LoginResult>>("/auth/login", { username, password });
  return resp.data.data;
}
