/**
 * What keeps someone signed in when the server cannot be reached.
 *
 * Kept apart from the HTTP client so the rule and the saved profile can be used
 * (and tested) without it.
 */
import AsyncStorage from "@react-native-async-storage/async-storage";

import { AuthUser } from "./types";

const USER_KEY = "bims.user";

/**
 * True only when the server itself turned the session down, with a 401 or a 403
 * of its own. A dead signal, a timeout, a busy or restarting server and a
 * proxy's error page are not that.
 * Takes an axios error (the token refresh) or an ApiError.
 */
export function sessionRejected(error: unknown): boolean {
  const e = error as {
    status?: number;
    code?: string;
    response?: { status?: number; data?: { error?: unknown } };
  } | null | undefined;
  const status = e?.response?.status ?? e?.status;
  if (status === 401) return true;
  const ours = e?.response ? !!e.response.data?.error : e?.code !== "network_error";
  return status === 403 && ours;
}

export async function saveUser(user: AuthUser): Promise<void> {
  await AsyncStorage.setItem(USER_KEY, JSON.stringify(user)).catch(() => {});
}

export async function savedUser(): Promise<AuthUser | null> {
  try {
    return JSON.parse((await AsyncStorage.getItem(USER_KEY)) ?? "null");
  } catch {
    return null;
  }
}

export async function forgetUser(): Promise<void> {
  await AsyncStorage.removeItem(USER_KEY).catch(() => {});
}
