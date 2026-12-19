import * as Device from "expo-device";
import * as Notifications from "expo-notifications";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { AppState, Linking, Platform, Pressable, Text, View } from "react-native";

import { withPrivilegedUI } from "@/lockSuppress";
import { NOTIFICATION_COPY, NotificationNeed, notificationNeed } from "@/permissions/notificationGate";
import { registerForPush } from "@/push";
import { useAuthStore } from "@/store/authStore";
import { makeStyles, spacing, type } from "@/theme";

/**
 * A bar above every screen when the phone has notifications switched off, so
 * the person knows they will miss alerts and can turn them on from here.
 *
 * Only for a signed-in user on a real phone (Expo Go, simulators and the web
 * build cannot take a push). It is a notice, not a gate: the cross hides it for
 * this run of the app, and it clears by itself once notifications are allowed.
 */
/** The phone's notification page for this app, not the long general app page: one screen to the switch. */
async function openNotificationSettings(): Promise<void> {
  if (Platform.OS === "android") {
    try {
      const Application = await import("expo-application");
      const IntentLauncher = await import("expo-intent-launcher");
      await IntentLauncher.startActivityAsync("android.settings.APP_NOTIFICATION_SETTINGS", {
        extra: { "android.provider.extra.APP_PACKAGE": Application.applicationId },
      });
      return;
    } catch {
      // An older phone without that page: the app's general settings still reach it.
    }
  }
  await Linking.openSettings();
}

export function NotificationNotice() {
  const signedIn = useAuthStore((s) => s.status === "signedIn");
  const active = signedIn && Device.isDevice && Platform.OS !== "web";
  const [need, setNeed] = useState<NotificationNeed>("ok");
  const [hidden, setHidden] = useState(false);
  const busy = useRef(false);
  const wasOff = useRef(false);
  const styles = useStyles();

  const check = useCallback(async () => {
    try {
      const perm = await Notifications.getPermissionsAsync();
      const next = notificationNeed(perm);
      setNeed(next);
      // Allowed just now, from here or the phone's settings: register it now
      // rather than waiting for the next sign-in.
      if (next === "ok" && wasOff.current) void registerForPush();
      wasOff.current = next !== "ok";
    } catch {
      setNeed("ok");
    }
  }, []);

  useEffect(() => {
    if (!active) {
      setNeed("ok");
      return;
    }
    check();
    const sub = AppState.addEventListener("change", (state) => {
      if (state === "active") check();
    });
    return () => sub.remove();
  }, [active, check]);

  const fix = async () => {
    if (busy.current || need === "ok") return;
    busy.current = true;
    try {
      // A system dialog or the settings screen, either of which must not read
      // as the app being put away and trip the App Lock.
      await withPrivilegedUI(async () => {
        if (need === "ask") await Notifications.requestPermissionsAsync();
        else await openNotificationSettings();
      });
    } catch {
      // Declined or cancelled: the notice stays.
    } finally {
      busy.current = false;
      check();
    }
  };

  if (!active || need === "ok" || hidden) return null;
  return (
    <View style={styles.bar}>
      <Text style={styles.text} numberOfLines={2}>{NOTIFICATION_COPY.message}</Text>
      <Pressable onPress={fix} accessibilityRole="button" hitSlop={8}>
        <Text style={styles.action}>
          {need === "ask" ? NOTIFICATION_COPY.ask : NOTIFICATION_COPY.settings}
        </Text>
      </Pressable>
      <Pressable onPress={() => setHidden(true)} accessibilityRole="button" accessibilityLabel="Hide"
        hitSlop={10}>
        <Text style={styles.close}>✕</Text>
      </Pressable>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  bar: {
    flexDirection: "row", alignItems: "center", gap: spacing.md,
    backgroundColor: colors.warningLight,
    paddingVertical: spacing.xs, paddingHorizontal: spacing.md,
  },
  text: { ...type.caption, color: "#8a5a00", fontWeight: "700", flex: 1 },
  action: { ...type.caption, color: colors.tint, fontWeight: "800", textDecorationLine: "underline" },
  close: { ...type.caption, color: "#8a5a00", fontWeight: "800" },
}));
