/**
 * Android's "Physical activity" permission. With it the recording service turns
 * GPS off while the phone is still (scripts/BimsMotion.kt); without it GPS just
 * stays on, so a refusal is never chased.
 */
import { isRunningInExpoGo } from "expo";
import { AppState, PermissionsAndroid, Platform } from "react-native";

import { withPrivilegedUI } from "@/lockSuppress";

let asked = false;

/** Once per run of the app, and only while it is in front to show the prompt. */
export async function askForMotion(): Promise<void> {
  if (asked || Platform.OS !== "android" || Number(Platform.Version) < 29 || isRunningInExpoGo()
    || AppState.currentState !== "active") return;
  asked = true;
  try {
    const permission = PermissionsAndroid.PERMISSIONS.ACTIVITY_RECOGNITION;
    if (await PermissionsAndroid.check(permission)) return;
    await withPrivilegedUI(() => PermissionsAndroid.request(permission));
  } catch {
    // GPS stays on.
  }
}
