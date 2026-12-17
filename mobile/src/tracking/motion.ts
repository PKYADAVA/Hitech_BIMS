/**
 * Android's "Physical activity" permission. With it the recording service turns
 * GPS off while the phone is still (scripts/BimsMotion.kt); without it GPS just
 * stays on, so a refusal is never chased.
 */
import { isRunningInExpoGo } from "expo";
import { AppState, PermissionsAndroid, Platform } from "react-native";

import { withPrivilegedUI } from "@/lockSuppress";

let asked = false;

const applies = () =>
  Platform.OS === "android" && Number(Platform.Version) >= 29 && !isRunningInExpoGo();

/**
 * Whether the permission is given. Null where there is no such permission, or where it has not
 * been given and has not been asked for yet: that is not a refusal.
 */
export async function motionAllowed(): Promise<boolean | null> {
  if (!applies()) return null;
  try {
    if (await PermissionsAndroid.check(PermissionsAndroid.PERMISSIONS.ACTIVITY_RECOGNITION)) return true;
  } catch {
    return null;
  }
  return asked ? false : null;
}

/** Once per run of the app, and only while it is in front to show the prompt. */
export async function askForMotion(): Promise<void> {
  if (asked || !applies() || AppState.currentState !== "active") return;
  asked = true;
  try {
    const permission = PermissionsAndroid.PERMISSIONS.ACTIVITY_RECOGNITION;
    if (await PermissionsAndroid.check(permission)) return;
    await withPrivilegedUI(() => PermissionsAndroid.request(permission));
  } catch {
    // GPS stays on.
  }
}
