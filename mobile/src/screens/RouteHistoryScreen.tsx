/**
 * Broiler > Tools & Utilities > Route History, as a screen of the app.
 *
 * The rounds that have been saved, filtered as the web page filters them, and one round opened to its
 * stops and how the drive compared with the plan. Copying a round, measuring it again and starting its
 * trip are the web page's own actions: the server checks the right each one needs.
 */
import { useQueryClient } from "@tanstack/react-query";
import React, { useState } from "react";
import { Alert, FlatList, Linking, Modal, Pressable, ScrollView, Share, Text, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import {
  deleteRoute, duplicateRoute, HistoryFilters, recalculateRoute, RouteHistory, RouteRow, startRouteTrip,
  useRouteDetail, useRouteHistory,
} from "@/api/routeScreens";
import { AppIcon } from "@/components/AppIcon";
import { DateField } from "@/components/DateField";
import { PickSheet } from "@/components/documentForm";
import { FilterGrid } from "@/components/FilterGrid";
import { RouteEditSheet } from "@/components/RouteEditSheet";
import { RouteFilterBox, RouteFilterField } from "@/components/RouteFilterBox";
import { Badge, Button, Card, EmptyOrError, Loading } from "@/components/ui";
import { dayLabel } from "@/domain/farmPlanner";
import { distanceText, setFilters, statusTone, supervisorsOf } from "@/domain/routeScreens";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";

const NO_FILTERS: HistoryFilters = { branch: "", supervisor: "", status: "", from_date: "", to_date: "" };

type Picking = "branch" | "supervisor" | "status";

const messageOf = (error: unknown, fallback: string) =>
  (error as { message?: string }).message || fallback;

export function RouteHistoryScreen() {
  const styles = useStyles();
  const { colors } = useTheme();
  const queryClient = useQueryClient();
  const [filters, setFilters_] = useState<HistoryFilters>(NO_FILTERS);
  // Open by default, so the filters are there without a tap.
  const [showFilters, setShowFilters] = useState(true);
  const [picking, setPicking] = useState<Picking | null>(null);
  const [openId, setOpenId] = useState<number | null>(null);

  const history = useRouteHistory(filters);
  const data = history.data;
  const set = (patch: Partial<HistoryFilters>) => setFilters_((f) => ({ ...f, ...patch }));

  const choices = {
    branch: { title: "Branch", value: filters.branch,
      list: [{ value: "", label: "All" }, ...(data?.branches ?? []).map((b) => ({ value: String(b.id), label: b.name }))] },
    supervisor: { title: "Supervisor", value: filters.supervisor,
      list: [{ value: "", label: "All" },
        ...supervisorsOf(data?.supervisors ?? [], filters.branch).map((s) => ({ value: String(s.id), label: s.name }))] },
    status: { title: "Status", value: filters.status,
      list: [{ value: "", label: "All" }, ...(data?.statuses ?? [])] },
  };
  const shown = (key: Picking) => choices[key].list.find((o) => o.value === choices[key].value)?.label ?? "All";
  const pick = (value: string) => {
    if (!picking) return;
    // A different branch drops a supervisor who is not in it.
    set(picking === "branch" ? { branch: value, supervisor: "" } : { [picking]: value });
    setPicking(null);
  };

  const refresh = () => {
    history.refetch();
    queryClient.invalidateQueries({ queryKey: ["route-detail"] });
  };

  const active = setFilters(filters);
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
          <Pressable onPress={() => setFilters_(NO_FILTERS)} accessibilityRole="button" style={styles.chip}>
            <Text style={styles.chipText}>Clear</Text>
          </Pressable>
        ) : null}
        <Pressable onPress={refresh} accessibilityRole="button" style={styles.chip}>
          <AppIcon name="refresh" size={13} color={colors.textMuted} />
          <Text style={styles.chipText}>Reload</Text>
        </Pressable>
      </View>
      {showFilters ? (
        <FilterGrid>
          <RouteFilterBox label="Branch" value={shown("branch")} onPress={() => setPicking("branch")} />
          <RouteFilterBox label="Supervisor" value={shown("supervisor")} onPress={() => setPicking("supervisor")} />
          <RouteFilterBox label="Status" value={shown("status")} onPress={() => setPicking("status")} />
          <RouteFilterField label="From">
            <DateField value={filters.from_date} onChange={(v) => set({ from_date: v })} clearable />
          </RouteFilterField>
          <RouteFilterField label="To">
            <DateField value={filters.to_date} onChange={(v) => set({ to_date: v })} clearable />
          </RouteFilterField>
        </FilterGrid>
      ) : null}
      <Text style={styles.hint}>{data ? `${data.routes.length} route(s)` : " "}</Text>
    </View>
  );

  if (history.isLoading && !data) return <Loading label="Loading routes…" />;
  if (history.isError && !data) {
    return <EmptyOrError message="Could not load the routes." onRetry={() => history.refetch()} />;
  }

  return (
    <View style={styles.screen}>
      <FlatList<RouteRow>
        data={data?.routes ?? []}
        keyExtractor={(r) => String(r.id)}
        ListHeaderComponent={header}
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
        ListEmptyComponent={<Text style={styles.empty}>No routes match these filters.</Text>}
        renderItem={({ item }) => (
          <Card onPress={() => setOpenId(item.id)} style={styles.card}>
            <View style={styles.line}>
              <Text style={[styles.title, styles.flex]}>{item.route_no}</Text>
              <Badge label={item.status_label} tone={statusTone(item.status)} />
            </View>
            <Text style={styles.meta}>
              {dayLabel(item.date)} · {item.branch || "—"} · {item.supervisor || "—"}
            </Text>
            <Text style={styles.strong}>
              {item.farms} farm(s) · {distanceText(item.distance_km, item.estimated)} · {item.duration} · {item.mode}
            </Text>
            {item.trip_no ? <Text style={styles.meta}>Trip {item.trip_no}</Text> : null}
          </Card>
        )}
      />

      {picking ? (
        <PickSheet title={choices[picking].title} options={choices[picking].list}
                   value={choices[picking].value} onPick={pick} onClose={() => setPicking(null)} />
      ) : null}

      {openId !== null ? (
        <RouteSheet id={openId} row={data?.routes.find((r) => r.id === openId)} can={data?.can}
                    onClose={() => setOpenId(null)} onChanged={refresh} />
      ) : null}
    </View>
  );
}

/** One round: what was planned, what was driven, and the actions the web page offers. */
function RouteSheet({ id, row, can, onClose, onChanged }: {
  id: number;
  row: RouteRow | undefined;
  can: RouteHistory["can"] | undefined;
  onClose: () => void;
  onChanged: () => void;
}) {
  const styles = useStyles();
  const detail = useRouteDetail(id);
  const [busy, setBusy] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);

  const run = (key: string, title: string, message: string, work: () => Promise<string>) => {
    Alert.alert(title, message, [
      { text: "Cancel", style: "cancel" },
      {
        text: title,
        onPress: async () => {
          setBusy(key);
          try {
            Alert.alert(title, await work());
            onChanged();
            if (key === "duplicate" || key === "delete") onClose();
          } catch (error) {
            Alert.alert("Not done", messageOf(error, "That did not go through."));
          } finally {
            setBusy(null);
          }
        },
      },
    ]);
  };

  const route = detail.data?.route;
  const stops = detail.data?.stops ?? [];
  const dev = detail.data?.deviation;
  const farms = stops.filter((s) => s.kind === "farm");
  const text = route
    ? `Route ${route.route_no} (${farms.length} farms, ${route.distance_km} km, ~${route.duration_label})\n`
      + farms.map((s, i) => `${i + 1}. ${s.label}`).join("\n")
    : "";
  const points = stops.filter((s) => s.latitude !== null && s.longitude !== null)
    .map((s) => `${s.latitude},${s.longitude}`);
  const navigate = points.length >= 2 ? `https://www.google.com/maps/dir/${points.join("/")}` : null;
  const notStarted = row ? !row.has_trip : false;

  return (
    <Modal visible animationType="slide" onRequestClose={onClose}>
      <SafeAreaView style={styles.sheet} edges={["top", "bottom"]}>
        <View style={styles.sheetHead}>
          <Text style={styles.sheetTitle}>{route?.route_no ?? row?.route_no ?? "Route"}</Text>
          <Pressable onPress={onClose} hitSlop={12}><Text style={styles.sheetClose}>Close</Text></Pressable>
        </View>
        {detail.isLoading ? <Loading label="Loading route…" /> : detail.isError || !route ? (
          <EmptyOrError message="Could not load this route." onRetry={() => detail.refetch()} />
        ) : (
          <ScrollView contentContainerStyle={styles.sheetBody}>
            {[
              ["Date", dayLabel(route.date)], ["Branch", route.branch || "—"],
              ["Supervisor", route.supervisor || "—"], ["Mode", route.mode],
              ["Planned", `${distanceText(route.distance_km, route.basis === "straight")} · ${route.duration_label}`],
              ["Trip", route.trip_no || "—"],
            ].map(([label, value]) => (
              <View key={label} style={styles.pair}>
                <Text style={styles.meta}>{label}</Text>
                <Text style={styles.strong}>{value}</Text>
              </View>
            ))}

            {dev && route.trip_no ? (
              <View style={styles.devBox}>
                <Text style={styles.strong}>Planned against driven</Text>
                <Text style={styles.meta}>
                  Farms visited {dev.visited_farms} of {dev.planned_farms}
                  {dev.sequence_changed ? " · order changed" : " · planned order"}
                </Text>
                <Text style={styles.meta}>
                  {dev.actual_distance_known
                    ? `Driven ${dev.actual_distance_km} km (${dev.extra_distance_km >= 0 ? "+" : ""}${dev.extra_distance_km} km)`
                      + (dev.efficiency_pct !== null ? ` · efficiency ${dev.efficiency_pct}%` : "")
                    : "No odometer reading yet"}
                </Text>
                {dev.missed_farms.length ? (
                  <Text style={styles.meta}>Not reached: {dev.missed_farms.join(", ")}</Text>
                ) : null}
              </View>
            ) : null}

            <Text style={[styles.strong, styles.gap]}>Visit order</Text>
            {stops.map((s) => (
              <View key={`${s.sequence}`} style={styles.stop}>
                <Text style={styles.seq}>{s.sequence}</Text>
                <View style={styles.flex}>
                  <Text style={styles.strong}>
                    {s.label}{s.kind === "start" ? " (Start)" : s.kind === "end" ? " (End)" : ""}
                  </Text>
                  {s.visited_at ? <Text style={styles.meta}>Visited {s.visited_at.slice(0, 16).replace("T", " ")}</Text> : null}
                </View>
                <Text style={styles.strong}>{s.leg_distance_km ? `${Number(s.leg_distance_km).toFixed(1)} km` : "—"}</Text>
              </View>
            ))}

            <View style={styles.actions}>
              <Button title="WhatsApp" variant="ghost"
                      onPress={() => Linking.openURL(`https://wa.me/?text=${encodeURIComponent(text)}`)} />
              {navigate ? <Button title="Navigate" variant="ghost" onPress={() => Linking.openURL(navigate)} /> : null}
              <Button title="Share / Copy" variant="ghost" onPress={() => Share.share({ message: text })} />
              {can?.duplicate ? (
                <Button title="Duplicate" variant="ghost" loading={busy === "duplicate"}
                        onPress={() => run("duplicate", "Duplicate", "Copy this round onto today?", async () => {
                          const made = await duplicateRoute(id);
                          return `Copied as ${made.route_no}.`;
                        })} />
              ) : null}
              {notStarted && can?.recalculate ? (
                <Button title="Recalculate" variant="ghost" loading={busy === "recalculate"}
                        onPress={() => run("recalculate", "Recalculate", "Measure the same farms again?", async () => {
                          await recalculateRoute(id);
                          return "Measured again.";
                        })} />
              ) : null}
              {can?.edit && row ? (
                row.edit_blocked ? <Text style={styles.meta}>{row.edit_blocked}</Text>
                  : <Button title="Edit" variant="ghost" onPress={() => setEditing(true)} />
              ) : null}
              {can?.delete && row && !row.delete_blocked ? (
                <Button title="Delete" variant="danger" loading={busy === "delete"}
                        onPress={() => run("delete", "Delete", `Delete route ${row.route_no}? This cannot be undone.`,
                          async () => {
                            const gone = await deleteRoute(id);
                            return `Route ${gone.deleted} deleted.`;
                          })} />
              ) : null}
              {notStarted && can?.start ? (
                <Button title="Start Trip" loading={busy === "start"}
                        onPress={() => run("start", "Start Trip", "Start the trip for this round?", async () => {
                          const trip = await startRouteTrip(id);
                          return `Trip ${trip.trip_no} started.`;
                        })} />
              ) : null}
            </View>
          </ScrollView>
        )}
        {editing ? (
          <RouteEditSheet id={id} onClose={() => setEditing(false)} onSaved={onChanged} />
        ) : null}
      </SafeAreaView>
    </Modal>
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
  hint: { ...type.caption, color: colors.textFaint },
  empty: { ...type.body, color: colors.textMuted, textAlign: "center", padding: spacing.lg },
  card: { gap: 2 },
  title: { ...type.title, color: colors.text },
  meta: { ...type.caption, color: colors.textMuted },
  strong: { ...type.label, color: colors.text },
  sheet: { flex: 1, backgroundColor: colors.bg },
  sheetHead: {
    flexDirection: "row", alignItems: "center", justifyContent: "space-between",
    padding: spacing.md, borderBottomWidth: 1, borderBottomColor: colors.border,
  },
  sheetTitle: { ...type.h3, color: colors.text },
  sheetClose: { ...type.label, color: colors.tint },
  sheetBody: { padding: spacing.md, gap: spacing.xs },
  pair: { flexDirection: "row", justifyContent: "space-between", gap: spacing.md },
  devBox: {
    borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm, padding: spacing.sm,
    backgroundColor: colors.surface, gap: 2, marginTop: spacing.sm,
  },
  gap: { marginTop: spacing.md },
  stop: {
    flexDirection: "row", alignItems: "center", gap: spacing.sm, paddingVertical: spacing.xs,
    borderBottomWidth: 1, borderBottomColor: colors.border,
  },
  seq: { ...type.label, color: colors.tint, width: 22, textAlign: "center" },
  actions: { gap: spacing.xs, marginTop: spacing.lg },
}));
