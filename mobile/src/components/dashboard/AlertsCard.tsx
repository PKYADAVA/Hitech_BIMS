/**
 * Alerts & Notifications — the web dashboard's feed card, reading the same scoped `summary` and
 * `recent` the bell does, so the count here, the badge and the office dashboard agree.
 */
import React from "react";
import { Pressable, Text, View } from "react-native";

import { useAlertSummary, useRecentAlerts } from "@/api/alerts";
import { AppIcon } from "@/components/AppIcon";
import { Badge, Card } from "@/components/ui";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";

export function AlertsCard({ onOpen }: { onOpen: () => void }) {
  const styles = useStyles();
  const { colors } = useTheme();
  const { data: summary } = useAlertSummary();
  const { data: recent } = useRecentAlerts();
  const counts = [
    ["Critical Alerts", summary?.critical, colors.danger],
    ["High Priority", summary?.high, "#ea580c"],
    ["Medium Priority", summary?.medium, colors.warning],
    ["Low Priority", summary?.low, colors.info],
  ] as const;
  const rows = (recent ?? []).slice(0, 5);

  return (
    <Card style={styles.card}>
      <View style={styles.head}>
        <AppIcon name="bell-outline" size={18} color={colors.danger} />
        <View style={styles.flex}>
          <Text style={styles.title}>Alerts &amp; Notifications</Text>
          <Text style={styles.faint}>System events and monitoring alerts</Text>
        </View>
        {summary?.unread ? <Badge label={summary.unread > 99 ? "99+" : String(summary.unread)} tone="danger" /> : null}
        <Pressable onPress={onOpen} hitSlop={8} accessibilityRole="button">
          <Text style={styles.link}>View All</Text>
        </Pressable>
      </View>

      <View style={styles.tiles}>
        {counts.map(([label, value, colour]) => (
          <View key={label} style={[styles.tile, styles.half]}>
            <Text style={[styles.count, { color: colour }]}>{value ?? 0}</Text>
            <Text style={styles.faint}>{label}</Text>
          </View>
        ))}
        {(summary?.tiles ?? []).map((t) => (
          <View key={t.key} style={[styles.tile, styles.third]}>
            <Text style={styles.small}>{t.count}</Text>
            <Text style={styles.faint} numberOfLines={1}>{t.label}</Text>
          </View>
        ))}
      </View>

      {rows.map((n) => (
        <Pressable key={n.id} style={styles.row} onPress={onOpen} accessibilityRole="button">
          <View style={styles.flex}>
            <Text style={styles.rowTitle} numberOfLines={1}>{n.title}</Text>
            {n.message ? <Text style={styles.faint} numberOfLines={2}>{n.message}</Text> : null}
          </View>
          <Badge label={n.priority_label}
                 tone={(["danger", "warning", "info", "success"].includes(n.tone) ? n.tone : "neutral") as any} />
        </Pressable>
      ))}
      {!rows.length ? <Text style={styles.faint}>No open alerts — you're all caught up</Text> : null}
    </Card>
  );
}

const useStyles = makeStyles((colors) => ({
  card: { marginBottom: spacing.sm, gap: spacing.sm },
  head: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  flex: { flex: 1 },
  title: { ...type.title, color: colors.text },
  link: { ...type.label, color: colors.tint },
  tiles: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  tile: {
    flexGrow: 1, borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm,
    paddingHorizontal: spacing.sm, paddingVertical: spacing.xs,
  },
  half: { flexBasis: "45%" },
  third: { flexBasis: "30%" },
  count: { ...type.h3 },
  small: { ...type.title, color: colors.text },
  row: { flexDirection: "row", alignItems: "center", gap: spacing.sm, paddingVertical: spacing.xs },
  rowTitle: { ...type.label, color: colors.text },
  faint: { ...type.caption, color: colors.textFaint },
}));
