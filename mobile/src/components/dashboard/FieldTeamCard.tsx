/**
 * Field Team — Live: the web dashboard's block with its tools. Sync Now, Route History and the full
 * dashboard; the search and filters; the Farms layer; and a tap on a person for today's route.
 */
import { useQueryClient } from "@tanstack/react-query";
import React, { useEffect, useMemo, useRef, useState } from "react";
import { Keyboard, Linking, Pressable, Text, TextInput, View } from "react-native";
import { WebView } from "react-native-webview";

import {
  FieldFilters, syncFieldTeam, useFieldFarms, useFieldRoute, useFieldTeam,
} from "@/api/dashboard";
import { AppIcon, IconName } from "@/components/AppIcon";
import { PickSheet } from "@/components/documentForm";
import { FilterCell, FilterGrid } from "@/components/FilterGrid";
import { Badge, Card } from "@/components/ui";
import { fieldMapHtml, MapRoute, MapView } from "@/domain/fieldMap";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";

const NO_FILTERS: FieldFilters = { q: "", warehouse: "", group: "", designation: "", status: "" };
const STATUSES = ["online", "moving", "idle", "offline"].map((v) => ({
  value: v, label: v.charAt(0).toUpperCase() + v.slice(1),
}));
const FARM_STATUSES = ["active", "inactive", "all"] as const;

type Picking = "warehouse" | "group" | "designation" | "status";

export function FieldTeamCard({ onPage }: { onPage: (title: string, webReportName: string) => void }) {
  const styles = useStyles();
  const { colors } = useTheme();
  const queryClient = useQueryClient();
  const [filters, setFilters] = useState<FieldFilters>(NO_FILTERS);
  const [typed, setTyped] = useState("");
  const [picking, setPicking] = useState<Picking | null>(null);
  const [showFarms, setShowFarms] = useState(false);
  const [farmStatus, setFarmStatus] = useState<(typeof FARM_STATUSES)[number]>("active");
  const [picked, setPicked] = useState<{ id: number; name: string } | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [message, setMessage] = useState("");
  const view = useRef<MapView | null>(null);
  // Counts the Clear presses, so the map is drawn afresh even when nothing else changed.
  const [cleared, setCleared] = useState(0);

  const { data, isError } = useFieldTeam(filters);
  const route = useFieldRoute(picked?.id ?? null);
  const farms = useFieldFarms(showFarms ? farmStatus : "");

  // The search is asked once the typing pauses, as the web box does.
  useEffect(() => {
    const later = setTimeout(() => setFilters((f) => {
      if (f.q === typed.trim()) return f;
      view.current = null; // a different set of people: fit the map to them, as the web does
      return { ...f, q: typed.trim() };
    }), 400);
    return () => clearTimeout(later);
  }, [typed]);

  const sync = async () => {
    setSyncing(true);
    setMessage("");
    try {
      const runs = await syncFieldTeam();
      const failed = runs.filter((r) => r.status === "failed").length;
      setMessage(`Sync finished: ${runs.length} run(s), ${failed} failed.`);
      queryClient.invalidateQueries({ queryKey: ["field-team"] });
    } catch (e) {
      setMessage((e as { message?: string }).message || "Sync failed.");
    }
    setSyncing(false);
  };

  const options: Record<Picking, { title: string; list: { value: string; label: string }[] }> = {
    warehouse: { title: "Branch / Warehouse",
                 list: (data?.options?.warehouses ?? []).map((o) => ({ value: String(o.id), label: o.name })) },
    group: { title: "Department / Group",
             list: (data?.options?.groups ?? []).map((o) => ({ value: String(o.id), label: o.name })) },
    designation: { title: "Designation",
                   list: (data?.options?.designations ?? []).map((o) => ({ value: String(o.id), label: o.name })) },
    status: { title: "Status", list: STATUSES },
  };

  const people = data?.employees ?? [];
  const drawn: MapRoute | null = useMemo(() => {
    if (!picked || !route.data) return null;
    return {
      polyline: route.data.route?.polyline,
      stops: route.data.timeline
        .filter((t) => t.latitude != null && t.longitude != null && t.type !== "travel")
        .map((t) => ({ latitude: t.latitude as number, longitude: t.longitude as number,
                       label: t.label, type: t.type })),
    };
  }, [picked, route.data]);
  const html = useMemo(
    () => fieldMapHtml(data?.employees ?? [], showFarms ? farms.data ?? [] : [], drawn, view.current),
    [data, showFarms, farms.data, drawn, cleared],
  );

  /** Back to how the block opens: no search or filters, everyone live on a refitted map. */
  const clear = () => {
    Keyboard.dismiss();
    view.current = null;
    setTyped("");
    setFilters(NO_FILTERS);
    setPicked(null);
    setShowFarms(false);
    setFarmStatus("active");
    setMessage("");
    setCleared((n) => n + 1);
  };

  const tool = (label: string, icon: IconName, press: () => void, busy = false) => (
    <Pressable onPress={press} disabled={busy} accessibilityRole="button"
               style={[styles.tool, busy && styles.busy]}>
      <AppIcon name={icon} size={14} color={colors.tint} />
      <Text style={styles.toolText}>{label}</Text>
    </Pressable>
  );

  const box = (key: Picking) => {
    const { title, list } = options[key];
    const chosen = list.find((o) => o.value === filters[key])?.label;
    return (
      <FilterCell>
        <Pressable style={styles.box} onPress={() => setPicking(key)} accessibilityRole="button"
                   accessibilityLabel={title}>
          <View style={styles.flex}>
            <Text style={styles.boxLabel} numberOfLines={1}>{title}</Text>
            <Text style={styles.boxValue} numberOfLines={1}>{chosen ?? "All"}</Text>
          </View>
          <AppIcon name="chevron-down" size={16} color={colors.textMuted} />
        </Pressable>
      </FilterCell>
    );
  };

  const tiles = [
    ["Online", data?.tiles?.online], ["Moving", data?.tiles?.moving],
    ["Offline", data?.tiles?.offline], ["Not Tracked", data?.tiles?.not_tracked],
  ] as const;

  return (
    <Card style={styles.card}>
      <View style={styles.head}>
        <AppIcon name="map-marker-outline" size={18} color={colors.tint} />
        <Text style={[styles.title, styles.flex]}>Field Team — Live</Text>
      </View>

      <View style={styles.tools}>
        {data?.can?.sync ? tool(syncing ? "Syncing…" : "Sync Now", "sync", sync, syncing) : null}
        {data?.can?.routes ? tool("Route History", "map-marker-path",
                                 () => onPage("Route History", "tracking_routes")) : null}
        {tool("Full Dashboard", "open-in-new", () => onPage("Live Dashboard", "tracking_dashboard"))}
      </View>
      {message ? <Text style={styles.note}>{message}</Text> : null}

      <TextInput value={typed} onChangeText={setTyped} placeholder="Search employee: name or ID…"
                 placeholderTextColor={colors.textFaint} style={styles.search} />
      <FilterGrid>
        {box("warehouse")}
        {box("group")}
        {box("designation")}
        {box("status")}
      </FilterGrid>

      <View style={styles.tools}>
        {data?.can?.farms ? (
          <Pressable onPress={() => setShowFarms(!showFarms)} accessibilityRole="switch"
                     accessibilityState={{ checked: showFarms }} style={[styles.chip, showFarms && styles.chipOn]}>
            <Text style={[styles.chipText, showFarms && styles.chipTextOn]}>Farms {showFarms ? "on" : "off"}</Text>
          </Pressable>
        ) : null}
        {showFarms ? FARM_STATUSES.map((s) => (
          <Pressable key={s} onPress={() => setFarmStatus(s)} accessibilityRole="button"
                     accessibilityState={{ selected: farmStatus === s }}
                     style={[styles.chip, farmStatus === s && styles.chipOn]}>
            <Text style={[styles.chipText, farmStatus === s && styles.chipTextOn]}>
              {s.charAt(0).toUpperCase() + s.slice(1)}
            </Text>
          </Pressable>
        )) : null}
        <View style={styles.flex} />
        {tool("Clear", "filter-remove-outline", clear)}
      </View>

      <View style={styles.tiles}>
        {tiles.map(([label, value]) => (
          <View key={label} style={styles.tile}>
            <Text style={styles.count}>{value ?? "–"}</Text>
            <Text style={styles.faint} numberOfLines={1}>{label}</Text>
          </View>
        ))}
      </View>

      {data ? (
        <View style={styles.map}>
          <WebView
            key={cleared}
            originWhitelist={["*"]}
            source={{ html }}
            nestedScrollEnabled
            onMessage={(event) => { view.current = JSON.parse(event.nativeEvent.data); }}
            // A Google Maps link opens the phone's maps, not inside this small box.
            onShouldStartLoadWithRequest={(request) => {
              if (!request.url.startsWith("https://www.google.com/maps")) return true;
              Linking.openURL(request.url);
              return false;
            }}
          />
        </View>
      ) : null}

      {picked ? (
        <View style={styles.routeBar}>
          <View style={styles.flex}>
            <Text style={styles.name}>{picked.name}</Text>
            <Text style={styles.faint}>
              {route.isLoading ? "Loading…"
                : route.isError ? "Could not load route."
                  : route.data?.route
                    ? `${route.data.route.distance_km.toFixed(1)} km · ${route.data.route.stops_count} stop(s)`
                    : "No route recorded today yet."}
            </Text>
          </View>
          {tool("Back to Live", "arrow-left", () => setPicked(null))}
        </View>
      ) : null}

      {people.map((p) => (
        <Pressable key={p.employee_id} style={[styles.row, picked?.id === p.employee_id && styles.rowOn]}
                   disabled={!data?.can?.routes}
                   onPress={() => setPicked({ id: p.employee_id, name: p.name })}
                   accessibilityRole="button">
          <View style={styles.flex}>
            <Text style={styles.name}>{p.name}</Text>
            <Text style={styles.faint} numberOfLines={1}>
              {[p.designation, p.warehouse].filter(Boolean).join(" · ")}
            </Text>
          </View>
          <View style={styles.right}>
            <Badge label={p.status.charAt(0).toUpperCase() + p.status.slice(1)}
                   tone={p.status === "offline" ? "danger" : "success"} />
            <Text style={styles.faint}>{p.today_distance_km.toFixed(1)} km · {p.today_stops} stops</Text>
          </View>
        </Pressable>
      ))}
      {data && !people.length ? <Text style={styles.faint}>No live locations yet.</Text> : null}
      {isError ? <Text style={styles.faint}>Could not load the field team just now.</Text> : null}

      {picking ? (
        <PickSheet
          title={options[picking].title}
          options={[{ value: "", label: "All" }, ...options[picking].list]}
          value={filters[picking]}
          onPick={(value) => {
            view.current = null;
            setFilters((f) => ({ ...f, [picking]: value }));
            setPicking(null);
          }}
          onClose={() => setPicking(null)}
        />
      ) : null}
    </Card>
  );
}

const useStyles = makeStyles((colors) => ({
  card: { marginBottom: spacing.sm, gap: spacing.sm },
  head: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  flex: { flex: 1 },
  title: { ...type.title, color: colors.text },
  tools: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: spacing.xs },
  tool: {
    flexDirection: "row", alignItems: "center", gap: 4, borderWidth: 1, borderColor: colors.tint,
    borderRadius: radius.sm, paddingHorizontal: 6, paddingVertical: 5,
  },
  toolText: { ...type.caption, color: colors.tint, fontWeight: "700" },
  busy: { opacity: 0.5 },
  note: { ...type.caption, color: colors.textMuted },
  search: {
    ...type.label, color: colors.text, borderWidth: 1, borderColor: colors.border,
    borderRadius: radius.sm, paddingHorizontal: spacing.sm, paddingVertical: spacing.sm,
  },
  box: {
    flexDirection: "row", alignItems: "center", borderWidth: 1, borderColor: colors.border,
    borderRadius: radius.sm, paddingHorizontal: spacing.sm, paddingVertical: spacing.xs,
  },
  boxLabel: { fontSize: 10, color: colors.textMuted },
  boxValue: { ...type.label, color: colors.text },
  chip: {
    paddingHorizontal: spacing.sm, paddingVertical: 4, borderRadius: radius.pill,
    borderWidth: 1, borderColor: colors.border,
  },
  chipOn: { backgroundColor: colors.primaryLight, borderColor: colors.tint },
  chipText: { ...type.caption, color: colors.textMuted },
  chipTextOn: { color: colors.tint, fontWeight: "700" },
  tiles: { flexDirection: "row", gap: spacing.xs },
  tile: {
    flex: 1, borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm,
    paddingHorizontal: spacing.sm, paddingVertical: spacing.xs,
  },
  count: { ...type.title, color: colors.text },
  map: { height: 260, borderRadius: radius.md, overflow: "hidden" },
  routeBar: {
    flexDirection: "row", alignItems: "center", gap: spacing.sm, padding: spacing.sm,
    borderRadius: radius.sm, backgroundColor: colors.primaryLight,
  },
  row: {
    flexDirection: "row", alignItems: "center", gap: spacing.sm,
    paddingVertical: spacing.xs, paddingHorizontal: spacing.xs, borderRadius: radius.sm,
  },
  rowOn: { backgroundColor: colors.primaryLight },
  name: { ...type.label, color: colors.text },
  right: { alignItems: "flex-end", gap: 2 },
  faint: { ...type.caption, color: colors.textFaint },
}));
