import React, { useState } from "react";
import { ActivityIndicator, Pressable, Text, View } from "react-native";

import { confirmStillWorking, MyAttendance } from "@/api/myAttendance";
import { AppIcon } from "@/components/AppIcon";
import { makeStyles, radius, spacing, type } from "@/theme";
import { notify } from "@/ui/confirm";

const AMBER = "#d97706";

/**
 * Shown while the day is about to be closed by itself (Tracking Settings > Auto Punch Out), after
 * the person was told. One tap says they are still working. Nothing when there is no warning.
 */
export function StillWorkingNotice({ data, onDone }: { data: MyAttendance; onDone: () => void }) {
  const styles = useStyles();
  const [busy, setBusy] = useState(false);
  const closes = data.auto_punch_out?.closes_display;
  if (!closes || !data.can_check_out) return null;

  const confirm = async () => {
    setBusy(true);
    try {
      await confirmStillWorking();
      onDone();
    } catch (e) {
      notify("Not sent", (e as Error).message || "Try again when you have signal.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <View style={styles.box}>
      <AppIcon name="alert-circle-outline" size={18} color={AMBER} />
      <Text style={styles.text}>
        Your day will be closed automatically at {closes}. Still on duty?
      </Text>
      <Pressable style={[styles.button, busy && styles.dim]} disabled={busy} onPress={confirm}
                 accessibilityRole="button" accessibilityState={{ disabled: busy, busy }}>
        {busy ? <ActivityIndicator size="small" color="#fff" /> : <Text style={styles.buttonText}>Still working</Text>}
      </Pressable>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  box: {
    flexDirection: "row", alignItems: "center", gap: spacing.sm, padding: spacing.sm,
    borderRadius: radius.sm, borderWidth: 1, borderColor: AMBER, backgroundColor: colors.surface,
  },
  text: { ...type.caption, flex: 1, color: colors.text },
  button: { backgroundColor: AMBER, borderRadius: radius.sm, paddingHorizontal: spacing.sm, paddingVertical: spacing.xs + 2 },
  buttonText: { ...type.caption, color: "#fff", fontWeight: "700" },
  dim: { opacity: 0.6 },
}));
