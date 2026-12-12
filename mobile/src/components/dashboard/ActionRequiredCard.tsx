/** The web dashboard's worklist of open exceptions, with its Acknowledge, Start and Resolve. */
import { useQueryClient } from "@tanstack/react-query";
import React, { useState } from "react";
import { Pressable, Text, View } from "react-native";

import { ActionAlert, actOnAlert, useActionRequired } from "@/api/dashboard";
import { AppIcon } from "@/components/AppIcon";
import { Badge, Card, withAlpha } from "@/components/ui";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";
import { formatDate } from "@/utils/format";

const ONWARD = ["acknowledge", "start", "resolve"] as const;
const LEVELS = [
  ["critical", "Critical"], ["high", "High"], ["medium", "Warning"], ["low", "Information"],
] as const;

export function ActionRequiredCard({ onViewAll }: { onViewAll: () => void }) {
  const styles = useStyles();
  const { colors } = useTheme();
  const queryClient = useQueryClient();
  const { data, isError } = useActionRequired(true);
  const [busy, setBusy] = useState<number | null>(null);
  const [problem, setProblem] = useState("");
  const tones: Record<string, string> = {
    critical: colors.danger, high: "#ea580c", medium: colors.warning, low: colors.info,
  };

  const act = async (alert: ActionAlert, move: (typeof ONWARD)[number]) => {
    setBusy(alert.id);
    setProblem("");
    try {
      await actOnAlert(alert.id, move);
    } catch (e) {
      // The server says why a move was refused.
      setProblem((e as { message?: string }).message || "That did not go through.");
    }
    await queryClient.invalidateQueries({ queryKey: ["action-required"] });
    queryClient.invalidateQueries({ queryKey: ["alerts"] });
    setBusy(null);
  };

  const summary = data?.summary;
  const rows = data?.results ?? [];
  return (
    <Card style={styles.card}>
      <View style={styles.head}>
        <AppIcon name="alert-outline" size={18} color={colors.warning} />
        <View style={styles.flex}>
          <Text style={styles.title}>Action Required{summary?.total ? `  ${summary.total}` : ""}</Text>
          <Text style={styles.faint}>Farms &amp; batches needing your immediate attention</Text>
        </View>
        <Pressable onPress={onViewAll} hitSlop={8} accessibilityRole="button">
          <Text style={styles.link}>View All</Text>
        </Pressable>
      </View>

      <View style={styles.chips}>
        {LEVELS.map(([key, label]) => (
          <View key={key} style={[styles.chip, { backgroundColor: withAlpha(tones[key], 0.12) }]}>
            <Text style={[styles.chipText, { color: tones[key] }]}>{summary?.[key] ?? 0} {label}</Text>
          </View>
        ))}
      </View>

      {problem ? <Text style={styles.problem}>{problem}</Text> : null}

      {rows.map((a) => (
        <View key={a.id} style={[styles.alert, { borderLeftColor: tones[a.priority] }]}>
          <View style={styles.alertTop}>
            <Text style={[styles.severity, { color: tones[a.priority] }]}>{a.severity_label}</Text>
            <Text style={styles.alertTitle}>{a.title}</Text>
          </View>
          {a.message ? <Text style={styles.message}>{a.message}</Text> : null}
          <Text style={styles.faint}>
            {[a.module_label, a.object_display, a.place, a.assigned_to_name].filter(Boolean).join(" · ")}
          </Text>
          <View style={styles.reading}>
            {a.reading_value ? (
              <Text style={[styles.value, { color: tones[a.priority] }]}>
                {a.reading_value}{a.reading_limit ? ` / ${a.reading_limit}` : ""}
                <Text style={styles.faint}>  {a.reading_limit ? "measured / limit" : "measured"}</Text>
              </Text>
            ) : <View />}
            <Text style={styles.faint}>{formatDate(a.created_at)}</Text>
          </View>
          <View style={styles.actions}>
            {a.status && a.status !== "open" && a.status_label ? <Badge label={a.status_label} tone="info" /> : null}
            {ONWARD.map((move) => {
              const offered = a.available_actions.find((x) => x.key === move);
              if (!offered) return null;
              return (
                <Pressable key={move} disabled={busy !== null} onPress={() => act(a, move)}
                           accessibilityRole="button"
                           style={[styles.button, busy === a.id && styles.busy]}>
                  <Text style={styles.buttonText}>{offered.label}</Text>
                </Pressable>
              );
            })}
          </View>
          {a.more_like_this ? <Text style={styles.faint}>+{a.more_like_this} more like this</Text> : null}
        </View>
      ))}

      {!rows.length ? (
        <Text style={styles.message}>
          {isError ? "Could not load the list just now." : data ? "Nothing needs your attention." : "Loading…"}
        </Text>
      ) : null}
      {summary && summary.total > summary.shown
        ? <Text style={styles.faint}>{summary.total - summary.shown} more open</Text> : null}
    </Card>
  );
}

const useStyles = makeStyles((colors) => ({
  card: { marginBottom: spacing.sm, gap: spacing.sm },
  head: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  flex: { flex: 1 },
  title: { ...type.title, color: colors.text },
  link: { ...type.label, color: colors.tint },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  chip: { paddingHorizontal: spacing.sm, paddingVertical: 3, borderRadius: radius.pill },
  chipText: { ...type.caption, fontWeight: "700" },
  problem: { ...type.caption, color: colors.danger },
  alert: {
    borderWidth: 1, borderColor: colors.border, borderLeftWidth: 3, borderRadius: radius.sm,
    padding: spacing.sm, gap: 3,
  },
  alertTop: { flexDirection: "row", alignItems: "center", gap: spacing.xs },
  severity: { fontSize: 10, fontWeight: "800", textTransform: "uppercase" },
  alertTitle: { ...type.label, color: colors.text, flex: 1 },
  message: { ...type.caption, color: colors.textMuted },
  reading: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  value: { ...type.title },
  actions: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs, alignItems: "center", marginTop: 2 },
  button: {
    paddingHorizontal: spacing.md, paddingVertical: 5, borderRadius: radius.sm,
    borderWidth: 1, borderColor: colors.tint,
  },
  busy: { opacity: 0.5 },
  buttonText: { ...type.caption, color: colors.tint, fontWeight: "700" },
  faint: { ...type.caption, color: colors.textFaint },
}));
