import Constants from "expo-constants";
import * as Device from "expo-device";
import * as Notifications from "expo-notifications";
import { Platform } from "react-native";

import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import { storage } from "@/storage";

/** What this phone registered as, so that signing out can take it back. */
const TOKEN_KEY = "bims_push_token";
export const savedPushToken = () => storage.get(TOKEN_KEY);

// How notifications appear while the app is foregrounded.
Notifications.setNotificationHandler({
  handleNotification: async () => ({
    shouldShowBanner: true,
    shouldShowList: true,
    shouldPlaySound: true,
    shouldSetBadge: false,
  }),
});

/**
 * Ask permission, get the Expo push token, and register it with the backend.
 * Safe on simulators / Expo Go (returns null instead of throwing) — real push
 * requires the standalone build.
 */
export async function registerForPush(): Promise<string | null> {
  try {
    if (!Device.isDevice) return null;

    if (Platform.OS === "android") {
      // Only a high-importance channel drops down over the screen. The id is
      // the one the server names (notification/push.py). Android fixes a
      // channel's importance when it is created, so a change needs a new id.
      await Notifications.setNotificationChannelAsync("alerts", {
        name: "Alerts",
        importance: Notifications.AndroidImportance.HIGH,
      });
    }

    let status = (await Notifications.getPermissionsAsync()).status;
    if (status !== "granted") {
      status = (await Notifications.requestPermissionsAsync()).status;
    }
    if (status !== "granted") return null;

    const projectId =
      (Constants.expoConfig?.extra as { eas?: { projectId?: string } } | undefined)?.eas
        ?.projectId;
    const tokenResp = await Notifications.getExpoPushTokenAsync(
      projectId ? { projectId } : undefined
    );
    const token = tokenResp.data;
    await http.post("/devices/register", { token, platform: Platform.OS });
    await storage.set(TOKEN_KEY, token);
    return token;
  } catch {
    return null;
  }
}

export interface PushTestResult {
  sent: number;
  status?: number;
  error?: string;
}

/** Trigger a test push to the current user's devices. */
export async function sendTestPush(): Promise<PushTestResult> {
  const resp = await http.post<Envelope<PushTestResult>>("/devices/test", {});
  return resp.data.data;
}
