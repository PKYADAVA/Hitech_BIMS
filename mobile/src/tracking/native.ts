/**
 * Route recording needs a native module that older installs do not have. An
 * over-the-air update reaches those phones too, so nothing here may import it
 * unless the phone actually carries it.
 */
import { requireOptionalNativeModule } from "expo";
import { Platform } from "react-native";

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
