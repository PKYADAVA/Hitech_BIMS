import { onlineManager } from "@tanstack/react-query";
import * as Notifications from "expo-notifications";
import { useEffect } from "react";
import { AppState } from "react-native";

import { isAttendancePush } from "@/domain/alertTarget";
import { useAuthStore } from "@/store/authStore";

import { watchInExpoGo } from "./events";
import { refreshRouteRecording, sendRoute, stopRouteRecording, useRouteStore } from "./routeRecording";

/** Keeps route recording in step with the signed-in person. Draws nothing. */
export function RouteRecorder() {
  const user = useAuthStore((s) => (s.status === "signedIn" && s.user ? String(s.user.id) : null));
  const state = useRouteStore((s) => s.state);
  const signedOut = useAuthStore((s) => s.status === "signedOut");

  // Also covers a session that expired on its own, not just the Sign out button.
  useEffect(() => {
    if (signedOut) void stopRouteRecording().catch(() => {});
  }, [signedOut]);

  useEffect(() => {
    if (!user) return;
    void refreshRouteRecording(user);
    const listener = AppState.addEventListener("change", (next) => {
      if (next === "active") void refreshRouteRecording(user);
    });
    // Back on the network: send what was kept, a saved punch out first.
    const reconnected = onlineManager.subscribe((online) => {
      if (online) void refreshRouteRecording(user);
    });
    // A Punch In or Out made on the website: do not wait for the app to be reopened.
    const punched = Notifications.addNotificationReceivedListener((received) => {
      if (isAttendancePush(received.request.content.data)) void refreshRouteRecording(user);
    });
    return () => {
      listener.remove();
      reconnected();
      punched.remove();
    };
  }, [user]);

  // While recording with the app open, do not wait for the next point to retry.
  useEffect(() => {
    if (!user || state !== "on") return;
    const timer = setInterval(() => void sendRoute(user), 60000);
    const unwatch = watchInExpoGo(user);
    return () => {
      clearInterval(timer);
      unwatch();
    };
  }, [user, state]);

  return null;
}
