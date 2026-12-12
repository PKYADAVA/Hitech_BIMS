/** One of the web dashboard's data cards: the same figures, charts and lists, in the same order. */
import React, { useState } from "react";
import { Pressable, Text, View } from "react-native";

import { DashboardWidget, WidgetStat } from "@/api/dashboardWidgets";
import { AppIcon, IconName } from "@/components/AppIcon";
import { Card, withAlpha } from "@/components/ui";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";

import { BarChart, ComboChart } from "./Charts";

const ICONS: Record<string, IconName> = {
  live_flock: "egg-outline",
  daily_entries: "clipboard-check-outline",
  flock_ages: "chart-bar",
  liftings: "truck-fast-outline",
  sale_overview: "receipt-text-outline",
  broiler_activity: "history",
  farm_route: "map-marker-path",
  receivables: "currency-inr",
  payables: "currency-inr",
  stock_alerts: "alert-outline",
  duplicates: "content-duplicate",
};

/** The web's icon colours, by the class name the server sends. */
const TINTS: Record<string, string> = {
  "gs-blue": "#2563eb", "gs-green": "#078b75", "gs-purple": "#7c3aed", "gs-cyan": "#0087a5",
  "gs-orange": "#d97706", "gs-amber": "#d97706", "gs-red": "#dc465b",
};

export function WidgetCard({ w, onOpen }: { w: DashboardWidget; onOpen?: () => void }) {
  const styles = useStyles();
  const { colors } = useTheme();
  const [range, setRange] = useState<number | null>(null);
  const [category, setCategory] = useState("all");
  const tint = TINTS[w.colour] ?? colors.tint;
  const toneColor = (tone?: string | null) =>
    tone === "bad" ? colors.danger : tone === "warn" ? colors.warning
      : tone === "good" ? colors.success : colors.text;

  const tiles = (stats: WidgetStat[]) => (
    <View style={styles.tiles}>
      {stats.map((s, i) => (
        <View key={i} style={styles.tile}>
          <Text style={styles.tileLabel}>{s.label}</Text>
          <Text style={[styles.tileValue, { color: toneColor(s.tone) }]}>{s.value}</Text>
          {s.sub ? <Text style={styles.faint}>{s.sub}</Text> : null}
        </View>
      ))}
    </View>
  );

  const ranges = w.chart_ranges?.length ? w.chart_ranges : [w.chart_days?.length ?? 0];
  const days = range ?? ranges[0];
  const events = (w.timeline ?? []).filter((e) => category === "all" || e.category === category);
  const donut = w.donut?.length ? w.donut : null;

  return (
    <Card style={styles.card}>
      <View style={styles.head}>
        <View style={[styles.icon, { backgroundColor: withAlpha(tint, 0.12) }]}>
          <AppIcon name={ICONS[w.key] ?? "view-dashboard-outline"} size={18} color={tint} />
        </View>
        <View style={styles.flex}>
          <Text style={styles.title}>{w.title}</Text>
          {w.subtitle ? <Text style={styles.faint}>{w.subtitle}</Text> : null}
        </View>
        {onOpen ? (
          <Pressable onPress={onOpen} hitSlop={8} accessibilityRole="button"
                     accessibilityLabel={`Open ${w.title}`} style={styles.open}>
            <Text style={styles.openText}>Open</Text>
            <AppIcon name="open-in-new" size={13} color={colors.tint} />
          </Pressable>
        ) : null}
      </View>

      {w.error ? <Text style={styles.note}>This figure could not be calculated just now.</Text> : null}

      {w.checked_at ? <Text style={styles.faint}>Last checked: {w.checked_at}</Text> : null}

      {w.timeline ? (
        <>
          {(w.timeline_filters?.length ?? 0) > 0 ? (
            <View style={styles.chips}>
              {w.timeline_filters!.map((f) => (
                <Pressable key={f.key} onPress={() => setCategory(f.key)} accessibilityRole="button"
                           accessibilityState={{ selected: category === f.key }}
                           style={[styles.chip, category === f.key && styles.chipOn]}>
                  <Text style={[styles.chipText, category === f.key && styles.chipTextOn]}>{f.label}</Text>
                </Pressable>
              ))}
            </View>
          ) : null}
          {events.map((e, i) => (
            <View key={i} style={styles.event}>
              <Text style={styles.when}>{e.time_ago}</Text>
              <View style={styles.flex}>
                <Text style={styles.rowStrong} numberOfLines={1}>{e.title}</Text>
                {e.subtitle ? <Text style={styles.faint} numberOfLines={1}>{e.subtitle}</Text> : null}
              </View>
              <View style={styles.where}>
                <Text style={styles.rowStrong} numberOfLines={1}>{e.farm}</Text>
                {e.batch ? <Text style={styles.faint} numberOfLines={1}>{e.batch}</Text> : null}
              </View>
            </View>
          ))}
          {!w.timeline.length ? <Text style={styles.note}>{w.empty || "Nothing recorded in this period."}</Text> : null}
          {w.footer_stats?.length ? tiles(w.footer_stats) : null}
        </>
      ) : null}

      {/* The breed split takes the place of the figures, as on the web: the same birds counted once. */}
      {donut ? (
        <View style={styles.block}>
          <View style={styles.band}>
            {donut.map((d) => <View key={d.label} style={{ flex: d.pct, backgroundColor: d.colour }} />)}
          </View>
          {donut.map((d) => (
            <View key={d.label} style={styles.row}>
              <View style={[styles.dot, { backgroundColor: d.colour }]} />
              <Text style={styles.rowLabel}>{d.label}</Text>
              <Text style={styles.rowValue}>{d.value} · {d.pct}%</Text>
            </View>
          ))}
        </View>
      ) : w.stats?.length ? tiles(w.stats) : null}

      {w.bands?.length ? (
        <View style={styles.block}>
          <Text style={styles.section}>Module-wise duplicates</Text>
          <View style={styles.band}>
            {w.bands.map((b) => <View key={b.label} style={{ flex: b.share, backgroundColor: b.colour }} />)}
          </View>
          <View style={styles.chips}>
            {w.bands.map((b) => (
              <View key={b.label} style={styles.key}>
                <View style={[styles.dot, { backgroundColor: b.colour }]} />
                <Text style={styles.faint}>{b.label} ({b.count})</Text>
              </View>
            ))}
          </View>
        </View>
      ) : null}

      {w.findings?.length ? (
        <View style={styles.block}>
          <Text style={styles.section}>Recent duplicate findings</Text>
          {w.findings.map((f) => (
            <View key={f.title} style={styles.row}>
              <View style={[styles.dot, { backgroundColor: f.colour }]} />
              <View style={styles.flex}>
                <Text style={styles.rowStrong}>{f.title}</Text>
                <Text style={styles.faint}>Matched on: {f.matched_on}</Text>
              </View>
              <Text style={styles.match}>{f.count} {f.count === 1 ? "match" : "matches"}</Text>
            </View>
          ))}
        </View>
      ) : null}

      {w.chart ? <BarChart series={w.chart.series} groups={w.chart.groups} /> : null}

      {w.chart_days?.length ? (
        <View style={styles.block}>
          <View style={styles.rangeHead}>
            <Text style={styles.section}>{w.chart_title || "Per day"}</Text>
            {ranges.map((n) => (
              <Pressable key={n} onPress={() => setRange(n)} accessibilityRole="button"
                         accessibilityState={{ selected: days === n }}
                         style={[styles.chip, days === n && styles.chipOn]}>
                <Text style={[styles.chipText, days === n && styles.chipTextOn]}>{n} days</Text>
              </Pressable>
            ))}
          </View>
          {w.chart_kind === "combo"
            ? <ComboChart series={w.chart_series ?? []} groups={w.chart_days.slice(-days)} />
            : <BarChart series={w.chart_series ?? []} groups={w.chart_days.slice(-days)} />}
        </View>
      ) : null}

      {w.rows?.length ? (
        <View style={styles.block}>
          {w.rows_title ? <Text style={styles.section}>{w.rows_title}</Text> : null}
          {w.rows.map((r, i) => (
            <View key={i} style={styles.row}>
              <Text style={styles.rowLabel} numberOfLines={1}>
                {r.label}{r.meta ? <Text style={styles.faint}>  {r.meta}</Text> : null}
              </Text>
              {r.value ? <Text style={styles.rowValue}>{r.value}</Text> : null}
            </View>
          ))}
        </View>
      ) : null}

      {w.more ? <Text style={styles.faint}>and {w.more} more</Text> : null}
      {w.note ? <Text style={styles.note}>{w.note}</Text> : null}
      {w.ignored ? <Text style={styles.faint}>{w.ignored}</Text> : null}
    </Card>
  );
}

const useStyles = makeStyles((colors) => ({
  card: { marginBottom: spacing.sm, gap: spacing.xs },
  head: { flexDirection: "row", alignItems: "center", gap: spacing.sm, marginBottom: spacing.xs },
  icon: { width: 32, height: 32, borderRadius: radius.sm, alignItems: "center", justifyContent: "center" },
  flex: { flex: 1 },
  title: { ...type.title, color: colors.text },
  open: { flexDirection: "row", alignItems: "center", gap: 3 },
  openText: { ...type.label, color: colors.tint },
  tiles: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  tile: {
    flexGrow: 1, flexBasis: "30%", borderWidth: 1, borderColor: colors.border,
    borderRadius: radius.sm, paddingHorizontal: spacing.sm, paddingVertical: spacing.xs,
  },
  tileLabel: { fontSize: 10, textTransform: "uppercase", color: colors.textMuted },
  tileValue: { ...type.title, color: colors.text },
  block: { marginTop: spacing.sm, gap: 4 },
  section: { ...type.caption, color: colors.textMuted, textTransform: "uppercase", flex: 1 },
  rangeHead: { flexDirection: "row", alignItems: "center", gap: spacing.xs },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  chip: {
    paddingHorizontal: spacing.sm, paddingVertical: 3, borderRadius: radius.pill,
    borderWidth: 1, borderColor: colors.border,
  },
  chipOn: { backgroundColor: colors.primaryLight, borderColor: colors.tint },
  chipText: { ...type.caption, color: colors.textMuted },
  chipTextOn: { color: colors.tint, fontWeight: "700" },
  key: { flexDirection: "row", alignItems: "center", gap: 4 },
  event: { flexDirection: "row", alignItems: "center", gap: spacing.sm, paddingVertical: 4 },
  when: { ...type.caption, color: colors.textMuted, width: 58 },
  where: { maxWidth: "38%", alignItems: "flex-end" },
  row: { flexDirection: "row", alignItems: "center", gap: spacing.xs, paddingVertical: 2 },
  rowLabel: { ...type.label, color: colors.text, flex: 1 },
  rowStrong: { ...type.label, color: colors.text },
  rowValue: { ...type.label, color: colors.text, fontWeight: "700" },
  band: { flexDirection: "row", height: 14, borderRadius: radius.sm, overflow: "hidden", gap: 1 },
  dot: { width: 8, height: 8, borderRadius: 4 },
  match: { ...type.caption, color: colors.danger, fontWeight: "700" },
  faint: { ...type.caption, color: colors.textFaint },
  note: { ...type.caption, color: colors.textMuted, marginTop: spacing.xs },
}));
