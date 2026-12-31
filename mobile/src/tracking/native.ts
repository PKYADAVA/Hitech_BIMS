/**
 * Route recording needs a native module that older installs do not have. An
 * over-the-air update reaches those phones too, so nothing here may import it
 * unless the phone actually carries it.
 */
import { requireOptionalNativeModule } from "expo";
import { Linking, Platform } from "react-native";

export const ROUTE_TASK = "bims-route-recording";

export const TRACKING_SUPPORTED =
  Platform.OS === "android" && !!requireOptionalNativeModule("ExpoTaskManager");

export function taskManager(): typeof import("expo-task-manager") {
  return require("expo-task-manager");
}

/** True while Android may still stop this app in the background to save battery. */
export async function batteryRestricted(): Promise<boolean> {
  if (!requireOptionalNativeModule("ExpoBattery")) return false;
  try {
    const Battery: typeof import("expo-battery") = require("expo-battery");
    return await Battery.isBatteryOptimizationEnabledAsync();
  } catch {
    return false;
  }
}

/**
 * The phone's own list of apps Android may stop to save battery: one screen from
 * the switch (Don't optimize / Unrestricted). It needs no permission and no new
 * build. A phone without that page gets the app's general settings instead.
 */
export async function openBatterySettings(): Promise<void> {
  try {
    const IntentLauncher = await import("expo-intent-launcher");
    await IntentLauncher.startActivityAsync("android.settings.IGNORE_BATTERY_OPTIMIZATION_SETTINGS");
    return;
  } catch {
    // An older install without the launcher, or a phone without that page.
  }
  await Linking.openSettings();
}

export async function batteryPercent(): Promise<number | null> {
  if (!requireOptionalNativeModule("ExpoBattery")) return null;
  try {
    const Battery: typeof import("expo-battery") = require("expo-battery");
    const level = await Battery.getBatteryLevelAsync();
    return level < 0 ? null : Math.round(level * 100);
  } catch {
    return null;
  }
}
