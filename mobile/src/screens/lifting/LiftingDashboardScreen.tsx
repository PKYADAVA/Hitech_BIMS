import { useFocusEffect } from "@react-navigation/native";
import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { onlineManager, useQuery } from "@tanstack/react-query";
import React, { useCallback, useMemo, useState } from "react";
import { Pressable, RefreshControl, ScrollView, Text, View } from "react-native";

import { fetchSummary, listChallans } from "@/api/lifting";
import { AppIcon, IconName } from "@/components/AppIcon";
import { kg, totals } from "@/domain/lifting";
import { LiftingDraft } from "@/domain/liftingDraft";
import { ModuleStackParams } from "@/navigation/types";
import { listDrafts } from "@/offline/liftingDraft";
import { usePermissionsStore } from "@/store/permissionsStore";
import { makeStyles, radius, shadow, spacing, type } from "@/theme";
import { GREEN, GREEN_LIGHT } from "./LiftingUi";
import { itemFromDraft, itemFromServer, LiftingRowCard } from "./LiftingRowCard";
import { useLiftingActions } from "./useLiftingActions";

type Props = NativeStackScreenProps<ModuleStackParams, "LiftingDashboard">;

/**
 * Today's lifting at a glance, and the three things a supervisor does next: start one, pick one up
 * again, or look something up. The tiles come from the server; with no signal they are worked out
 * from what is on this phone and say so.
 */
export function LiftingDashboardScreen({ navigation }: Props) {
  const styles = useStyles();
  const [drafts, setDrafts] = useState<LiftingDraft[]>([]);
  const canAdd = usePermissionsStore((s) => s.canResource)("ready-bird-lifting", "broiler", "add");

  const { actionsFor, modal, open } = useLiftingActions(navigation, async () => {
    await Promise.all([summary.refetch(), recent.refetch(), listDrafts().then(setDrafts)]);
  });

  const summary = useQuery({ queryKey: ["lifting", "summary"], queryFn: fetchSummary, staleTime: 30_000, retry: 1 });
  const recent = useQuery({
    queryKey: ["lifting", "recent"], queryFn: () => listChallans({ page_size: 5 }), staleTime: 30_000, retry: 1,
  });

  useFocusEffect(useCallback(() => {
    void listDrafts().then(setDrafts);
    if (onlineManager.isOnline()) { void summary.refetch(); void recent.refetch(); }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []));

  const openDrafts = useMemo(() => drafts.filter((d) => !d.queued && d.status !== "posted" && d.status !== "cancelled"), [drafts]);
  const waiting = drafts.filter((d) => d.queued).length;
  const today = new Date().toISOString().slice(0, 10);

  // Offline: what this phone can say about today by itself.
  const local = useMemo(() => {
    const mine = drafts.filter((d) => d.header.date === today && d.status !== "cancelled");
    const all = totals(mine.flatMap((d) => d.weighments));
    return { count: mine.length, birds: all.birds, weight: all.weight };
  }, [drafts, today]);
  const fromServer = summary.data;
  const tiles: { icon: IconName; label: string; value: string }[] = [
    { icon: "truck-delivery-outline", label: "Today's Lifting", value: String(fromServer?.today_count ?? local.count) },
    { icon: "bird", label: "Birds Lifted", value: (fromServer?.birds ?? local.birds).toLocaleString("en-IN") },
    { icon: "scale-balance", label: "Total Weight", value: `${kg(fromServer?.weight ?? local.weight)} kg` },
    { icon: "file-clock-outline", label: "Pending Challans", value: String((fromServer?.pending_challans ?? 0) + (fromServer ? 0 : openDrafts.length)) },
  ];

  const latest = openDrafts[0];
  const resume = () => {
    if (openDrafts.length === 1) navigation.navigate("LiftingWizard", { uuid: latest.uuid });
    else navigation.navigate("LiftingRegister", { tab: "draft" });
  };

  const recentItems = [
    ...drafts.filter((d) => !(recent.data?.items ?? []).some((r) => String(r.client_uuid) === d.uuid)).map((d) => itemFromDraft(d)),
    ...(recent.data?.items ?? []).map(itemFromServer),
  ].slice(0, 5);

  return (
    <ScrollView style={styles.screen} contentContainerStyle={styles.body}
                refreshControl={<RefreshControl refreshing={summary.isRefetching}
                  onRefresh={() => { void summary.refetch(); void recent.refetch(); void listDrafts().then(setDrafts); }} />}>
      {modal}
      <View style={styles.tiles}>
        {tiles.map((t) => (
          <View key={t.label} style={[styles.tile, shadow(1)]}>
            <View style={styles.tileIcon}><AppIcon name={t.icon} size={18} color={GREEN} /></View>
            <Text style={styles.tileValue} numberOfLines={1} adjustsFontSizeToFit>{t.value}</Text>
            <Text style={styles.tileLabel}>{t.label}</Text>
          </View>
        ))}
      </View>
      {!fromServer && summary.isError ? (
        <Text style={styles.note}>Figures are from this phone only until it is back online.</Text>
      ) : null}
      {waiting ? (
        <Pressable style={styles.sync} onPress={() => navigation.navigate("LiftingRegister", { tab: "pending" })}>
          <AppIcon name="cloud-upload-outline" size={18} color="#92400e" />
          <Text style={styles.syncText}>{waiting} lifting{waiting === 1 ? "" : "s"} waiting to sync</Text>
        </Pressable>
      ) : null}

      <Text style={styles.h}>Quick actions</Text>
      <View style={styles.actions}>
        {canAdd ? (
          <Action icon="plus-circle-outline" label="New Lifting" primary
                  onPress={() => navigation.navigate("LiftingWizard", {})} />
        ) : null}
        <Action icon="play-circle-outline" label={openDrafts.length > 1 ? `Resume (${openDrafts.length})` : "Resume Lifting"}
                disabled={!openDrafts.length} onPress={resume} />
        <Action icon="format-list-bulleted" label="Lifting Register"
                onPress={() => navigation.navigate("LiftingRegister", undefined)} />
      </View>
      {!openDrafts.length ? <Text style={styles.note}>Nothing to resume on this phone.</Text> : null}

      <View style={styles.recentHead}>
        <Text style={styles.h}>Recent activity</Text>
        <Pressable onPress={() => navigation.navigate("LiftingRegister", undefined)} hitSlop={8}>
          <Text style={styles.link}>View all</Text>
        </Pressable>
      </View>
      {recentItems.length ? recentItems.map((item) => (
        <LiftingRowCard key={item.key} item={item} onPress={() => open(item)} actions={actionsFor(item)} />
      )) : (
        <Text style={styles.note}>{recent.isLoading ? "Loading…" : "No liftings yet."}</Text>
      )}
    </ScrollView>
  );
}

function Action({ icon, label, onPress, primary, disabled }: {
  icon: IconName; label: string; onPress: () => void; primary?: boolean; disabled?: boolean;
}) {
  const styles = useStyles();
  return (
    <Pressable onPress={onPress} disabled={disabled} accessibilityRole="button"
               style={[styles.action, primary && styles.actionPrimary, disabled && { opacity: 0.45 }]}>
      <AppIcon name={icon} size={26} color={primary ? "#fff" : GREEN} />
      <Text style={[styles.actionText, primary && { color: "#fff" }]} numberOfLines={2}>{label}</Text>
    </Pressable>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  body: { padding: spacing.lg, paddingBottom: spacing.xxl },
  tiles: { flexDirection: "row", flexWrap: "wrap", gap: spacing.md },
  tile: {
    width: "47.5%", backgroundColor: colors.surface, borderRadius: radius.md, padding: spacing.md, gap: 2,
  },
  tileIcon: {
    width: 32, height: 32, borderRadius: 16, backgroundColor: GREEN_LIGHT, alignItems: "center",
    justifyContent: "center", marginBottom: 4,
  },
  tileValue: { ...type.h2, color: colors.text },
  tileLabel: { ...type.caption, color: colors.textMuted },
  note: { ...type.caption, color: colors.textMuted, marginTop: spacing.sm },
  sync: {
    flexDirection: "row", alignItems: "center", gap: spacing.sm, marginTop: spacing.md, padding: spacing.md,
    backgroundColor: colors.warningLight, borderRadius: radius.md,
  },
  syncText: { ...type.label, color: "#92400e" },
  h: { ...type.h3, color: colors.text, marginTop: spacing.xl, marginBottom: spacing.sm },
  actions: { flexDirection: "row", gap: spacing.md },
  action: {
    flex: 1, alignItems: "center", justifyContent: "center", gap: 6, minHeight: 88, padding: spacing.sm,
    borderRadius: radius.md, borderWidth: 1, borderColor: GREEN, backgroundColor: colors.surface,
  },
  actionPrimary: { backgroundColor: GREEN },
  actionText: { ...type.label, color: colors.text, textAlign: "center" },
  recentHead: { flexDirection: "row", justifyContent: "space-between", alignItems: "flex-end" },
  link: { ...type.label, color: colors.tint },
}));
