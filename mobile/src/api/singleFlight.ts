import axios, { AxiosAdapter, AxiosResponse, InternalAxiosRequestConfig } from "axios";

/**
 * One identical write at a time.
 *
 * A Save button greys out only once React has drawn it, and a second tap in
 * that gap used to start a second save. Every save carries its own
 * idempotency key, so the server saw two different requests and filed the
 * entry twice — on every tab, since every tab saves the same way.
 *
 * This sits under every request the app makes. A write that is identical to
 * one already out (same method, address and body) shares that one request
 * instead of sending another, and for a few seconds after it succeeded a
 * repeat is answered with the same result — the window in which a late tap
 * lands while the screen is closing. A failed write is forgotten at once, so
 * correcting the form and saving again always sends.
 */

/** How long an identical repeat of a write that worked is answered from memory. */
export const REPEAT_WINDOW_MS = 3000;

const UNSAFE = new Set(["post", "put", "patch", "delete"]);

/** Never held: signing in and out are not forms, and a repeat there means a new session. */
const NEVER = /\/auth\//;

const held = new Map<string, Promise<unknown>>();

/** Run `work` once for `key`: callers arriving while it runs, or just after it worked, share it. */
export function shareOnce<T>(key: string, work: () => Promise<T>): Promise<T> {
  const existing = held.get(key);
  if (existing) return existing as Promise<T>;
  const promise: Promise<T> = work().then(
    (value) => {
      setTimeout(() => { if (held.get(key) === promise) held.delete(key); }, REPEAT_WINDOW_MS);
      return value;
    },
    (error) => {
      if (held.get(key) === promise) held.delete(key);
      throw error;
    });
  held.set(key, promise);
  return promise;
}

/** The identity of a write, or null when it cannot be compared (a file upload). */
export function writeKey(config: InternalAxiosRequestConfig): string | null {
  const method = (config.method ?? "get").toLowerCase();
  if (!UNSAFE.has(method)) return null;
  const url = `${config.baseURL ?? ""}${config.url ?? ""}`;
  if (NEVER.test(url)) return null;
  // A queued entry replaying has its own key and is judged by it; two that
  // happen to read alike are two entries the person filed.
  if (config.headers?.get?.("X-Sync-Origin")) return null;
  const data = config.data;
  if (data != null && typeof data !== "string") return null;   // FormData, blobs
  return `${method} ${url} ${data ?? ""}`;
}

/** Wrap an adapter so identical writes are sent once. */
export function singleFlight(base: AxiosAdapter): AxiosAdapter {
  return (config) => {
    const key = writeKey(config);
    if (key === null) return base(config);

    return shareOnce(key, () => base(config));
  };
}

/** The adapter axios would have used, for wrapping. */
export function defaultAdapter(): AxiosAdapter {
  return axios.getAdapter(axios.defaults.adapter);
}

/** Forget everything held. Tests, and signing out. */
export function clearHeld(): void {
  held.clear();
}
