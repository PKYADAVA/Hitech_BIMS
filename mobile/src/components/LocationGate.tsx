import * as Location from "expo-location";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { AppState, BackHandler, Modal, Platform, Pressable, Text, View } from "react-native";

import { useAttendance } from "@/attendance/useAttendance";
import { isPunchedIn } from "@/attendance/tripGate";
import { openLocationSettings } from "@/capture";
import { REQUIRE_LOCATION } from "@/config";
import { withPrivilegedUI } from "@/lockSuppress";
import { LOCATION_COPY, LocationNeed, locationNeed, SHIFT_LOCATION_COPY } from "@/permissions/locationGate";
import { useAuthStore } from "@/store/authStore";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";
import { AppIcon } from "./AppIcon";

/** How often the phone is asked whether location is still on: quick while the
 *  screen is up (so it clears the moment it is switched on), slow otherwise. */
const WHILE_BLOCKED_MS = 2000;
const WHILE_OK_MS = 15000;

/**
 * Keeps the app unusable until the phone's location is switched on and allowed.
 *
 * Every entry is stamped with where it was made, so a phone that cannot say
 * where it is cannot be used for the work. Only for a signed-in user (the
 * sign-in screen needs no location) and never on the web build, where the
 * browser's own prompt applies. There is no way past it but to fix the cause,
 * and it opens by itself again if location is switched off later.
 */
export function LocationGate() {
  const signedIn = useAuthStore((s) => s.status === "signedIn");
  const linked = useAuthStore((s) => !!s.user?.employee);
  // While punched in, Location off blocks even a build that does not otherwise ask.
  const { data } = useAttendance(signedIn && linked);
  const onShift = signedIn && isPunchedIn(data, new Date());
  const active = (REQUIRE_LOCATION || onShift) && signedIn && Platform.OS !== "web";
  const [need, setNeed] = useState<LocationNeed>("ok");
  const busy = useRef(false);
  const styles = useStyles();
  const { colors } = useTheme();

  const check = useCallback(async () => {
    try {
      const [perm, services] = await Promise.all([
        Location.getForegroundPermissionsAsync(),
        Location.hasServicesEnabledAsync(),
      ]);
      setNeed(locationNeed(perm, services));
    } catch {
      // A phone that cannot answer is not one this can do anything about.
      setNeed("ok");
    }
  }, []);

  useEffect(() => {
    if (!active) {
      setNeed("ok");
      return;
    }
    check();
    const timer = setInterval(check, need === "ok" ? WHILE_OK_MS : WHILE_BLOCKED_MS);
    const sub = AppState.addEventListener("change", (state) => {
      if (state === "active") check();
    });
    return () => {
      clearInterval(timer);
      sub.remove();
    };
  }, [active, need, check]);

  const fix = async () => {
    if (busy.current || need === "ok") return;
    busy.current = true;
    try {
      // Each of these leaves the app (a system dialog, or the settings screen),
      // which must not read as the app being put away and trip the App Lock.
      await withPrivilegedUI(async () => {
        if (need === "ask") {
          await Location.requestForegroundPermissionsAsync();
        } else if (need === "precise") {
          // Android lets the app ask once more to upgrade Approximate to Precise;
          // if it will not (or the answer is still Approximate), the app's own
          // settings page is the place to change it.
          const again = await Location.requestForegroundPermissionsAsync();
          if (again.android?.accuracy !== "fine") {
            const { Linking } = await import("react-native");
            await Linking.openSettings();
          }
        } else if (need === "services") {
          try {
            // Android's own "turn on location" dialog, one tap, no settings trip.
            await Location.enableNetworkProviderAsync();
          } catch {
            await openLocationSettings();
          }
        } else {
          const { Linking } = await import("react-native");
          await Linking.openSettings();
        }
      });
    } catch {
      // Declined or cancelled: the gate simply stays up.
    } finally {
      busy.current = false;
      check();
    }
  };

  if (!active || need === "ok") return null;
  const shiftOff = onShift && need === "services";
  const copy = shiftOff ? SHIFT_LOCATION_COPY : LOCATION_COPY[need];
  return (
    <Modal visible transparent={false} animationType="fade" statusBarTranslucent onRequestClose={() => {}}>
      <View style={styles.screen}>
        <View style={styles.card}>
          <AppIcon name="crosshairs-gps" size={44} color={colors.tint} />
          <Text style={styles.title}>{shiftOff ? SHIFT_LOCATION_COPY.title : "Location is required"}</Text>
          <Text style={styles.body}>{copy.body}</Text>
          <Pressable style={styles.button} onPress={fix} accessibilityRole="button">
            <AppIcon name="map-marker-radius-outline" size={18} color={colors.onDark} />
            <Text style={styles.buttonText}>{copy.button}</Text>
          </Pressable>
          {/* Android closes the app; iOS does not allow an app to quit itself, so
              there the button is left out and the user leaves the usual way. */}
          {Platform.OS === "android" ? (
            <Pressable style={styles.cancel} onPress={() => BackHandler.exitApp()} accessibilityRole="button">
              <Text style={styles.cancelText}>Cancel</Text>
            </Pressable>
          ) : null}
          <Text style={styles.note}>This screen closes by itself once location is on.</Text>
        </View>
      </View>
    </Modal>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: {
    flex: 1, backgroundColor: colors.bg, alignItems: "center", justifyContent: "center",
    padding: spacing.lg,
  },
  card: {
    width: "100%", maxWidth: 380, backgroundColor: colors.surface, borderRadius: radius.lg,
    padding: spacing.xl, alignItems: "center", gap: spacing.md,
  },
  title: { ...type.h3, color: colors.text },
  body: { ...type.body, color: colors.textMuted, textAlign: "center" },
  button: {
    flexDirection: "row", alignItems: "center", gap: spacing.xs,
    backgroundColor: colors.tint, borderRadius: radius.md,
    paddingVertical: spacing.sm, paddingHorizontal: spacing.lg, marginTop: spacing.sm,
  },
  buttonText: { ...type.title, color: colors.onDark },
  cancel: {
    borderWidth: 1, borderColor: colors.border, borderRadius: radius.md,
    paddingVertical: spacing.sm, paddingHorizontal: spacing.xl,
  },
  cancelText: { ...type.title, color: colors.textMuted },
  note: { ...type.caption, color: colors.textFaint, textAlign: "center" },
}));
