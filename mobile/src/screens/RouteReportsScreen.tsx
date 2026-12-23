/**
 * Broiler > Tools & Utilities > Route & Visit Reports, as a screen of the app.
 *
 * Nine reports behind one picker, as on the web page: choose one, set the dates, branch and supervisor,
 * and press Show report. The server builds each report with the web page's own code, so a figure here
 * is the figure on the desk. Each row is a card of labelled values, because a table of up to a dozen
 * columns does not fit a phone.
 */
import React, { useState } from "react";
import { FlatList, Pressable, Text, View } from "react-native";

import { ReportFilters, useRouteReports } from "@/api/routeScreens";
import { AppIcon } from "@/components/AppIcon";
import { DateField } from "@/components/DateField";
import { PickSheet } from "@/components/documentForm";
import { FilterGrid } from "@/components/FilterGrid";
import { RouteFilterBox, RouteFilterField } from "@/components/RouteFilterBox";
import { Button, Card, EmptyOrError, Loading } from "@/components/ui";
import { rowPairs, setFilters, supervisorsOf } from "@/domain/routeScreens";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";

const NO_FILTERS: ReportFilters = { report: "", branch: "", supervisor: "", from_date: "", to_date: "" };

type Picking = "report" | "branch" | "supervisor";

export function RouteReportsScreen() {
  const styles = useStyles();
  const { colors } = useTheme();
  // What is being edited, and what the last Show report asked for: the list changes only on the button.
  const [draft, setDraft] = useState<ReportFilters>(NO_FILTERS);
  const [applied, setApplied] = useState<ReportFilters>(NO_FILTERS);
  const [showFilters, setShowFilters] = useState(true);
  const [picking, setPicking] = useState<Picking | null>(null);

  const reports = useRouteReports(applied);
  const data = reports.data;
  const set = (patch: Partial<ReportFilters>) => setDraft((f) => ({ ...f, ...patch }));

  const choices = {
    report: { title: "Report", value: draft.report,
      list: (data?.reports ?? []).map((r) => ({ value: r.key, label: r.label })) },
    branch: { title: "Branch", value: draft.branch,
      list: [{ value: "", label: "All" }, ...(data?.branches ?? []).map((b) => ({ value: String(b.id), label: b.name }))] },
    supervisor: { title: "Supervisor", value: draft.supervisor,
      list: [{ value: "", label: "All" },
        ...supervisorsOf(data?.supervisors ?? [], draft.branch).map((s) => ({ value: String(s.id), label: s.name }))] },
  };
  const shown = (key: Picking) =>
    choices[key].list.find((o) => o.value === choices[key].value)?.label
    ?? (key === "report" ? "Choose a report" : "All");
  const pick = (value: string) => {
    if (!picking) return;
    set(picking === "branch" ? { branch: value, supervisor: "" } : { [picking]: value });
    setPicking(null);
  };

  const active = setFilters(draft, ["report"]);
  const report = applied.report ? data?.report ?? null : null;
  const waiting = !!applied.report && reports.isFetching && !report;

  const header = (
    <View style={styles.header}>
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
          <Pressable onPress={() => set({ branch: "", supervisor: "", from_date: "", to_date: "" })}
                     accessibilityRole="button" style={styles.chip}>
            <Text style={styles.chipText}>Clear</Text>
          </Pressable>
        ) : null}
      </View>
      {showFilters ? (
        <FilterGrid>
          <RouteFilterBox label="Report" value={shown("report")} onPress={() => setPicking("report")} />
          <RouteFilterBox label="Branch" value={shown("branch")} onPress={() => setPicking("branch")} />
          <RouteFilterBox label="Supervisor" value={shown("supervisor")} onPress={() => setPicking("supervisor")} />
          <RouteFilterField label="From">
            <DateField value={draft.from_date} onChange={(v) => set({ from_date: v })} clearable />
          </RouteFilterField>
          <RouteFilterField label="To">
            <DateField value={draft.to_date} onChange={(v) => set({ to_date: v })} clearable />
          </RouteFilterField>
        </FilterGrid>
      ) : null}
      <Button title="Show report" onPress={() => setApplied(draft)} disabled={!draft.report}
              loading={waiting} />

      {report ? (
        <>
          <Text style={styles.reportTitle}>{report.label}</Text>
          {report.summary.length ? (
            <View style={styles.stats}>
              {report.summary.map((s) => (
                <View key={s.label} style={styles.stat}>
                  <Text style={styles.statLabel} numberOfLines={1}>{s.label}</Text>
                  <Text style={styles.statValue} numberOfLines={1}>{s.value ?? "—"}</Text>
                </View>
              ))}
            </View>
          ) : null}
          <Text style={styles.hint}>{report.rows.length} row(s)</Text>
        </>
      ) : null}
    </View>
  );

  if (reports.isLoading && !data) return <Loading label="Loading…" />;
  if (reports.isError && !data) {
    return <EmptyOrError message="Could not load the reports." onRetry={() => reports.refetch()} />;
  }

  return (
    <View style={styles.screen}>
      <FlatList<(string | null)[]>
        data={report?.rows ?? []}
        keyExtractor={(_, i) => String(i)}
        ListHeaderComponent={header}
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
        ListEmptyComponent={
          <Text style={styles.empty}>
            {report ? "Nothing matches these filters." : "Choose a report and a date range, then Show report."}
          </Text>
        }
        renderItem={({ item }) => {
          const pairs = rowPairs(report!.columns, item);
          return (
            <Card style={styles.card}>
              <Text style={styles.title} numberOfLines={2}>{pairs[0]?.value}</Text>
              {pairs.slice(1).map((p) => (
                <View key={p.label} style={styles.pair}>
                  <Text style={styles.meta}>{p.label}</Text>
                  <Text style={[styles.strong, styles.value]}>{p.value}</Text>
                </View>
              ))}
            </Card>
          );
        }}
      />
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
  header: { gap: spacing.sm, marginBottom: spacing.xs },
  line: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: spacing.xs },
  flex: { flex: 1 },
  chip: {
    flexDirection: "row", alignItems: "center", gap: 4, borderWidth: 1, borderColor: colors.border,
    borderRadius: radius.pill, paddingHorizontal: spacing.sm, paddingVertical: 5, backgroundColor: colors.surface,
  },
  chipOn: { borderColor: colors.tint, backgroundColor: colors.primaryLight },
  chipText: { ...type.caption, color: colors.textMuted },
  chipTextOn: { color: colors.tint, fontWeight: "700" },
  reportTitle: { ...type.title, color: colors.text },
  stats: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  stat: {
    flexGrow: 1, flexBasis: "31%", borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm,
    paddingHorizontal: spacing.sm, paddingVertical: spacing.xs, backgroundColor: colors.surface,
  },
  statLabel: { fontSize: 10, color: colors.textMuted },
  statValue: { ...type.title, color: colors.text },
  hint: { ...type.caption, color: colors.textFaint },
  empty: { ...type.body, color: colors.textMuted, textAlign: "center", padding: spacing.lg },
  card: { gap: 2 },
  title: { ...type.title, color: colors.text },
  pair: { flexDirection: "row", justifyContent: "space-between", gap: spacing.md },
  meta: { ...type.caption, color: colors.textMuted, flexShrink: 1 },
  strong: { ...type.label, color: colors.text },
  value: { flex: 1, textAlign: "right" },
}));
