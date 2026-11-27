import * as Updates from "expo-updates";
import React, { useEffect, useRef, useState } from "react";
import { AppState, Modal, Pressable, Text, View } from "react-native";

import { makeStyles, radius, spacing, type, useTheme } from "@/theme";
import { AppIcon } from "./AppIcon";

/** How long to leave between checks while the app stays open. */
const RECHECK_MS = 30 * 60 * 1000;

/**
 * The over-the-air update prompt.
 *
 * A published update (see OTA.md) is downloaded in the background - at launch by the update library,
 * and again whenever the app comes back to the front after a while - and is only ever applied by a
 * restart. This asks for that restart, so it never lands in the middle of a half-filled form: "Later"
 * leaves the current screen alone until the next launch.
 *
 * It does nothing in development, in Expo Go, or in a build made without updates: ``Updates.isEnabled``
 * is false there. It never touches the sideload prompt (UpdateGate), which is for a new APK; this is
 * for the JavaScript inside the one already installed.
 */
export function OtaGate() {
  const { isUpdatePending } = Updates.useUpdates();
  const [later, setLater] = useState(false);
  const lastCheck = useRef(0);
  const styles = useStyles();
  const { colors } = useTheme();

  useEffect(() => {
    if (!Updates.isEnabled) return;
    const check = async () => {
      if (Date.now() - lastCheck.current < RECHECK_MS) return;
      lastCheck.current = Date.now();
      try {
        const found = await Updates.checkForUpdateAsync();
        if (found.isAvailable) await Updates.fetchUpdateAsync();
      } catch {
        // No signal, or the host is unreachable: try again next time. Never a reason to bother the user.
      }
    };
    const sub = AppState.addEventListener("change", (state) => { if (state === "active") check(); });
    return () => sub.remove();
  }, []);

  if (!Updates.isEnabled || !isUpdatePending || later) return null;

  return (
    <Modal visible transparent animationType="fade" statusBarTranslucent>
      <View style={styles.overlay}>
        <View style={styles.card}>
          <AppIcon name="cloud-download-outline" size={36} color={colors.tint} />
          <Text style={styles.title}>Update ready</Text>
          <Text style={styles.body}>
            An improvement to Hitech BIMS has been downloaded. Restart to start using it. Anything not yet
            saved on a form will be lost, so finish what you are entering first if you are mid-way.
          </Text>
          <Pressable style={[styles.button, { backgroundColor: colors.tint }]} onPress={() => Updates.reloadAsync()}
            accessibilityRole="button">
            <Text style={styles.buttonText}>Restart now</Text>
          </Pressable>
          <Pressable style={styles.later} onPress={() => setLater(true)} accessibilityRole="button">
            <Text style={[styles.laterText, { color: colors.textMuted }]}>Later</Text>
          </Pressable>
        </View>
      </View>
    </Modal>
  );
}

const useStyles = makeStyles(() => ({
  overlay: { flex: 1, backgroundColor: "rgba(0,0,0,0.5)", alignItems: "center", justifyContent: "center", padding: spacing.lg },
  card: { width: "100%", maxWidth: 380, borderRadius: radius.lg, padding: spacing.lg, alignItems: "center", gap: spacing.md,
    backgroundColor: "#fff" },
  title: { ...type.h3, color: "#0f172a" },
  body: { ...type.body, color: "#475569", textAlign: "center" },
  button: { alignSelf: "stretch", paddingVertical: spacing.md, borderRadius: radius.md, alignItems: "center" },
  buttonText: { color: "#fff", fontWeight: "700" },
  later: { paddingVertical: spacing.sm },
  laterText: { fontWeight: "600" },
}));
