/**
 * Punch Outs the server would not take: what, when and why, kept until the
 * person has had them put right. Draws nothing when there are none.
 */
import React, { useEffect, useState } from "react";
import { Pressable, Text, View } from "react-native";

import { useAuthStore } from "@/store/authStore";
import { makeStyles, radius, spacing, type } from "@/theme";
import { refreshRouteRecording } from "@/tracking/routeRecording";
import { confirm, notify } from "@/ui/confirm";
import { formatDate } from "@/utils/format";

import { loadRefused, RefusedPunch, removeRefused, retryRefused, useRefusedPunches } from "./pendingPunch";
import { punchWords } from "./usePunch";

export function RefusedPunches({ onDone }: { onDone: () => void }) {
  const styles = useStyles();
  const user = useAuthStore((s) => String(s.user?.id ?? ""));
  const refused = useRefusedPunches((s) => s.refused);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    void loadRefused(user);
  }, [user]);

  const when = (entry: RefusedPunch) => {
    const at = new Date(entry.occurred_at);
    const day = `${at.getFullYear()}-${String(at.getMonth() + 1).padStart(2, "0")}-${String(at.getDate()).padStart(2, "0")}`;
    return `${formatDate(day)}  ·  ${at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
  };

  const retry = async (entry: RefusedPunch) => {
    setBusy(true);
    try {
      const result = await retryRefused(entry);
      if (result.state === "confirmed") {
        void notify(punchWords(result.done.message), `${result.done.date} ${result.done.time}`);
        onDone();
        await refreshRouteRecording(user);
      } else if (result.state === "refused") {
        void notify("Punch Out not accepted", `${punchWords(result.error.message)} Contact HR.`);
      } else {
        void notify("Not sent", "The server has not confirmed it. It is still kept on this phone.");
      }
    } finally {
      setBusy(false);
    }
  };

  const remove = async (entry: RefusedPunch) => {
    if (await confirm({
      title: "Remove this Punch Out?",
      message: "It will be deleted from this phone. Do this only after HR has dealt with it.",
      confirmLabel: "Remove",
    })) await removeRefused(entry);
  };

  if (!refused.length) return null;
  return (
    <View style={styles.card}>
      <Text style={styles.heading}>PUNCH OUT NOT ACCEPTED</Text>
      {refused.map((entry) => (
        <View key={entry.occurred_at} style={styles.entry}>
          <Text style={styles.value}>{when(entry)}</Text>
          <Text style={styles.reason}>{punchWords(entry.reason)}</Text>
          {entry.final ? <Text style={styles.reason}>It cannot be sent again from the phone.</Text> : null}
          <View style={styles.buttons}>
            {entry.final ? null : (
              <Pressable style={styles.button} disabled={busy} onPress={() => void retry(entry)}
                         accessibilityRole="button">
                <Text style={styles.action}>Try again</Text>
              </Pressable>
            )}
            <Pressable style={styles.button} disabled={busy} onPress={() => void remove(entry)}
                       accessibilityRole="button">
              <Text style={styles.action}>Remove</Text>
            </Pressable>
          </View>
        </View>
      ))}
      <Text style={styles.muted}>Contact HR. It stays saved on this phone until you remove it.</Text>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  card: {
    backgroundColor: colors.surface, borderRadius: radius.lg, borderWidth: 1,
    borderColor: colors.danger, padding: spacing.md, gap: spacing.sm,
  },
  heading: { ...type.caption, fontWeight: "700", color: colors.danger },
  entry: { gap: spacing.xs },
  value: { ...type.label, color: colors.text },
  reason: { ...type.caption, color: colors.textMuted },
  muted: { ...type.caption, color: colors.textFaint },
  buttons: { flexDirection: "row", gap: spacing.sm },
  button: { borderWidth: 1, borderColor: colors.border, borderRadius: radius.md, padding: spacing.sm },
  action: { ...type.label, color: colors.tint },
}));
