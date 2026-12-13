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
 * restart. The restart is mandatory: the box cannot be put off or closed, so every phone moves to the
 * new version as soon as it has it.
 *
 * It does nothing in development, in Expo Go, or in a build made without updates: ``Updates.isEnabled``
 * is false there. It never touches the sideload prompt (UpdateGate), which is for a new APK; this is
 * for the JavaScript inside the one already installed.
 */
export function OtaGate() {
  const { isUpdatePending } = Updates.useUpdates();
  const [failed, setFailed] = useState(false);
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

  if (!Updates.isEnabled || !isUpdatePending) return null;

  return (
    // The Back button asks to close the box; nothing answers, so it stays.
    <Modal visible transparent animationType="fade" statusBarTranslucent onRequestClose={() => {}}>
      <View style={styles.overlay}>
        <View style={styles.card}>
          <AppIcon name="cloud-download-outline" size={36} color={colors.tint} />
          <Text style={styles.title}>Update ready</Text>
          <Text style={styles.body}>
            {failed
              ? "The restart did not start. Close the app completely and open it again."
              : "An improvement to Hitech BIMS has been downloaded. Restart to continue. Anything typed on a "
                + "form and not yet saved will need entering again."}
          </Text>
          <Pressable style={[styles.button, { backgroundColor: colors.tint }]} onPress={() => Updates.reloadAsync().catch(() => setFailed(true))}
            accessibilityRole="button">
            <Text style={styles.buttonText}>Restart now</Text>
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
}));
