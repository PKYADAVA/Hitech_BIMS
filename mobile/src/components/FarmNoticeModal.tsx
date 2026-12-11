import React from "react";
import { Modal, Pressable, Text, View } from "react-native";

import { NOTICE_TITLE, splitNotice } from "@/domain/entryPosition";
import { AppIcon } from "./AppIcon";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";

/**
 * The "this farm has no position on file" pop-up: a medium card with an icon,
 * what is wrong, a tinted What-to-do box, and one OK button. It replaces the
 * stock system alert, which stretched the whole message into one tall block.
 */
export function FarmNoticeModal({
  notice,
  onClose,
}: {
  notice: string | null;
  onClose: () => void;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  if (!notice) return null;
  const { headline, steps } = splitNotice(notice);

  return (
    <Modal visible transparent animationType="fade" statusBarTranslucent onRequestClose={onClose}>
      <View style={styles.overlay}>
        <View style={styles.card} accessibilityViewIsModal>
          <View style={styles.iconWrap}>
            <AppIcon name="map-marker-off-outline" size={26} color={colors.warning} />
          </View>
          <Text style={styles.title}>{NOTICE_TITLE}</Text>
          <Text style={styles.headline}>{headline}</Text>
          {steps ? (
            <View style={styles.steps}>
              <Text style={styles.stepsLabel}>WHAT TO DO</Text>
              <Text style={styles.stepsText}>{steps}</Text>
            </View>
          ) : null}
          <Pressable style={styles.button} onPress={onClose} accessibilityRole="button">
            <Text style={styles.buttonText}>OK</Text>
          </Pressable>
        </View>
      </View>
    </Modal>
  );
}

const useStyles = makeStyles((colors) => ({
  overlay: {
    flex: 1, backgroundColor: "rgba(0,0,0,0.55)", alignItems: "center", justifyContent: "center",
    padding: spacing.lg,
  },
  card: {
    width: "100%", maxWidth: 340, backgroundColor: colors.surface, borderRadius: radius.lg,
    padding: spacing.lg, alignItems: "center", gap: spacing.sm,
  },
  iconWrap: {
    width: 48, height: 48, borderRadius: 24, backgroundColor: colors.warningLight,
    alignItems: "center", justifyContent: "center",
  },
  title: { ...type.h3, color: colors.text, textAlign: "center" },
  headline: { ...type.body, color: colors.text, textAlign: "center" },
  steps: {
    alignSelf: "stretch", backgroundColor: colors.surfaceAlt, borderRadius: radius.md,
    padding: spacing.sm, gap: 2,
  },
  stepsLabel: { ...type.caption, color: colors.textMuted, fontWeight: "700", letterSpacing: 0.6 },
  stepsText: { ...type.caption, color: colors.text },
  button: {
    alignSelf: "stretch", alignItems: "center", backgroundColor: colors.tint,
    borderRadius: radius.md, paddingVertical: spacing.sm, marginTop: spacing.xs,
  },
  buttonText: { ...type.title, color: colors.onDark },
}));
