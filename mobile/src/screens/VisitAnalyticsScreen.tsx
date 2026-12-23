/**
 * Broiler > Tools & Utilities > Visit Analytics, as a screen of the app.
 *
 * The web dashboard's figures — visits per day, how long a visit lasts, which days are busy, what each
 * supervisor covered and how the drive compared with the plan — drawn as plain bars and lists. The
 * server counts every one through the web page's own code, inside the person's branch and farm limits.
 */
import React, { useState } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";

import { AnalyticsFilters, useVisitAnalytics } from "@/api/routeScreens";
import { AppIcon } from "@/components/AppIcon";
import { BarChart } from "@/components/BarChart";
import { DateField } from "@/components/DateField";
import { PickSheet } from "@/components/documentForm";
import { FilterGrid } from "@/components/FilterGrid";
import { RouteFilterBox, RouteFilterField } from "@/components/RouteFilterBox";
import { Card, EmptyOrError, Loading } from "@/components/ui";
import { dayLabel } from "@/domain/farmPlanner";
import { bucketBars, dailyBars, setFilters, supervisorsOf, weekdayBars } from "@/domain/routeScreens";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";

const NO_FILTERS: AnalyticsFilters = { branch: "", supervisor: "", from_date: "", to_date: "" };

type Picking = "branch" | "supervisor";

export function VisitAnalyticsScreen() {
  const styles = useStyles();
  const { colors } = useTheme();
  const [filters, setFilters_] = useState<AnalyticsFilters>(NO_FILTERS);
  const [showFilters, setShowFilters] = useState(true);
  const [picking, setPicking] = useState<Picking | null>(null);
  const analytics = useVisitAnalytics(filters);
  const data = analytics.data;
  const set = (patch: Partial<AnalyticsFilters>) => setFilters_((f) => ({ ...f, ...patch }));

  const choices = {
    branch: { title: "Branch", value: filters.branch,
      list: [{ value: "", label: "All" }, ...(data?.branches ?? []).map((b) => ({ value: String(b.id), label: b.name }))] },
    supervisor: { title: "Supervisor", value: filters.supervisor,
      list: [{ value: "", label: "All" },
        ...supervisorsOf(data?.supervisors ?? [], filters.branch).map((s) => ({ value: String(s.id), label: s.name }))] },
  };
  const shown = (key: Picking) => choices[key].list.find((o) => o.value === choices[key].value)?.label ?? "All";
  const pick = (value: string) => {
    if (!picking) return;
    set(picking === "branch" ? { branch: value, supervisor: "" } : { [picking]: value });
    setPicking(null);
  };
  const active = setFilters(filters);

  if (analytics.isLoading && !data) return <Loading label="Loading analytics…" />;
  if (analytics.isError && !data) {
    return <EmptyOrError message="Could not load the visit analytics." onRetry={() => analytics.refetch()} />;
  }

  const s = data?.summary;
  const tiles: [string, string][] = s ? [
    ["Total Visits", String(s.total_visits)],
    ["Avg Duration", s.avg_duration === null ? "—" : `${s.avg_duration} min`],
    ["Farms Visited", `${s.unique_farms_visited} of ${s.total_farms}`],
    ["Coverage", `${s.coverage_pct}%`],
  ] : [];

  return (
    <View style={styles.screen}>
      <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
        <View style={styles.line}>
          <Pressable onPress={() => setShowFilters(!showFilters)} accessibilityRole="button"
                     style={[styles.chip, showFilters && styles.chipOn]}>
            <AppIcon name="filter-variant" size={13} color={showFilters ? colors.tint : colors.textMuted} />
            <Text style={[styles.chipText, showFilters && styles.chipTextOn]}>
              {showFilters ? "Hide filters" : "Filters"}{active ? ` (${active})` : ""}
            </Text>
          </Pressable>
          <View style={styles.flex} />
          {active ? (
            <Pressable onPress={() => setFilters_(NO_FILTERS)} accessibilityRole="button" style={styles.chip}>
              <Text style={styles.chipText}>Clear</Text>
            </Pressable>
          ) : null}
        </View>
        {showFilters ? (
          <FilterGrid>
            <RouteFilterBox label="Branch" value={shown("branch")} onPress={() => setPicking("branch")} />
            <RouteFilterBox label="Supervisor" value={shown("supervisor")} onPress={() => setPicking("supervisor")} />
            <RouteFilterField label="From">
              <DateField value={filters.from_date} onChange={(v) => set({ from_date: v })} clearable />
            </RouteFilterField>
            <RouteFilterField label="To">
              <DateField value={filters.to_date} onChange={(v) => set({ to_date: v })} clearable />
            </RouteFilterField>
          </FilterGrid>
        ) : null}

        <View style={styles.stats}>
          {tiles.map(([label, value]) => (
            <View key={label} style={styles.stat}>
              <Text style={styles.statLabel} numberOfLines={1}>{label}</Text>
              <Text style={styles.statValue} numberOfLines={1}>{value}</Text>
            </View>
          ))}
        </View>

        {data && s && s.total_visits === 0 ? (
          <Text style={styles.empty}>No visits match these filters.</Text>
        ) : data ? (
          <>
            <Card style={styles.card}>
              <Text style={styles.title}>Visits per day</Text>
              <BarChart data={dailyBars(data.daily)} />
            </Card>
            <Card style={styles.card}>
              <Text style={styles.title}>How long a visit lasts (minutes)</Text>
              <BarChart data={bucketBars(data.duration_buckets)} color={colors.info} />
            </Card>
            <Card style={styles.card}>
              <Text style={styles.title}>Visits by day of the week</Text>
              <BarChart data={weekdayBars(data.weekday)} color={colors.success} />
            </Card>
            <Card style={styles.card}>
              <Text style={styles.title}>Supervisor coverage</Text>
              {data.supervisor_coverage.length ? data.supervisor_coverage.map((r) => (
                <View key={r.name} style={styles.pair}>
                  <Text style={[styles.strong, styles.flex]} numberOfLines={1}>{r.name}</Text>
                  <Text style={styles.meta}>
                    {r.visit_count} visit(s){r.avg_duration ? ` · ${Math.round(r.avg_duration)} min` : ""}
                  </Text>
                </View>
              )) : <Text style={styles.meta}>Nobody has a visit in this range.</Text>}
            </Card>
            <Card style={styles.card}>
              <Text style={styles.title}>Route efficiency (planned against driven)</Text>
              {data.efficiency.length ? data.efficiency.map((r) => (
                <View key={r.route_no} style={styles.pair}>
                  <View style={styles.flex}>
                    <Text style={styles.strong}>{r.route_no}</Text>
                    <Text style={styles.meta}>{dayLabel(r.date)}</Text>
                  </View>
                  <Text style={styles.meta}>
                    {r.planned_km} km planned · {r.actual_km ? `${r.actual_km} km driven` : "not driven"}
                    {r.efficiency !== null ? ` · ${r.efficiency}%` : ""}
                  </Text>
                </View>
              )) : <Text style={styles.meta}>No driven rounds in this range.</Text>}
            </Card>
          </>
        ) : null}
      </ScrollView>

      {picking ? (
        <PickSheet title={choices[picking].title} options={choices[picking].list}
                   value={choices[picking].value} onPick={pick} onClose={() => setPicking(null)} />
      ) : null}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  content: { padding: spacing.sm, paddingBottom: spacing.lg, gap: spacing.sm },
  line: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: spacing.xs },
  flex: { flex: 1 },
  chip: {
    flexDirection: "row", alignItems: "center", gap: 4, borderWidth: 1, borderColor: colors.border,
    borderRadius: radius.pill, paddingHorizontal: spacing.sm, paddingVertical: 5, backgroundColor: colors.surface,
  },
  chipOn: { borderColor: colors.tint, backgroundColor: colors.primaryLight },
  chipText: { ...type.caption, color: colors.textMuted },
  chipTextOn: { color: colors.tint, fontWeight: "700" },
  stats: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  stat: {
    flexGrow: 1, flexBasis: "46%", borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm,
    paddingHorizontal: spacing.sm, paddingVertical: spacing.xs, backgroundColor: colors.surface,
  },
  statLabel: { fontSize: 10, color: colors.textMuted },
  statValue: { ...type.title, color: colors.text },
  empty: { ...type.body, color: colors.textMuted, textAlign: "center", padding: spacing.lg },
  card: { gap: spacing.sm },
  title: { ...type.title, color: colors.text },
  pair: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.md },
  meta: { ...type.caption, color: colors.textMuted, flexShrink: 1, textAlign: "right" },
  strong: { ...type.label, color: colors.text },
}));
