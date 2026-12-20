import { useFocusEffect } from "@react-navigation/native";
import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { onlineManager, useInfiniteQuery } from "@tanstack/react-query";
import React, { useCallback, useMemo, useState } from "react";
import { FlatList, Pressable, RefreshControl, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import {
  cancelOnServer, deleteOnServer, draftFromServer, errorText, listChallans,
} from "@/api/lifting";
import { listResource } from "@/api/resources";
import { Row } from "@/api/types";
import { AppIcon } from "@/components/AppIcon";
import { EmptyOrError, Loading, SearchBar } from "@/components/ui";
import { kg, REGISTER_TABS } from "@/domain/lifting";
import { challanHtml } from "@/domain/liftingChallanHtml";
import { liftActions } from "@/domain/liftingActions";
import { LiftingDraft, patchDraft } from "@/domain/liftingDraft";
import { ModuleStackParams } from "@/navigation/types";
import { listDrafts, loadDraft, removeDraft, saveDraft } from "@/offline/liftingDraft";
import { queryClient } from "@/query/queryClient";
import { usePermissionsStore } from "@/store/permissionsStore";
import { makeStyles, radius, spacing, type } from "@/theme";
import { confirm, notify } from "@/ui/confirm";
import { docFromDraft } from "./doc";
import { GREEN } from "./LiftingUi";
import { CardAction, itemFromDraft, itemFromServer, LiftingRowCard, LiftItem } from "./LiftingRowCard";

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
  const can = usePermissionsStore((s) => s.canResource);
  const canAdd = can("ready-bird-lifting", "broiler", "add");
  const canEdit = can("ready-bird-lifting", "broiler", "edit");
  const canDelete = can("ready-bird-lifting", "broiler", "delete");
  const statuses = REGISTER_TABS.find((t) => t.key === tab)?.statuses ?? null;

  const q = useInfiniteQuery({
    queryKey: ["lifting", "register", tab, search],
    initialPageParam: "" as string,
    queryFn: async ({ pageParam }) => {
      if (pageParam) return listResource<Row>(pageParam);
      return listChallans({ page_size: 30, search: search.trim() || undefined });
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
  }, [serverRows]);

  useFocusEffect(useCallback(() => {
    void loadDrafts();
    if (onlineManager.isOnline()) void q.refetch();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadDrafts]));

  const items: LiftItem[] = useMemo(() => {
    const onServer = new Set(serverRows.map((r) => String(r.client_uuid)));
    const local = drafts.filter((d) => !onServer.has(d.uuid)).map(itemFromDraft);
    const remote = serverRows.map(itemFromServer);
    const needle = search.trim().toLowerCase();
    const matches = (i: LiftItem) => !needle
      || [i.challanNo, i.farm, i.buyer, i.vehicle].some((v) => v.toLowerCase().includes(needle));
    return [...local.filter(matches), ...remote]
      .filter((i) => !statuses || (statuses as string[]).includes(i.status));
  }, [serverRows, drafts, statuses, search]);

  const open = (item: LiftItem) => {
    if (item.waiting) return navigation.navigate("LiftingWizard", { uuid: item.uuid });
    // Open on the server: resume it while it is being worked on, read it once posted or cancelled.
    navigation.navigate("LiftingWizard", { serverRow: item.serverRow, uuid: item.uuid || undefined });
  };

  const [busyKey, setBusyKey] = useState<string | null>(null);
  const perms = { add: canAdd, edit: canEdit, delete: canDelete };

  /** The challan as the printed sheet: this phone's copy if it has one (it holds the signatures), else the server's. */
  const printIt = async (item: LiftItem) => {
    const now = new Date().toISOString();
    const mine = item.uuid ? await loadDraft(item.uuid) : null;
    const draft = mine ?? (item.serverRow ? await draftFromServer(item.serverRow, now) : null);
    if (!draft) throw new Error("This lifting is no longer on this phone.");
    navigation.navigate("DocumentPrint", {
      html: challanHtml(docFromDraft(draft, item.serverRow)), title: item.challanNo, action: "print",
    });
  };

  const cancelIt = async (item: LiftItem) => {
    const yes = await confirm({
      title: "Cancel this lifting?",
      message: `${item.challanNo} is closed with no birds taken off the batch, and cannot be reopened.`,
      confirmLabel: "Cancel Lifting", cancelLabel: "Keep it", destructive: true,
    });
    if (!yes) return;
    if (item.serverId) await cancelOnServer(item.serverId, "Cancelled from the phone");
    const mine = item.uuid ? await loadDraft(item.uuid) : null;
    if (mine) await saveDraft(patchDraft(mine, { status: "cancelled" }, new Date().toISOString()));
  };

  const deleteIt = async (item: LiftItem) => {
    const yes = await confirm({
      title: "Delete this lifting?",
      message: item.serverId
        ? `${item.challanNo} and its weighments are removed from the server.`
        : "It was never sent to the server; it is removed from this phone.",
      confirmLabel: "Delete", cancelLabel: "Keep it", destructive: true,
    });
    if (!yes) return;
    if (item.serverId) await deleteOnServer(item.serverId);
    if (item.uuid) await removeDraft(item.uuid);
  };

  const run = async (item: LiftItem, key: string, work: () => Promise<void>) => {
    setBusyKey(`${item.key}:${key}`);
    try {
      await work();
      if (key !== "print") {
        queryClient.invalidateQueries({ queryKey: ["lifting"] });
        await q.refetch().catch(() => undefined);
        await loadDrafts();
      }
    } catch (e) {
      notify(key === "print" ? "Could not print" : key === "cancel" ? "Could not cancel" : "Could not delete", errorText(e));
    } finally {
      setBusyKey(null);
    }
  };

  const actionsFor = (item: LiftItem): CardAction[] => liftActions(item, perms).map((a): CardAction => {
    const busy = busyKey === `${item.key}:${a.key}`;
    switch (a.key) {
      case "open":
        return { key: a.key, label: a.label, icon: a.label === "Edit" ? "pencil-outline" : "eye-outline",
                 tone: a.label === "Edit" ? "tint" : "info", onPress: () => open(item) };
      case "print":
        return { key: a.key, label: a.label, icon: "printer-outline", tone: "textMuted", busy,
                 onPress: () => void run(item, "print", () => printIt(item)) };
      case "cancel":
        return { key: a.key, label: a.label, icon: "cancel", tone: "warning", busy,
                 onPress: () => void run(item, "cancel", () => cancelIt(item)) };
      default:
        return { key: a.key, label: a.label, icon: "trash-can-outline", tone: "danger", busy,
                 onPress: () => void run(item, "delete", () => deleteIt(item)) };
    }
  });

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
      <View style={styles.top}>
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
