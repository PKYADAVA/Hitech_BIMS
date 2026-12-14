import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import React, { useEffect, useLayoutEffect, useState } from "react";
import { FlatList, Pressable, RefreshControl, ScrollView, Text, View } from "react-native";

import {
  AuditRow, DeviceRow, fetchAuditLog, fetchDevices, fetchExport, fetchLoginHistory, fetchSessions,
  fetchSummary, HistoryRow, SessionRow, signOutAll, signOutSessions,
} from "@/api/security";
import { FilterCell, FilterGrid } from "@/components/FilterGrid";
import { FormControl } from "@/components/form";
import { useHideOnScroll } from "@/components/HideOnScroll";
import {
  attempt, DeviceButtons, LinkButton, refreshSecurity, toneFor, useSecurityMe,
} from "@/components/securityParts";
import { Badge, Card, EmptyOrError, Loading, Screen, SearchBar } from "@/components/ui";
import { ModuleStackParams } from "@/navigation/types";
import { makeStyles, spacing, type } from "@/theme";
import { confirm, notify } from "@/ui/confirm";
import { shareCsv } from "@/utils/printing";

type Props = NativeStackScreenProps<ModuleStackParams, "SecurityDevices">;
type View_ = "sessions" | "devices" | "history" | "audit";

const VIEWS: { key: View_; title: string; needs: string[] }[] = [
  { key: "sessions", title: "Sessions", needs: ["sessions.view"] },
  { key: "devices", title: "Devices", needs: ["devices.view", "devices.approve"] },
  { key: "history", title: "Login history", needs: ["audit.view"] },
  { key: "audit", title: "Audit log", needs: ["audit.view"] },
];

const options = (pairs: [string, string][]) => pairs.map(([value, label]) => ({ value, label }));
const CHANNELS = options([["web", "Web"], ["android", "Android"]]);
const STATES = options([["active", "Active"], ["expired", "Expired"], ["revoked", "Revoked"],
  ["logged_out", "Signed out"], ["all", "All sessions"]]);
const TRUST = options([["trusted", "Trusted"], ["untrusted", "Untrusted"], ["blocked", "Blocked"]]);
const STATUSES = options([["pending", "Pending approval"], ["approved", "Approved"], ["trusted", "Trusted"],
  ["untrusted", "Untrusted"], ["blocked", "Blocked"], ["revoked", "Revoked"], ["rejected", "Rejected"]]);
const SORTS = options([["last_activity", "Last used first"], ["login", "Latest sign-in first"], ["user", "By user"]]);

const EVENTS: Record<string, string> = {
  login: "Signed in", failed: "Failed sign-in", refused: "Refused", logout: "Signed out",
  forced_logout: "Signed out by someone", expired: "Expired", registered: "New device",
};

const FETCH = { sessions: fetchSessions, devices: fetchDevices, history: fetchLoginHistory, audit: fetchAuditLog };
type AnyRow = SessionRow | DeviceRow | HistoryRow | AuditRow;

const EXPORTS = {
  sessions: ["sessions", "signed-in-devices"], devices: ["devices", "registered-devices"],
  history: ["login-history", "login-history"], audit: ["audit-logs", "security-audit-log"],
} as const;

/** The web's Signed-in Devices tab: sessions, devices and their approvals, and the records. */
export function SecurityDevicesScreen({ navigation }: Props) {
  const { scrollProps } = useHideOnScroll();
  const styles = useStyles();
  useLayoutEffect(() => navigation.setOptions({ title: "Signed-in Devices" }), [navigation]);

  const me = useSecurityMe();
  const open = VIEWS.filter((v) => v.needs.some(me.can));
  const [chosen, setChosen] = useState<View_ | null>(null);
  const view: View_ = chosen ?? open[0]?.key ?? "sessions";

  const [search, setSearch] = useState("");
  const [typed, setTyped] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => setTyped(search), 400);
    return () => clearTimeout(timer);
  }, [search]);
  const [filters, setFilters] = useState({ channel: "", state: "active", trust: "", status: "", sort: "last_activity" });
  const [picked, setPicked] = useState<number[]>([]);

  const params: Record<string, string> =
    view === "sessions" ? { search: typed, channel: filters.channel, state: filters.state, trust: filters.trust, sort: filters.sort }
    : view === "devices" ? { search: typed, platform: filters.channel, status: filters.status }
    : { search: typed };

  const summary = useQuery({
    queryKey: ["security", "summary"], queryFn: fetchSummary,
    enabled: me.can("sessions.view") || me.can("devices.view"),
  });
  const list = useInfiniteQuery({
    queryKey: ["security", view, params],
    queryFn: ({ pageParam }) => FETCH[view]({ ...params, page: pageParam }) as Promise<{
      rows: AnyRow[]; page: number; pages: number; total: number;
    }>,
    initialPageParam: 1,
    getNextPageParam: (last) => (last.page < last.pages ? last.page + 1 : undefined),
    enabled: open.length > 0,
  });
  const rows = list.data?.pages.flatMap((p) => p.rows) ?? [];

  const toggle = (id: number) =>
    setPicked((was) => (was.includes(id) ? was.filter((x) => x !== id) : [...was, id]));

  const signOut = async (ids: number[]) => {
    if (!(await confirm({
      title: "Sign out",
      message: ids.length === 1 ? "This person will have to sign in again on that device."
        : `Sign out ${ids.length} selected sessions?`,
      confirmLabel: "Sign out", destructive: true,
    }))) return;
    if (await attempt(() => signOutSessions(ids), "Signed out.")) setPicked([]);
  };

  const everyone = async () => {
    if (!(await confirm({
      title: "Force logout all",
      message: "Sign out everyone, on every device, except you here? People working now will have to sign in again.",
      confirmLabel: "Sign everyone out", destructive: true,
    }))) return;
    await attempt(() => signOutAll(), "Everyone else is signed out.");
  };

  const [exporting, setExporting] = useState(false);
  const exportList = async () => {
    const [path, name] = EXPORTS[view];
    setExporting(true);
    try {
      await shareCsv(await fetchExport(path, params), name);
    } catch (e) {
      notify("Not exported", (e as Error)?.message ?? "Try again.");
    } finally {
      setExporting(false);
    }
  };

  const select = (name: keyof typeof filters, label: string, list_: { value: string; label: string }[], clear?: string) => (
    <FilterCell>
      <FormControl
        field={{ name, label, type: "select", filter: true, options: list_, clearLabel: clear, placeholder: clear }}
        value={filters[name]}
        onChange={(v) => { setPicked([]); setFilters((was) => ({ ...was, [name]: v })); }} />
    </FilterCell>
  );

  const figures: [string, number | undefined][] = [
    ["Active Sessions", summary.data?.active_sessions],
    ["Registered Users", summary.data?.registered_users],
    ["Registered Devices", summary.data?.registered_devices],
    ["Untrusted Devices", summary.data?.untrusted_devices],
    ["Locked Users", summary.data?.locked_users],
  ];

  const header = (
    <View>
      {summary.data ? (
        <View style={styles.tiles}>
          {figures.map(([label, value]) => (
            <View key={label} style={styles.tile}>
              <Text style={styles.tileLabel} numberOfLines={1}>{label}</Text>
              <Text style={styles.tileValue}>{value}</Text>
            </View>
          ))}
        </View>
      ) : null}
      <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.chips}>
        {open.map((v) => (
          <Pressable key={v.key} style={[styles.chip, view === v.key && styles.chipOn]}
            accessibilityRole="tab" accessibilityState={{ selected: view === v.key }}
            onPress={() => { setChosen(v.key); setPicked([]); }}>
            <Text style={[styles.chipText, view === v.key && styles.chipTextOn]}>
              {v.title}
              {v.key === "devices" && summary.data?.pending_approvals ? ` (${summary.data.pending_approvals} waiting)` : ""}
            </Text>
          </Pressable>
        ))}
      </ScrollView>
      <SearchBar value={search} onChangeText={setSearch} placeholder="User, employee, device or IP" />
      {view === "sessions" || view === "devices" ? (
        <View style={styles.filters}>
          <FilterGrid>
            {select("channel", "Web or Android", CHANNELS, "-All-")}
            {view === "sessions" ? select("state", "Session", STATES) : select("status", "Status", STATUSES, "-All-")}
            {view === "sessions" ? select("trust", "Trust", TRUST, "-All-") : null}
            {view === "sessions" ? select("sort", "Sort", SORTS) : null}
          </FilterGrid>
        </View>
      ) : null}
      <View style={styles.bulk}>
        {view === "sessions" && picked.length && me.can("sessions.logout")
          ? <LinkButton title={`Force Logout Selected (${picked.length})`} danger onPress={() => signOut(picked)} />
          : null}
        {view === "sessions" && me.can("sessions.logout_all")
          ? <LinkButton title="Force Logout All" danger onPress={everyone} /> : null}
        {open.length
          ? <LinkButton title={exporting ? "Exporting…" : "Export"} disabled={exporting} onPress={exportList} />
          : null}
      </View>
    </View>
  );

  const openDevice = (id: number | null) => { if (id) navigation.navigate("SecurityDevice", { id }); };

  const render = ({ item }: { item: AnyRow }) => {
    if (view === "sessions") {
      const s = item as SessionRow;
      const may = s.status === "active" && !s.current && me.can("sessions.logout");
      return (
        <Card onPress={() => openDevice(s.device_id)} style={styles.card}>
          <View style={styles.head}>
            <Text style={styles.name} numberOfLines={1}>{s.employee || s.username}</Text>
            <Badge label={s.trust} tone={toneFor(s.trust)} />
            <Badge label={s.status_label} tone={toneFor(s.status)} />
          </View>
          <Text style={styles.meta}>{s.username}{s.current ? "  ·  this device" : ""}</Text>
          <Text style={styles.meta}>{[s.device_name, s.os, s.client, s.app_version].filter(Boolean).join("  ·  ")}</Text>
          <Text style={styles.meta}>Signed in {s.login_at}  ·  last used {s.last_activity_at}</Text>
          <Text style={styles.meta}>{[s.ip_address, s.location].filter(Boolean).join("  ·  ")}</Text>
          <DeviceButtons deviceId={s.device_id ?? 0} status={s.device_status} trusted={s.is_trusted} own={s.current}
            permissions={me.permissions}
            extra={may ? (
              <>
                <LinkButton title={picked.includes(s.id) ? "✓ Selected" : "Select"} onPress={() => toggle(s.id)} />
                <LinkButton title="Sign out" danger onPress={() => signOut([s.id])} />
              </>
            ) : null} />
        </Card>
      );
    }
    if (view === "devices") {
      const d = item as DeviceRow;
      return (
        <Card onPress={() => openDevice(d.id)} style={styles.card}>
          <View style={styles.head}>
            <Text style={styles.name} numberOfLines={1}>{d.employee || d.username}</Text>
            {d.locked ? <Badge label="Locked" tone="warning" /> : null}
            <Badge label={d.status_label} tone={toneFor(d.status_label)} />
          </View>
          <Text style={styles.meta}>{d.username}  ·  {d.device_name || "Device"}</Text>
          <Text style={styles.meta}>
            {[d.platform === "web" ? "Browser" : "Phone", d.device_model, d.app_version].filter(Boolean).join("  ·  ")}
          </Text>
          <Text style={styles.meta}>Registered {d.registered_at}  ·  seen {d.last_seen_at}</Text>
          <DeviceButtons deviceId={d.id} status={d.status} trusted={d.is_trusted} own={d.current} permissions={me.permissions} />
        </Card>
      );
    }
    if (view === "history") {
      const h = item as HistoryRow;
      return (
        <Card style={styles.card}>
          <Text style={styles.name}>{EVENTS[h.event] ?? h.event}  ·  {h.username}</Text>
          <Text style={styles.meta}>{h.time}  ·  {h.login_type === "web" ? "Web" : "App"}  ·  {h.ip_address}</Text>
          {h.details ? <Text style={styles.meta}>{h.details}</Text> : null}
        </Card>
      );
    }
    const a = item as AuditRow;
    return (
      <Card style={styles.card}>
        <Text style={styles.name}>{a.action.replace(/_/g, " ")}{a.user ? `  ·  ${a.user}` : ""}</Text>
        <Text style={styles.meta}>{a.time}  ·  by {a.by}  ·  {a.ip_address}</Text>
        {a.old || a.new ? <Text style={styles.meta}>{a.old || "—"}  →  {a.new || "—"}</Text> : null}
      </Card>
    );
  };

  if (me.isLoading) return <Screen><Loading /></Screen>;

  return (
    <Screen edges={["left", "right"]}>
      <FlatList
        {...scrollProps}
        data={rows}
        keyExtractor={(row) => `${view}-${row.id}`}
        style={styles.screen}
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
        refreshControl={<RefreshControl refreshing={list.isRefetching && !list.isFetchingNextPage}
          onRefresh={() => refreshSecurity()} />}
        ListHeaderComponent={header}
        renderItem={render}
        onEndReached={() => { if (list.hasNextPage && !list.isFetchingNextPage) void list.fetchNextPage(); }}
        ListFooterComponent={list.isFetchingNextPage ? <Loading /> : null}
        ListEmptyComponent={
          me.isError || list.isError ? (
            <EmptyOrError icon="⚠️" message={((me.error ?? list.error) as Error)?.message ?? "Could not load."}
              onRetry={() => (me.isError ? me.refetch() : list.refetch())} />
          ) : !open.length ? (
            <EmptyOrError icon="🔒" message="You do not have permission to see signed-in devices." />
          ) : list.isLoading ? (
            <Loading label="Loading…" />
          ) : (
            <EmptyOrError icon="📱" message="Nothing matches." />
          )
        }
      />
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  content: { padding: spacing.md, paddingBottom: spacing.xxl },
  tiles: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs, marginBottom: spacing.sm },
  tile: {
    flexGrow: 1, flexBasis: "30%", alignItems: "center", paddingVertical: 2,
    borderWidth: 1, borderColor: colors.border, borderRadius: 8, backgroundColor: colors.surface,
  },
  tileLabel: { ...type.caption, color: colors.textMuted },
  tileValue: { ...type.title, color: colors.text },
  chips: { gap: spacing.xs, paddingBottom: spacing.sm },
  chip: {
    paddingHorizontal: spacing.md, paddingVertical: 6, borderRadius: 999,
    borderWidth: 1, borderColor: colors.border, backgroundColor: colors.surface,
  },
  chipOn: { backgroundColor: colors.tint, borderColor: colors.tint },
  chipText: { ...type.caption, color: colors.text, fontWeight: "700" },
  chipTextOn: { color: colors.onDark },
  filters: { marginTop: spacing.sm },
  bulk: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs, marginVertical: spacing.sm },
  card: { marginBottom: spacing.sm, padding: spacing.md },
  head: { flexDirection: "row", alignItems: "center", gap: spacing.xs },
  name: { ...type.title, color: colors.text, flex: 1 },
  meta: { ...type.caption, color: colors.textMuted, marginTop: 2 },
}));
