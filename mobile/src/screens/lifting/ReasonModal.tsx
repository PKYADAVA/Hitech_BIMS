import React, { useEffect, useState } from "react";
import { KeyboardAvoidingView, Modal, Platform, Pressable, Text, TextInput, View } from "react-native";

import { makeStyles, radius, spacing, type, useTheme } from "@/theme";

/**
 * A reason that must be written before something is done — the website's Reopen box. Confirm stays
 * greyed until there is something typed; Cancel and the back button close it with no answer.
 */
export function ReasonModal({ open, title, message, confirmLabel, danger, onSubmit, onClose }: {
  open: boolean;
  title: string;
  message?: string;
  confirmLabel: string;
  /** A destructive action reads in red rather than amber. */
  danger?: boolean;
  onSubmit: (reason: string) => void;
  onClose: () => void;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  const [text, setText] = useState("");
  useEffect(() => { if (open) setText(""); }, [open]);
  const reason = text.trim();

  return (
    <Modal visible={open} transparent animationType="fade" statusBarTranslucent onRequestClose={onClose}>
      <KeyboardAvoidingView style={styles.overlay} behavior={Platform.OS === "ios" ? "padding" : undefined}>
        <View style={styles.card} accessibilityViewIsModal>
          <Text style={styles.title}>{title}</Text>
          {message ? <Text style={styles.message}>{message}</Text> : null}
          <TextInput
            value={text} onChangeText={setText} multiline maxLength={200} autoFocus
            placeholder="Reason (required)" placeholderTextColor={colors.textFaint}
            accessibilityLabel="Reason" style={styles.input}
          />
          <View style={styles.buttons}>
            <Pressable style={[styles.button, styles.secondary]} onPress={onClose} accessibilityRole="button">
              <Text style={styles.secondaryText}>Close</Text>
            </Pressable>
            <Pressable style={[styles.button, styles.primary, danger && { backgroundColor: colors.danger }, !reason && { opacity: 0.4 }]} disabled={!reason}
                       onPress={() => onSubmit(reason)} accessibilityRole="button" accessibilityLabel={confirmLabel}>
              <Text style={styles.primaryText}>{confirmLabel}</Text>
            </Pressable>
          </View>
        </View>
      </KeyboardAvoidingView>
    </Modal>
  );
}

const useStyles = makeStyles((colors) => ({
  overlay: { flex: 1, backgroundColor: "rgba(0,0,0,0.45)", alignItems: "center", justifyContent: "center", padding: spacing.lg },
  card: { width: "100%", maxWidth: 420, backgroundColor: colors.surface, borderRadius: radius.lg, padding: spacing.lg, gap: spacing.sm },
  title: { ...type.h3, color: colors.text },
  message: { ...type.body, color: colors.textMuted },
  input: {
    minHeight: 80, textAlignVertical: "top", borderWidth: 1, borderColor: colors.borderStrong, borderRadius: radius.md,
    padding: spacing.sm, color: colors.text, backgroundColor: colors.surface,
  },
  buttons: { flexDirection: "row", gap: spacing.sm, marginTop: spacing.xs },
  button: { flex: 1, height: 46, borderRadius: radius.md, alignItems: "center", justifyContent: "center" },
  secondary: { backgroundColor: colors.surfaceAlt },
  secondaryText: { ...type.label, color: colors.text },
  primary: { backgroundColor: "#d97706" },
  primaryText: { ...type.label, color: "#fff", fontWeight: "800" },
}));
