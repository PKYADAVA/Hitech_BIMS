import { useFocusEffect } from "@react-navigation/native";
import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { onlineManager, useInfiniteQuery } from "@tanstack/react-query";
import React, { useCallback, useMemo, useState } from "react";
import { FlatList, Pressable, RefreshControl, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { errorText, fetchAllChallans, listChallans, stillOnServer } from "@/api/lifting";
import { listResource } from "@/api/resources";
import { Row } from "@/api/types";
import { toISODate } from "@/components/DatePicker";
import { AppIcon } from "@/components/AppIcon";
import { ListFilterBar } from "@/components/ListFilterBar";
import { EmptyOrError, Loading, SearchBar } from "@/components/ui";
import { kg, REGISTER_TABS } from "@/domain/lifting";
import { LiftingDraft } from "@/domain/liftingDraft";
import { registerCsv, registerHtml } from "@/domain/liftingRegisterExport";
import { ModuleStackParams } from "@/navigation/types";
import { listDrafts, removeDraft } from "@/offline/liftingDraft";
import { makeStyles, radius, spacing, type } from "@/theme";
import { notify } from "@/ui/confirm";
import { printSheet, sharePdf, shareCsv } from "@/utils/printing";
import { formatDate } from "@/utils/format";
import { changeFilters, ListFilterValues, serverParams } from "@/utils/listFilters";
import { GREEN } from "./LiftingUi";
import { itemFromDraft, itemFromServer, LiftingRowCard, LiftItem } from "./LiftingRowCard";
import { useLiftingActions } from "./useLiftingActions";

/** The website's filter bar: dates, month, year and branch, answered over every challan. */
const FILTERS = { filterOptionsPath: "/broiler/lifting-filters", placeFilters: [{ param: "branch" }] };
const PLACES = [{ param: "branch", label: "Branch", all: "All Branches" }];

/** Opens on the last 7 days, as the website's register does. */
function opening(): ListFilterValues {
  const from = new Date();
  from.setDate(from.getDate() - 6);
  return { from: toISODate(from), to: toISODate(new Date()), month: "", year: "", places: {} };
}

type Props = NativeStackScreenProps<ModuleStackParams, "LiftingRegister">;

/**
 * Every lifting: the ones on the server, and the ones that so far exist only on this phone.
 *
 * A draft the server already has (matched by its UUID) is shown once, from the server; a draft
 * that is waiting in the sync queue stays until the server shows it posted, and is then cleared
 * from the phone — it has done its job.
 */
export function LiftingRegisterScreen({ navigation, route }: Props) {
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const [tab, setTab] = useState(route.params?.tab ?? "all");
  const [search, setSearch] = useState("");
  const [drafts, setDrafts] = useState<LiftingDraft[]>([]);
  // Phone copies (by uuid) the website no longer has.
  const [gone, setGone] = useState<Set<string>>(new Set());
  const [filters, setFilters] = useState(opening);
  const statuses = REGISTER_TABS.find((t) => t.key === tab)?.statuses ?? null;
  const params = serverParams(FILTERS, filters, search.trim());

  const q = useInfiniteQuery({
    queryKey: ["lifting", "register", search, params],
    initialPageParam: "" as string,
    queryFn: async ({ pageParam }) => {
      if (pageParam) return listResource<Row>(pageParam);
      return listChallans({ page_size: 30, ...params });
    },
    getNextPageParam: (last) => last.pagination?.next ?? undefined,
  });

  const serverRows = useMemo(() => (q.data?.pages ?? []).flatMap((p) => p.items), [q.data]);

  const loadDrafts = useCallback(async () => {
    const mine = await listDrafts();
    // A queued draft the server now shows as posted has done its job.
    const posted = new Set(serverRows.filter((r) => r.status === "posted").map((r) => String(r.client_uuid)));
    const keep: LiftingDraft[] = [];
    for (const d of mine) {
      if ((d.queued || d.status === "posted") && posted.has(d.uuid)) await removeDraft(d.uuid);
      else keep.push(d);
    }
    setDrafts(keep);
    // A phone copy that has a server id but is missing from the list may have been deleted on the
    // website. Ask the server about each (there are few); only a clear "not found" marks it gone, so
    // being offline or a failed call never costs anyone their copy.
    const onList = new Set(serverRows.map((r) => String(r.client_uuid)));
    const doubtful = keep.filter((d) => d.serverId != null && !onList.has(d.uuid));
    if (!doubtful.length) { setGone(new Set()); return; }
    if (!onlineManager.isOnline()) return; // keep what was learned while there was a signal
    const checked = await Promise.all(doubtful.map(async (d) => [d.uuid, await stillOnServer(d.serverId as number)] as const));
    setGone(new Set(checked.filter(([, there]) => !there).map(([uuid]) => uuid)));
  }, [serverRows]);

  useFocusEffect(useCallback(() => {
    void loadDrafts();
    if (onlineManager.isOnline()) void q.refetch();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadDrafts]));

  const items: LiftItem[] = useMemo(() => {
    const onServer = new Set(serverRows.map((r) => String(r.client_uuid)));
    const local = drafts.filter((d) => !onServer.has(d.uuid)).map((d) => itemFromDraft(d, gone.has(d.uuid)));
    const remote = serverRows.map(itemFromServer);
    const needle = search.trim().toLowerCase();
    const matches = (i: LiftItem) => !needle
      || [i.challanNo, i.farm, i.buyer, i.vehicle].some((v) => v.toLowerCase().includes(needle));
    return [...local.filter(matches), ...remote]
      .filter((i) => !statuses || (statuses as string[]).includes(i.status));
  }, [serverRows, drafts, gone, statuses, search]);

  const { actionsFor, modal, open, canAdd } = useLiftingActions(navigation, async () => {
    await q.refetch().catch(() => undefined);
    await loadDrafts();
  });

  /** The register as the website's Print, PDF and CSV buttons give it: every challan the filters match, not just the page held. */
  const [exporting, setExporting] = useState<string | null>(null);
  const exportIt = async (how: "print" | "pdf" | "csv") => {
    setExporting(how);
    try {
      const rows = (await fetchAllChallans(params)).map(itemFromServer)
        .filter((i) => !statuses || (statuses as string[]).includes(i.status));
      if (!rows.length) return notify("Nothing to export", "No challans match these filters.");
      const range = filters.from || filters.to
        ? `${filters.from ? formatDate(filters.from) : "start"} to ${filters.to ? formatDate(filters.to) : "today"}` : "All dates";
      const tabName = REGISTER_TABS.find((t) => t.key === tab)?.label ?? "All";
      const name = `Lifting-Register-${filters.from || "all"}-${filters.to || "all"}`;
      if (how === "csv") await shareCsv(registerCsv(rows), name);
      else if (how === "pdf") await sharePdf(registerHtml(rows, `${range} · ${tabName}`), name);
      else await printSheet(registerHtml(rows, `${range} · ${tabName}`));
    } catch (e) {
      notify("Could not export", errorText(e));
    } finally {
      setExporting(null);
    }
  };

  // What the list on screen adds up to, as the website's register shows under its table.
  const sums = useMemo(() => {
    // Cancelled challans took no birds, so they stay out of the figures — except on their own tab.
    const live = tab === "cancelled" ? items : items.filter((i) => i.status !== "cancelled");
    return {
      count: items.length,
      birds: live.reduce((n, i) => n + i.birds, 0),
      weight: live.reduce((n, i) => n + Number(i.weight || 0), 0).toFixed(3),
    };
  }, [items, tab]);

  return (
    <View style={styles.screen}>
      {modal}
      <View style={styles.top}>
        <ListFilterBar
          values={filters}
          optionsPath={FILTERS.filterOptionsPath}
          places={PLACES}
          changed={JSON.stringify(filters) !== JSON.stringify(opening())}
          onChange={(patch) => setFilters((f) => changeFilters(f, patch))}
          onReset={() => setFilters(opening())}
        />
        <SearchBar value={search} onChangeText={setSearch} placeholder="Search challan / farm / vehicle / buyer" />
        <View style={styles.tabs}>
          {REGISTER_TABS.map((t) => (
            <Pressable key={t.key} onPress={() => setTab(t.key)} style={[styles.tab, tab === t.key && styles.tabOn]}
                       accessibilityRole="tab" accessibilityState={{ selected: tab === t.key }}>
              <Text style={[styles.tabText, tab === t.key && styles.tabTextOn]}>{t.label}</Text>
            </Pressable>
          ))}
        </View>
        {items.length ? (
          <View style={styles.sums}>
            <Text style={styles.sumsText}>{sums.count} challan{sums.count === 1 ? "" : "s"}</Text>
            <Text style={styles.sumsText}>{sums.birds.toLocaleString("en-IN")} birds</Text>
            <Text style={styles.sumsText}>{kg(sums.weight)} kg</Text>
          </View>
        ) : null}
        {items.length ? (
          <View style={styles.exports}>
            {([["print", "Print", "printer-outline"], ["pdf", "PDF", "file-pdf-box"], ["csv", "CSV", "file-delimited-outline"]] as const).map(
              ([how, text, icon]) => (
                <Pressable key={how} onPress={() => void exportIt(how)} disabled={!!exporting} hitSlop={6}
                           accessibilityRole="button" accessibilityLabel={`${text} the register`}
                           style={[styles.exportBtn, exporting === how && { opacity: 0.5 }]}>
                  <AppIcon name={icon} size={15} color={GREEN} />
                  <Text style={styles.exportText}>{exporting === how ? "…" : text}</Text>
                </Pressable>
              ))}
          </View>
        ) : null}
      </View>

      {q.isLoading && !items.length ? <Loading /> : (
        <FlatList
          data={items}
          keyExtractor={(i) => i.key}
          renderItem={({ item }) => <LiftingRowCard item={item} onPress={() => open(item)} actions={actionsFor(item)} />}
          contentContainerStyle={[styles.list, { paddingBottom: 96 + insets.bottom }]}
          refreshControl={<RefreshControl refreshing={q.isRefetching} onRefresh={() => { void q.refetch(); void loadDrafts(); }} />}
          onEndReached={() => q.hasNextPage && !q.isFetchingNextPage && q.fetchNextPage()}
          onEndReachedThreshold={0.4}
          initialNumToRender={8}
          windowSize={7}
          ListEmptyComponent={
            q.isError && !drafts.length
              ? <EmptyOrError title="Could not load the register" message="Check the connection and try again."
                              onRetry={() => q.refetch()} />
              : <EmptyOrError title="No liftings here" icon="🚚"
                              message={tab === "all" ? "Start one with New Lifting." : "Nothing in this tab yet."} />
          }
        />
      )}

      {canAdd ? (
        <View style={[styles.bar, { paddingBottom: Math.max(insets.bottom, spacing.md) }]}>
          <Pressable style={styles.newBtn} onPress={() => navigation.navigate("LiftingWizard", {})}
                     accessibilityRole="button" accessibilityLabel="New lifting">
            <AppIcon name="plus" size={22} color="#fff" />
            <Text style={styles.newText}>New Lifting</Text>
          </Pressable>
        </View>
      ) : null}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  top: { padding: spacing.lg, paddingBottom: spacing.sm, gap: spacing.sm, backgroundColor: colors.surface },
  tabs: { flexDirection: "row", gap: spacing.sm },
  tab: {
    flex: 1, alignItems: "center", paddingVertical: 7, borderRadius: radius.pill,
    backgroundColor: colors.surfaceAlt,
  },
  tabOn: { backgroundColor: GREEN },
  tabText: { ...type.label, color: colors.textMuted },
  sums: { flexDirection: "row", justifyContent: "space-between", paddingHorizontal: spacing.xs },
  exports: { flexDirection: "row", justifyContent: "flex-end", gap: spacing.sm },
  exportBtn: {
    flexDirection: "row", alignItems: "center", gap: 4, paddingHorizontal: spacing.sm, paddingVertical: 4,
    borderRadius: radius.pill, borderWidth: 1, borderColor: GREEN,
  },
  exportText: { ...type.caption, color: GREEN, fontWeight: "700" },
  sumsText: { ...type.caption, color: colors.textMuted, fontWeight: "700" },
  tabTextOn: { color: "#fff" },
  list: { padding: spacing.lg },
  bar: {
    position: "absolute", left: 0, right: 0, bottom: 0, padding: spacing.lg, backgroundColor: colors.surface,
    borderTopWidth: 1, borderTopColor: colors.border,
  },
  newBtn: {
    height: 54, borderRadius: radius.md, backgroundColor: GREEN, flexDirection: "row", gap: spacing.sm,
    alignItems: "center", justifyContent: "center",
  },
  newText: { color: "#fff", fontSize: 17, fontWeight: "800" },
}));
