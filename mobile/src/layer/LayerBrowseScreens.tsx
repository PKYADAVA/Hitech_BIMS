import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { InfiniteData, useInfiniteQuery, useQuery } from "@tanstack/react-query";
import React, { useLayoutEffect, useMemo, useState } from "react";
import { FlatList, Pressable, RefreshControl, ScrollView, Text, useWindowDimensions, View } from "react-native";

import { ModuleStrip } from "@/components/ModuleStrip";
import { AppIcon } from "@/components/AppIcon";
import { DateField } from "@/components/DateField";
import { iconColour } from "@/config/hubSections";
import { Badge, Button, Card, EmptyOrError, ListItem, Loading, SearchBar, SectionHeader } from "@/components/ui";
import { makeStyles, shadow, spacing, type, useTheme, withAlpha } from "@/theme";

import { fetchReport, fetchSummary, listDocs, listMaster } from "./api";
import { safeIcon, statusTone } from "./fields";
import { findItem, useLayerManifest, useLayerOptions } from "./hooks";
import { LayerStackParams } from "./LayerStack";
import { LayerItem, LayerMasterRow, LayerPage, LayerReportFilter, LayerRow } from "./types";

const COLS = 5;
/** Beside the section list the tabs sit three to a row. */
const COLS_BESIDE_RAIL = 3;
const RAIL_W = 88;

function Tile({ item, colour, width, onPress, roomy }: {
  item: LayerItem; colour: string; width: number; onPress: () => void; roomy?: boolean;
}) {
  const styles = useStyles();
  return (
    <Card padded={false} style={{ ...styles.tile, width }} onPress={onPress}>
      <View style={[styles.tileIcon, { backgroundColor: withAlpha(colour, 0.14) }]}>
        <AppIcon name={safeIcon(item.app_icon)} size={18} color={colour} />
      </View>
      <Text style={[styles.tileTitle, roomy && { fontSize: 11, lineHeight: 14 }]} numberOfLines={2}
        adjustsFontSizeToFit minimumFontScale={0.8}>{item.title}</Text>
    </Card>
  );
}

/**
 * The module's landing page, laid out like every other module's: the tagline, the headline figures,
 * then each section as a grid of tiles. What is in it, and in what order, is whatever the server says
 * this user may open. `only: "report"` shows just the reports (the bottom bar's Reports button).
 */
export function LayerHubScreen({ route, navigation }: NativeStackScreenProps<LayerStackParams, "Hub">) {
  const { colors } = useTheme();
  const styles = useStyles();
  const { width } = useWindowDimensions();
  const q = useLayerManifest();
  const summary = useQuery({ queryKey: ["layer", "summary"], queryFn: fetchSummary, staleTime: 30_000 });
  const [picked, setPicked] = useState("");
  const only = route.params?.only;

  if (q.isLoading) return <Loading label="Loading Layer…" />;
  if (q.isError && !q.data) {
    return <EmptyOrError icon="⚠️" message={(q.error as Error)?.message ?? "Could not load Layer."} onRetry={q.refetch} />;
  }
  const sections = (q.data?.sections ?? [])
    .map((s) => ({ ...s, items: s.items.filter((i) => !only || i.kind === only) }))
    .filter((s) => s.items.length);
  const dashboard = only ? null : q.data?.dashboard;
  if (!sections.length && !dashboard) {
    return <EmptyOrError icon="🥚" title="Nothing to show" accent={colors.layer}
      message="Your group has no Layer screens switched on for the phone. Ask an administrator." />;
  }

  const open = (item: LayerItem) => {
    if (item.kind === "report") navigation.navigate("Report", { tab: item.tab, title: item.title });
    else navigation.navigate("List", { kind: item.kind, key: item.key });
  };

  // The module's sections run down the left and the chosen section's tabs fill the right, side by side.
  // The reports-only view has a single section, so it needs no rail and uses the full width.
  const sideBySide = !only && sections.length > 1;
  const current = sections.find((s) => s.label === picked) ?? sections[0];
  const shown = sideBySide ? [current] : sections;
  const openDashboard = () => navigation.navigate("Page", { path: dashboard!.path, title: dashboard!.title });
  const paneW = width - (sideBySide ? RAIL_W : 0) - spacing.md * 2;
  const across = (n: number) => Math.floor((paneW - spacing.xs * (n - 1)) / n);
  // Beside the section list the tabs are always three across; the reports-only view has the full width.
  const cols = sideBySide ? COLS_BESIDE_RAIL : COLS;
  const tileW = across(cols);

  return (
    <View style={{ flex: 1, backgroundColor: colors.bg }}>
      <View style={{ backgroundColor: colors.layer }}>
        <ModuleStrip current="layer" />
      </View>
      <View style={{ paddingHorizontal: spacing.md, paddingTop: spacing.md }}>
        {q.data?.tagline ? <Text style={styles.tagline}>{only ? "Reports" : q.data.tagline}</Text> : null}
        {!only && summary.data?.length ? (
          <View style={styles.kpiRow}>
            {summary.data.map((f) => (
              <View key={f.label} style={[styles.kpiCell, { borderTopColor: colors.layer }]}>
                <Text style={styles.kpiValue}>{f.value.toLocaleString()}</Text>
                <Text style={styles.kpiLabel} numberOfLines={1}>{f.label}</Text>
              </View>
            ))}
          </View>
        ) : null}
        {dashboard ? (
          <Pressable onPress={openDashboard} accessibilityRole="button" accessibilityLabel={dashboard.title}
            style={[styles.dashboard, { borderColor: colors.layer, backgroundColor: withAlpha(colors.layer, 0.1) }]}>
            <AppIcon name="view-dashboard-outline" size={18} color={colors.layer} />
            <Text style={[styles.dashboardText, { color: colors.layer }]}>{dashboard.title}</Text>
            <AppIcon name="chevron-right" size={18} color={colors.layer} />
          </Pressable>
        ) : null}
      </View>
      <View style={{ flex: 1, flexDirection: "row" }}>
        {sideBySide ? (
          <ScrollView style={[styles.rail, { width: RAIL_W }]} contentContainerStyle={styles.railContent}
            showsVerticalScrollIndicator={false}>
            {sections.map((s, i) => {
              const on = s.label === current.label;
              const colour = iconColour(i);
              return (
                <Pressable key={s.label} onPress={() => setPicked(s.label)} accessibilityRole="tab"
                  accessibilityState={{ selected: on }}
                  style={[styles.railItem, on && { backgroundColor: withAlpha(colour, 0.14), borderColor: colour }]}>
                  <View style={[styles.railIcon, { backgroundColor: withAlpha(colour, on ? 0.26 : 0.14) }]}>
                    <AppIcon name={safeIcon(s.app_icon ?? s.items[0]?.app_icon, "view-grid-outline")} size={18} color={colour} />
                  </View>
                  <Text style={[styles.railText, on && { color: colour }]} numberOfLines={2}
                    adjustsFontSizeToFit minimumFontScale={0.75}>{s.label}</Text>
                </Pressable>
              );
            })}
          </ScrollView>
        ) : null}
        <ScrollView style={{ flex: 1 }} contentContainerStyle={styles.pane}
          refreshControl={<RefreshControl refreshing={q.isFetching && !q.isLoading}
            onRefresh={() => { q.refetch(); summary.refetch(); }} />}>
          {shown.map((s) => (
            <View key={s.label}>
              {sideBySide ? (
                // The chosen section's name tops the grid, with its icon, so it is plain which one is open.
                <View style={styles.paneHead}>
                  <AppIcon name={safeIcon(s.app_icon ?? s.items[0]?.app_icon, "view-grid-outline")} size={18}
                    color={iconColour(sections.indexOf(s))} />
                  <Text style={styles.paneTitle} numberOfLines={1}>{s.label}</Text>
                </View>
              ) : <SectionHeader title={s.label} />}
              <View style={styles.grid}>
                {s.items.map((item, i) => (
                  <Tile key={`${item.kind}:${item.key}`} item={item} colour={iconColour(i)} width={tileW}
                    roomy={cols <= 3} onPress={() => open(item)} />
                ))}
              </View>
            </View>
          ))}
        </ScrollView>
      </View>
    </View>
  );
}

const STATUS_CHIPS: [string, string][] = [["", "All"], ["draft", "Draft"], ["submitted", "Submitted"], ["posted", "Posted"]];

/** A register of documents, or a master's list. Which one is decided by the screen's params. */
export function LayerListScreen({ route, navigation }: NativeStackScreenProps<LayerStackParams, "List">) {
  const { kind, key } = route.params;
  const styles = useStyles();
  const { colors } = useTheme();
  const manifest = useLayerManifest();
  const item = findItem(manifest.data, kind, key);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const isDoc = kind === "doc";
  const chips = useMemo<[string, string][]>(
    () => (manifest.data?.statuses ? [["", "All"], ...manifest.data.statuses] : STATUS_CHIPS), [manifest.data]);

  useLayoutEffect(() => {
    navigation.setOptions({ title: item?.title ?? "Layer" });
  }, [navigation, item?.title]);

  const list = useInfiniteQuery<LayerPage<LayerRow | LayerMasterRow>, Error, InfiniteData<LayerPage<LayerRow | LayerMasterRow>, number>, (string | number)[], number>({
    queryKey: ["layer", "list", kind, key, q, status],
    initialPageParam: 1,
    queryFn: ({ pageParam }) => {
      const params = { q: q.trim(), page: pageParam as number };
      return isDoc ? listDocs(key, { ...params, status }) : listMaster(key, params);
    },
    getNextPageParam: (last) => (last.hasNext ? last.page + 1 : undefined),
    enabled: !!item,
  });

  if (manifest.isLoading) return <Loading />;
  if (!item) return <EmptyOrError icon="🗂️" message="This screen is not available to you." />;

  const rows = (list.data?.pages ?? []).flatMap((p) => p.items as unknown[]) as any[];
  const canAdd = item.actions.add;

  return (
    <View style={{ flex: 1 }}>
      <View style={{ padding: spacing.md, paddingBottom: 0 }}>
        <SearchBar value={q} onChangeText={setQ} placeholder={isDoc ? "Search by number" : "Search"} />
        {isDoc ? (
          <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{ marginTop: spacing.sm }}>
            {chips.map(([value, label]) => (
              <Pressable key={value || "all"} onPress={() => setStatus(value)}
                style={[styles.chip, status === value && { backgroundColor: colors.layer, borderColor: colors.layer }]}>
                <Text style={[styles.chipText, status === value && { color: "#fff" }]}>{label}</Text>
              </Pressable>
            ))}
          </ScrollView>
        ) : null}
        {canAdd && item.multi ? (
          // The + button adds one; this opens the several-rows screen, as the web's table does.
          <Pressable style={[styles.several, { borderColor: colors.layer }]} accessibilityRole="button"
            onPress={() => navigation.navigate("Batch", { kind, key })}>
            <AppIcon name="table-row-plus-after" size={16} color={colors.layer} />
            <Text style={[styles.severalText, { color: colors.layer }]}>Add several at once</Text>
          </Pressable>
        ) : null}
      </View>
      {list.isLoading ? <Loading /> : (
        <FlatList
          data={rows}
          keyExtractor={(r) => String(r.id)}
          contentContainerStyle={{ padding: spacing.md, paddingBottom: 96 }}
          refreshControl={<RefreshControl refreshing={list.isRefetching && !list.isFetchingNextPage} onRefresh={() => list.refetch()} />}
          onEndReached={() => list.hasNextPage && !list.isFetchingNextPage && list.fetchNextPage()}
          onEndReachedThreshold={0.4}
          ListEmptyComponent={<EmptyOrError icon="🗂️" message={list.isError ? "Could not load." : "Nothing here yet."}
            onRetry={list.isError ? () => list.refetch() : undefined} />}
          renderItem={({ item: r }) => isDoc ? (
            <ListItem
              title={r.number}
              subtitle={(r.cells as unknown[]).slice(1, 4).map(String).join(" · ")}
              trailing={(
                <View style={styles.rowEnd}>
                  {r.figure ? <Text style={styles.rowFigure} numberOfLines={1}>{`${r.figure.label} ${r.figure.value}`}</Text> : null}
                  <Badge label={r.status_label} tone={statusTone(r.status)} />
                </View>
              )}
              onPress={() => navigation.navigate("Detail", { key, id: r.id })} />
          ) : (
            <ListItem title={String(r.title)} subtitle={(r.cells as unknown[]).slice(1, 4).map(String).join(" · ")}
              onPress={item.record_page
                // A record with its own page (a flock) opens it; editing is offered there.
                ? () => navigation.navigate("Page", { path: item.record_page!.replace("{id}", String(r.id)), title: String(r.title) })
                : item.actions.edit ? () => navigation.navigate("Form", { key, id: r.id, kind: "master" }) : undefined} />
          )}
        />
      )}
      {canAdd ? (
        <Pressable style={[styles.fab, { backgroundColor: colors.layer }]}
          onPress={() => navigation.navigate("Form", { key, kind })} accessibilityLabel={`New ${item.title}`}>
          <AppIcon name="plus" size={26} color="#fff" />
        </Pressable>
      ) : null}
    </View>
  );
}

/** A report, drawn from the data the server's own report returns, with the filters it offers. */
export function LayerReportScreen({ route, navigation }: NativeStackScreenProps<LayerStackParams, "Report">) {
  const { tab, title } = route.params;
  const styles = useStyles();
  const { colors } = useTheme();
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [shown, setShown] = useState(40);

  useLayoutEffect(() => { navigation.setOptions({ title }); }, [navigation, title]);

  const report = useQuery({
    queryKey: ["layer", "report", tab, filters],
    queryFn: () => fetchReport(tab, filters),
    staleTime: 60_000,
  });
  const set = (name: string, value: string) => { setFilters((f) => ({ ...f, [name]: value })); setShown(40); };

  if (report.isLoading) return <Loading label="Building report…" />;
  if (report.isError && !report.data) {
    return <EmptyOrError icon="⚠️" message={(report.error as Error)?.message ?? "Could not load."} onRetry={report.refetch} />;
  }
  const data = report.data!;
  // With the totals sent first, the closing "Total" row is not drawn a second time at the foot. An older
  // server sends no totals, and the rows are then drawn exactly as before.
  const totals = data.totals ?? [];
  const lines = totals.length && data.rows.length && ["Total", "Net"].includes(data.rows[data.rows.length - 1][0])
    ? data.rows.slice(0, -1) : data.rows;
  const rows = lines.slice(0, shown);

  return (
    <ScrollView contentContainerStyle={{ padding: spacing.md, paddingBottom: spacing.xxl }}>
      {data.filters.map((f) => (
        <FilterControl key={f.name} filter={f} value={filters[f.name] ?? ""} onChange={(v) => set(f.name, v)} />
      ))}
      {data.criteria ? <Text style={styles.criteria}>{data.criteria}</Text> : null}
      {totals.length ? (
        <Card style={{ marginBottom: spacing.md }}>
          {totals.map(([head, value], i) => (
            <View key={i} style={styles.kv}>
              <Text style={styles.k}>{head}</Text>
              <Text style={styles.totalValue}>{value}</Text>
            </View>
          ))}
        </Card>
      ) : null}
      {rows.length === 0 ? <EmptyOrError icon="📄" message="No rows for these filters." /> : null}
      {rows.map((row, i) => (
        <Card key={i} style={{ marginBottom: spacing.sm }}>
          <Text style={styles.rowTitle}>{row[0] || "-"}</Text>
          {row.slice(1).map((cell, j) => (cell === "" ? null : (
            <View key={j} style={styles.kv}>
              <Text style={styles.k}>{data.headers[j + 1]}</Text>
              <Text style={styles.v}>{cell}</Text>
            </View>
          )))}
        </Card>
      ))}
      {shown < lines.length ? (
        <Button title={`Show more (${lines.length - shown} left)`} variant="ghost" onPress={() => setShown((n) => n + 40)} />
      ) : null}
    </ScrollView>
  );
}

function FilterControl({ filter, value, onChange }: { filter: LayerReportFilter; value: string; onChange: (v: string) => void }) {
  const styles = useStyles();
  const { colors } = useTheme();
  const options = useLayerOptions(filter.type === "select" ? filter.options_url : undefined);
  if (filter.type === "date") {
    return (
      <View style={styles.filter}>
        <Text style={styles.k}>{filter.label}</Text>
        <DateField value={value} onChange={onChange} placeholder="Any date" clearable />
      </View>
    );
  }
  return (
    <View style={styles.filter}>
      <Text style={styles.k}>{filter.label}</Text>
      <ScrollView horizontal showsHorizontalScrollIndicator={false}>
        {[{ value: "", label: "All" }, ...(options.data ?? [])].map((o) => (
          <Pressable key={String(o.value) || "all"} onPress={() => onChange(String(o.value))}
            style={[styles.chip, value === String(o.value) && { backgroundColor: colors.layer, borderColor: colors.layer }]}>
            <Text style={[styles.chipText, value === String(o.value) && { color: "#fff" }]}>{o.label}</Text>
          </Pressable>
        ))}
      </ScrollView>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  // Its own tinted panel with an edge, so the section list reads as a column apart from the tabs.
  rail: { flexGrow: 0, flexShrink: 0, backgroundColor: c.surfaceAlt, borderRightWidth: 1, borderRightColor: c.borderStrong },
  railContent: { paddingTop: spacing.md, paddingLeft: spacing.sm, paddingRight: spacing.xs, paddingBottom: spacing.xxl, gap: spacing.xs },
  // The section list is a one-column grid of the same boxed cells the tabs use.
  railItem: { alignItems: "center", justifyContent: "center", minHeight: 86, paddingVertical: spacing.sm, paddingHorizontal: 2, gap: spacing.xs,
    borderRadius: 14, borderWidth: 1, borderColor: c.border, backgroundColor: c.surface },
  railIcon: { width: 34, height: 34, borderRadius: 34 / 3, alignItems: "center", justifyContent: "center" },
  railText: { ...type.caption, fontSize: 11, fontWeight: "700", color: c.text, textAlign: "center" },
  pane: { padding: spacing.md, paddingBottom: spacing.xxl },
  paneHead: { flexDirection: "row", alignItems: "center", gap: spacing.sm, paddingBottom: spacing.sm, marginBottom: spacing.sm,
    borderBottomWidth: 1, borderBottomColor: c.border },
  paneTitle: { ...type.h3, color: c.text, flexShrink: 1 },
  content: { padding: spacing.md, paddingBottom: spacing.xxl },
  dashboard: { flexDirection: "row", alignItems: "center", gap: spacing.sm, borderWidth: 1, borderRadius: 12,
    paddingVertical: spacing.sm, paddingHorizontal: spacing.md, marginBottom: spacing.md },
  dashboardText: { flex: 1, fontSize: 14, fontWeight: "800" },
  tagline: { ...type.caption, color: c.textMuted, marginBottom: spacing.xs, paddingHorizontal: spacing.xs },
  kpiRow: { flexDirection: "row", gap: spacing.sm, marginBottom: spacing.md },
  kpiCell: { flex: 1, backgroundColor: c.surface, borderRadius: 12, borderTopWidth: 3, paddingVertical: spacing.sm, paddingHorizontal: spacing.sm, ...shadow(1) },
  kpiValue: { ...type.h3, color: c.text },
  kpiLabel: { ...type.caption, color: c.textMuted, marginTop: 2 },
  grid: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  tile: { minHeight: 86, alignItems: "center", justifyContent: "center", paddingVertical: spacing.md, paddingHorizontal: 2, gap: spacing.xs, ...shadow(1) },
  tileIcon: { width: 34, height: 34, borderRadius: 34 / 3, alignItems: "center", justifyContent: "center" },
  tileTitle: { ...type.caption, fontSize: 10, lineHeight: 12, fontWeight: "700", color: c.text, textAlign: "center" },
  chip: { borderWidth: 1, borderColor: c.border, borderRadius: 999, paddingHorizontal: 14, paddingVertical: 6, marginRight: 8, backgroundColor: c.surface },
  chipText: { color: c.text, fontSize: 13, fontWeight: "600" },
  rowEnd: { alignItems: "flex-end", gap: 4, maxWidth: 150 },
  rowFigure: { color: c.text, fontSize: 13, fontWeight: "700" },
  several: { flexDirection: "row", alignItems: "center", alignSelf: "flex-start", gap: 6, marginTop: spacing.sm,
    borderWidth: 1, borderRadius: 999, paddingHorizontal: 14, paddingVertical: 6 },
  severalText: { fontSize: 13, fontWeight: "700" },
  fab: { position: "absolute", right: 20, bottom: 24, width: 56, height: 56, borderRadius: 28, alignItems: "center", justifyContent: "center", elevation: 4 },
  criteria: { color: c.textMuted, fontSize: 12, marginBottom: spacing.sm },
  rowTitle: { color: c.text, fontSize: type.body?.fontSize ?? 15, fontWeight: "700", marginBottom: 4 },
  kv: { flexDirection: "row", justifyContent: "space-between", paddingVertical: 2 },
  totalValue: { color: c.text, fontSize: 15, fontWeight: "800" },
  k: { color: c.textMuted, fontSize: 12, marginBottom: 4 },
  v: { color: c.text, fontSize: 13, fontWeight: "600", flexShrink: 1, textAlign: "right", marginLeft: 12 },
  filter: { marginBottom: spacing.md },
}));
