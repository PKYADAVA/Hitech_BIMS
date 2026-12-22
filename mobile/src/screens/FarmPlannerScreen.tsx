/**
 * Broiler > Tools & Utilities > Map & Route Planner, as a screen of the app.
 *
 * Everything the web page does: the filters, templates and Auto-Suggest; the farms with the map and
 * its start point, colouring, labels, satellite and live supervisors; Calculate, the visit order,
 * sharing, Save Route and Save as template. The server works out every distance and checks every
 * right, through the web page's own code.
 */
import { useNavigation } from "@react-navigation/native";
import { useQueryClient } from "@tanstack/react-query";
import * as Location from "expo-location";
import React, { useEffect, useMemo, useState } from "react";
import { FlatList, Linking, Modal, Pressable, Share, Text, TextInput, View } from "react-native";

import { durationLabel } from "@/api/farmRoute";
import {
  calculateRoute, loadTemplate, PlannerFilters, saveRoute, saveTemplate, suggestFarms, useLiveSupervisors,
  usePlannerFarms, usePlannerOptions, usePlannerTemplates, useStartDistances,
} from "@/api/planner";
import { AppIcon, IconName } from "@/components/AppIcon";
import { PickSheet } from "@/components/documentForm";
import { FilterCell, FilterGrid } from "@/components/FilterGrid";
import { FarmSheet } from "@/components/planner/FarmSheet";
import { PlannerMap } from "@/components/planner/PlannerMap";
import { Badge, Button, EmptyOrError, Loading, SearchBar } from "@/components/ui";
import {
  capitalise, ColourMode, dayLabel, directionsUrl, inVisitOrder, km, pinColour, Plan, PlannerFarm,
  planStop, searchFarms, shareText, VISIT_NEVER, VISIT_OVERDUE, VISIT_STEPS,
} from "@/domain/farmPlanner";
import { MapState } from "@/domain/plannerMap";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";

const NO_FILTERS: PlannerFilters = {
  branch: "", supervisor: "", farm_status: "", batch_status: "", priority: "",
};

type Start = { label: string; latitude: number; longitude: number; source: "gps" | "map" | "branch" };
type Picking = keyof PlannerFilters | "mode" | "template";
type Tone = "info" | "success" | "warning" | "danger";

const messageOf = (error: unknown, fallback: string) =>
  (error as { message?: string }).message || fallback;

export function FarmPlannerScreen() {
  const styles = useStyles();
  const { colors } = useTheme();
  const navigation = useNavigation<any>();
  const queryClient = useQueryClient();

  const [filters, setFilters] = useState<PlannerFilters>(NO_FILTERS);
  const [showFilters, setShowFilters] = useState(true);
  const [mode, setMode] = useState("distance");
  const [picking, setPicking] = useState<Picking | null>(null);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [plan, setPlan] = useState<Plan | null>(null);
  const [planNo, setPlanNo] = useState(0);
  const [chosenStart, setChosenStart] = useState<Start | null>(null);
  const [placing, setPlacing] = useState(false);
  const [satellite, setSatellite] = useState(false);
  const [labels, setLabels] = useState(true);
  const [colourMode, setColourMode] = useState<ColourMode>("priority");
  const [live, setLive] = useState(false);
  const [full, setFull] = useState(false);
  const [focus, setFocus] = useState<MapState["focus"]>(null);
  const [tab, setTab] = useState<"farms" | "route">("farms");
  const [term, setTerm] = useState("");
  const [showMissing, setShowMissing] = useState(false);
  const [openFarm, setOpenFarm] = useState<number | null>(null);
  const [naming, setNaming] = useState<string | null>(null);
  const [busy, setBusy] = useState("");
  const [notice, setNotice] = useState<{ tone: Tone; text: string } | null>(null);

  const options = usePlannerOptions();
  const listing = usePlannerFarms(filters);
  const templates = usePlannerTemplates();
  const supervisors = useLiveSupervisors(live);
  const farms = listing.data?.farms ?? [];
  const missing = listing.data?.gps_missing ?? [];

  const branch = options.data?.branches.find((b) => String(b.id) === filters.branch);
  const start: Start | null = chosenStart
    ?? (branch && branch.latitude !== null && branch.longitude !== null
      ? { label: branch.name, latitude: branch.latitude, longitude: branch.longitude, source: "branch" }
      : null);
  const distances = useStartDistances(start, filters.branch, filters.supervisor);

  // A farm that has dropped out of the filter cannot stay selected, or a route would be
  // calculated over something nobody can see.
  useEffect(() => {
    if (!listing.data) return;
    const visible = new Set(listing.data.farms.map((f) => f.id));
    setSelected((now) => new Set([...now].filter((id) => visible.has(id))));
  }, [listing.data]);

  const choose = (next: Set<number>) => { setSelected(next); setPlan(null); };
  const toggle = (id: number) => {
    const next = new Set(selected);
    if (next.has(id)) next.delete(id); else next.add(id);
    choose(next);
  };
  const setFilter = (key: keyof PlannerFilters, value: string) => {
    setFilters((f) => {
      const next = { ...f, [key]: value };
      // Choosing a branch must not leave another branch's supervisor chosen.
      if (key === "branch") {
        const mine = options.data?.supervisors.find((s) => String(s.id) === f.supervisor);
        if (value && mine && String(mine.branch_id) !== value) next.supervisor = "";
      }
      return next;
    });
    if (key === "branch") setChosenStart(null);
    setPlan(null);
  };

  const placeStart = (next: Start) => {
    setChosenStart(next);
    setPlacing(false);
    setPlan(null);
    setFocus({ lat: next.latitude, lng: next.longitude, key: Date.now() });
  };

  const useMyLocation = async () => {
    setBusy("locate");
    setNotice(null);
    try {
      const { status } = await Location.requestForegroundPermissionsAsync();
      if (status !== "granted") {
        setNotice({ tone: "warning", text: "Location permission was denied — allow it, or use Set on map." });
      } else {
        const fix = await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.High });
        placeStart({ label: "My Location", source: "gps",
                     latitude: Number(fix.coords.latitude.toFixed(6)),
                     longitude: Number(fix.coords.longitude.toFixed(6)) });
      }
    } catch {
      setNotice({ tone: "warning",
                  text: "Could not get a location — check that Location is turned on, or use Set on map." });
    }
    setBusy("");
  };

  const calculate = async () => {
    if (!selected.size) {
      setNotice({ tone: "warning", text: "Select at least one farm before calculating a route." });
      return;
    }
    setBusy("calculate");
    setNotice(null);
    try {
      const next = await calculateRoute({
        farm_ids: [...selected], branch: filters.branch, mode, roundtrip: true,
        ...(chosenStart ? { start_label: chosenStart.label, start_latitude: chosenStart.latitude,
                            start_longitude: chosenStart.longitude } : {}),
      });
      setPlan(next);
      setPlanNo((n) => n + 1);
      setTab("route");
      if (next.estimated) {
        setNotice({ tone: "warning", text: "Routing service unavailable — showing straight-line estimates." });
      }
    } catch (error) {
      setNotice({ tone: "danger", text: messageOf(error, "The route could not be calculated.") });
    }
    setBusy("");
  };

  const planBody = () => ({
    plan, branch: filters.branch, supervisor: filters.supervisor, mode, roundtrip: true,
  });

  const save = async () => {
    setBusy("save");
    try {
      const saved = await saveRoute(planBody());
      setNotice({ tone: "success", text: `Route ${saved.route_no} saved.` });
      queryClient.invalidateQueries({ queryKey: ["my-route"] });
    } catch (error) {
      setNotice({ tone: "danger", text: messageOf(error, "The route could not be saved.") });
    }
    setBusy("");
  };

  const keepTemplate = async () => {
    const name = (naming ?? "").trim();
    if (!name) return;
    setNaming(null);
    try {
      const saved = await saveTemplate({ ...planBody(), template_name: name });
      setNotice({ tone: "success", text: `Template ${saved.template_name} saved.` });
      templates.refetch();
    } catch (error) {
      setNotice({ tone: "danger", text: messageOf(error, "Could not save the template.") });
    }
  };

  const applyTemplate = async (id: number) => {
    try {
      const data = await loadTemplate(id);
      setFilters((f) => ({
        ...f,
        branch: data.branch_id ? String(data.branch_id) : f.branch,
        supervisor: data.supervisor_id ? String(data.supervisor_id) : f.supervisor,
      }));
      if (data.mode) setMode(data.mode);
      choose(new Set(data.farm_ids));
      setNotice({ tone: "info", text: `Template ${data.template_name} loaded — ${data.farm_ids.length} farms `
        + "selected. Press Calculate Route to plan." });
    } catch (error) {
      setNotice({ tone: "danger", text: messageOf(error, "Could not load the template.") });
    }
  };

  const autoSuggest = async () => {
    setBusy("suggest");
    setNotice(null);
    try {
      const { farms: suggested } = await suggestFarms(filters.branch, filters.supervisor);
      if (!suggested.length) {
        setNotice({ tone: "info", text: "No farms need a visit right now — all are recently visited." });
      } else {
        const visible = new Set(farms.map((f) => f.id));
        const matched = suggested.filter((s) => visible.has(s.id));
        choose(new Set(matched.map((s) => s.id)));
        const top = suggested.slice(0, 5).map((s) => `${s.name} (${s.days_since_visit}d ago)`).join(", ");
        setNotice({ tone: "info", text: `${matched.length} farms auto-selected by visit urgency. Top picks: `
          + `${top}${suggested.length > 5 ? "…" : ""}. Press Calculate Route to plan.` });
      }
    } catch (error) {
      setNotice({ tone: "danger", text: messageOf(error, "Auto-suggest failed.") });
    }
    setBusy("");
  };

  const mapState: MapState = useMemo(() => {
    const now = new Date();
    return {
      pins: farms.map((f) => ({
        id: f.id, lat: f.latitude, lng: f.longitude, name: f.name,
        colour: pinColour(f, selected.has(f.id), colourMode, now),
        seq: planStop(plan, f.id)?.sequence ?? null,
      })),
      labels, satellite, picking: placing,
      start: start ? { lat: start.latitude, lng: start.longitude, label: start.label } : null,
      plan: plan ? {
        geometry: plan.geometry,
        stops: plan.stops.filter((s) => s.latitude !== null && s.longitude !== null).map((s) => ({
          lat: s.latitude as number, lng: s.longitude as number, seq: s.sequence, kind: s.kind,
          label: s.label, leg: s.leg_distance_km ? km(s.leg_distance_km) : "",
        })),
      } : null,
      live: live ? (supervisors.data?.supervisors ?? []).map((s) => ({
        lat: s.latitude, lng: s.longitude, name: s.name, status: s.status,
        tip: [`${s.name} — ${s.route_no}`, s.speed_kmh ? `${s.speed_kmh} km/h` : "",
              s.battery_pct !== null ? `${s.battery_pct}%` : ""].filter(Boolean).join(" · "),
      })) : [],
      fit: plan ? `plan:${planNo}` : `farms:${farms.map((f) => f.id).join(",")}`,
      focus,
    };
  }, [farms, selected, colourMode, plan, planNo, labels, satellite, placing, start?.latitude,
      start?.longitude, start?.label, live, supervisors.data, focus]);

  if (options.isLoading) return <Loading label="Loading the planner…" />;
  if (!options.data) {
    return <EmptyOrError message={messageOf(options.error, "Could not load the planner.")}
                         onRetry={() => options.refetch()} />;
  }
  const data = options.data;
  const duration = plan ? durationLabel(plan.minutes) : "—";
  const rows = inVisitOrder(searchFarms(farms, term, selected), plan);
  const sheetFarm = farms.find((f) => f.id === openFarm);

  // ---- the filter boxes -----------------------------------------------------
  const all = (label: string) => ({ value: "", label });
  const choices: Record<Picking, { title: string; value: string; list: { value: string; label: string }[] }> = {
    branch: { title: "Branch", value: filters.branch,
              list: [all("All Branches"), ...data.branches.map((b) => ({ value: String(b.id), label: b.name }))] },
    supervisor: { title: "Supervisor", value: filters.supervisor,
                  list: [all("All Supervisors"), ...data.supervisors
                    .filter((s) => !filters.branch || String(s.branch_id) === filters.branch)
                    .map((s) => ({ value: String(s.id), label: s.name }))] },
    farm_status: { title: "Farm Status", value: filters.farm_status,
                   list: [all("All"), { value: "active", label: "Active" },
                          { value: "inactive", label: "Inactive" }] },
    batch_status: { title: "Batch Status", value: filters.batch_status,
                    list: [all("All"), { value: "active", label: "Active" },
                           { value: "empty", label: "No Active Batch" }] },
    priority: { title: "Priority", value: filters.priority, list: [all("All"), ...data.priorities] },
    mode: { title: "Route Mode", value: mode, list: data.modes },
    template: { title: "Template", value: "",
                list: (templates.data?.templates ?? []).map((t) => ({
                  value: String(t.id), label: `${t.name} (${t.farm_count} farms, ${t.distance_km} km)` })) },
  };
  const pick = (value: string) => {
    if (picking === "mode") setMode(value);
    else if (picking === "template") { if (value) applyTemplate(Number(value)); }
    else if (picking) setFilter(picking, value);
  };
  const box = (key: Picking) => {
    const { title, value, list } = choices[key];
    const shown = key === "template" ? "Load Template" : list.find((o) => o.value === value)?.label ?? "All";
    return (
      <FilterCell>
        <Pressable style={styles.box} onPress={() => setPicking(key)} accessibilityRole="button"
                   accessibilityLabel={title}>
          <View style={styles.flex}>
            <Text style={styles.boxLabel}>{title}</Text>
            <Text style={styles.boxValue} numberOfLines={1}>{shown}</Text>
          </View>
          <AppIcon name="chevron-down" size={16} color={colors.textMuted} />
        </Pressable>
      </FilterCell>
    );
  };

  const chip = (label: string, on: boolean, press: () => void, icon?: IconName) => (
    <Pressable onPress={press} accessibilityRole="button" accessibilityState={{ selected: on }}
               style={[styles.chip, on && styles.chipOn]}>
      {icon ? <AppIcon name={icon} size={13} color={on ? colors.tint : colors.textMuted} /> : null}
      <Text style={[styles.chipText, on && styles.chipTextOn]}>{label}</Text>
    </Pressable>
  );

  const stat = (label: string, value: string) => (
    <View style={styles.stat} key={label}>
      <Text style={styles.statLabel} numberOfLines={1}>{label}</Text>
      <Text style={styles.statValue} numberOfLines={1}>{value}</Text>
    </View>
  );

  const map = (
    <PlannerMap tiles={data.tiles} state={mapState} onFarm={setOpenFarm}
                onTap={(lat, lng) => placeStart({ label: "Start point", source: "map",
                                                  latitude: lat, longitude: lng })} />
  );

  // ---- above the list -------------------------------------------------------
  const header = (
    <View style={styles.header}>
      <View style={styles.line}>
        {chip(showFilters ? "Hide filters" : "Filters", showFilters, () => setShowFilters(!showFilters),
              "filter-variant")}
        <View style={styles.flex} />
        {chip("Reload", false, () => { setPlan(null); listing.refetch(); templates.refetch(); }, "refresh")}
      </View>

      {showFilters ? (
        <FilterGrid>
          {box("branch")}{box("supervisor")}{box("farm_status")}{box("batch_status")}
          {box("priority")}{box("mode")}{box("template")}
        </FilterGrid>
      ) : null}

      <View style={styles.stats}>
        {stat("Total Farms", String(listing.data?.counts.total ?? "–"))}
        {stat("Selected", String(selected.size))}
        {stat("Total Visits", String(plan ? plan.farm_count : selected.size))}
        {stat(plan?.estimated ? "Distance (est.)" : "Total Distance", plan ? km(plan.distance_km) : "—")}
        {stat("Est. Time", duration)}
        {stat("Avg / Visit", plan?.farm_count ? km(plan.distance_km / plan.farm_count) : "—")}
      </View>

      {notice ? (
        <Pressable onPress={() => setNotice(null)} style={[styles.notice, styles[notice.tone]]}>
          <Text style={styles.noticeText}>{notice.text}</Text>
        </Pressable>
      ) : null}

      <View style={styles.line}>
        <Text style={styles.startText} numberOfLines={2}>
          Start: <Text style={styles.strong}>{start ? start.label : "not set"}</Text>
          {start ? (start.source === "branch" ? " (branch office)" : start.source === "gps"
            ? " (this phone)" : " (set on the map)") : ""}
        </Text>
        {chip(busy === "locate" ? "Locating…" : "My Location", false, useMyLocation, "crosshairs-gps")}
        {chip("Set on map", placing, () => setPlacing(!placing), "crosshairs")}
      </View>
      {placing ? <Text style={styles.hint}>Tap the map to place the start point.</Text>
        : !start ? <Text style={styles.hint}>Choose a branch that has a location, or set one on the map.</Text>
          : null}

      <View style={styles.line}>
        {chip("Satellite", satellite, () => setSatellite(!satellite))}
        {chip("Labels", labels, () => setLabels(!labels))}
        {chip("Last visit", colourMode === "visit",
              () => setColourMode(colourMode === "visit" ? "priority" : "visit"))}
        {chip("Live", live, () => setLive(!live))}
        <View style={styles.flex} />
        {chip("Full", false, () => setFull(true), "fullscreen")}
      </View>

      <View style={styles.map}>{full ? null : map}</View>
      {colourMode === "visit" ? (
        <View style={styles.legend}>
          {[...VISIT_STEPS, { label: ">30d", colour: VISIT_OVERDUE }, { label: "Never", colour: VISIT_NEVER }]
            .map((s) => (
              <View key={s.label} style={styles.legendItem}>
                <View style={[styles.dot, { backgroundColor: s.colour }]} />
                <Text style={styles.hint}>{s.label}</Text>
              </View>
            ))}
        </View>
      ) : null}

      {missing.length ? (
        <View style={styles.missing}>
          <Pressable onPress={() => setShowMissing(!showMissing)} style={styles.line} accessibilityRole="button">
            <AppIcon name="crosshairs-off" size={15} color={colors.danger} />
            <Text style={[styles.missingText, styles.flex]}>{missing.length} farm(s) with no GPS</Text>
            <AppIcon name={showMissing ? "chevron-up" : "chevron-down"} size={16} color={colors.danger} />
          </Pressable>
          {showMissing ? (
            <>
              {missing.map((f) => (
                <Text key={f.id} style={styles.meta}>
                  {[f.code, f.name, f.branch, f.supervisor].filter(Boolean).join(" · ")}
                </Text>
              ))}
              {data.can.capture ? (
                <Button title="Capture GPS" variant="ghost" onPress={() => navigation.navigate(
                  "List", { resourceKey: "broiler-farm-location-capture" })} />
              ) : null}
            </>
          ) : null}
        </View>
      ) : null}

      <View style={styles.tabs}>
        {(["farms", "route"] as const).map((t) => (
          <Pressable key={t} onPress={() => setTab(t)} style={[styles.tab, tab === t && styles.tabOn]}
                     accessibilityRole="tab" accessibilityState={{ selected: tab === t }}>
            <Text style={[styles.tabText, tab === t && styles.tabTextOn]}>
              {t === "farms" ? `Farms (${farms.length})` : "Route"}
            </Text>
          </Pressable>
        ))}
      </View>

      {tab === "farms" ? (
        <>
          <SearchBar value={term} onChangeText={setTerm} placeholder="Farm name, code or supervisor" />
          <View style={styles.line}>
            {chip("All", false, () => choose(new Set([...selected, ...rows.map((f) => f.id)])))}
            {chip("None", false, () => choose(new Set()))}
          </View>
        </>
      ) : null}

      {tab === "route" && plan ? (
        <View style={styles.summary}>
          {plan.estimated ? (
            <Text style={[styles.noticeText, styles.warning, styles.pad]}>
              These distances are estimates: the routing service could not be reached, so they are
              straight-line figures with a road allowance. Do not settle a travel claim on them.
            </Text>
          ) : null}
          {plan.priority_notes?.map((n) => <Text key={n} style={styles.meta}>• {n}</Text>)}
          {[
            ["Start Point", plan.stops[0]?.label ?? ""],
            ["End Point", plan.stops[plan.stops.length - 1]?.label ?? ""],
            ["Total Farms", String(plan.farm_count)],
            ["Total Distance", km(plan.distance_km)],
            ["Estimated Time", duration],
            ["Route Mode", data.modes.find((m) => m.value === mode)?.label ?? mode],
            ["Measured By", plan.basis === "road" ? `${plan.provider} (road)` : "straight line"],
          ].map(([label, value]) => (
            <View key={label} style={styles.pair}>
              <Text style={styles.meta}>{label}</Text>
              <Text style={styles.strong}>{value}</Text>
            </View>
          ))}
          <Text style={styles.sectionTitle}>Visit Order (Best Sequence)</Text>
        </View>
      ) : null}
    </View>
  );

  // ---- the rows -------------------------------------------------------------
  const farmRow = (farm: PlannerFarm) => {
    const chosen = selected.has(farm.id);
    const stop = planStop(plan, farm.id);
    const fromStart = distances.data?.distances[farm.id];
    return (
      <Pressable style={[styles.row, chosen && styles.rowOn]} onPress={() => toggle(farm.id)}
                 accessibilityRole="checkbox" accessibilityState={{ checked: chosen }}>
        <AppIcon name={chosen ? "checkbox-marked" : "checkbox-blank-outline"} size={20}
                 color={chosen ? colors.tint : colors.textMuted} />
        <View style={styles.flex}>
          <View style={styles.line}>
            {stop ? <Text style={styles.seq}>{stop.sequence}</Text> : null}
            <Text style={[styles.name, styles.shrink]} numberOfLines={1}>{farm.name}</Text>
            {farm.priority !== "normal"
              ? <Badge label={capitalise(farm.priority)} tone={farm.priority === "critical" ? "danger" : "warning"} />
              : null}
          </View>
          <Text style={styles.meta}>
            {[farm.code, farm.supervisor || "—", farm.branch].filter(Boolean).join(" · ")}
          </Text>
          <Text style={styles.meta}>
            {farm.batch_code
              ? `${farm.batch_code}${farm.batch_age !== null ? ` · ${farm.batch_age} days` : ""}`
              : "No active batch"}
            {farm.live_birds ? ` · ${farm.live_birds.toLocaleString("en-IN")} birds` : ""}
            {` · Last visit ${dayLabel(farm.last_visit)}`}
          </Text>
          {stop ? (
            <Text style={styles.meta}>
              {`From previous ${km(stop.leg_distance_km)} · cumulative ${km(stop.cumulative_distance_km)}`
                + ` · ${durationLabel(stop.leg_minutes)}`}
            </Text>
          ) : null}
          {fromStart !== undefined ? (
            <Text style={styles.meta}>
              From start {km(fromStart)}{distances.data?.basis === "straight" ? " (est.)" : ""}
            </Text>
          ) : null}
        </View>
        <Pressable onPress={() => setOpenFarm(farm.id)} hitSlop={10} accessibilityRole="button"
                   accessibilityLabel={`Details of ${farm.name}`}>
          <AppIcon name="information-outline" size={22} color={colors.tint} />
        </Pressable>
      </Pressable>
    );
  };

  const stops = plan?.stops ?? [];
  const share = plan ? shareText(plan, duration) : "";
  const footer = tab === "route" && plan ? (
    <View style={styles.header}>
      <View style={styles.line}>
        {chip("WhatsApp", false, () => Linking.openURL(`https://wa.me/?text=${encodeURIComponent(share)}`),
              "whatsapp")}
        {chip("Navigate", false, () => {
          const url = directionsUrl(plan);
          if (url) Linking.openURL(url);
        }, "navigation-variant")}
        {chip("Share / Copy", false, () => Share.share({ message: share }), "share-variant")}
      </View>
      {data.can.save ? (
        <View style={styles.line}>
          <View style={styles.flex}>
            <Button title="Save Route" onPress={save} loading={busy === "save"} />
          </View>
          <View style={styles.flex}>
            <Button title="Save as template" variant="ghost" onPress={() => setNaming("")} />
          </View>
        </View>
      ) : null}
    </View>
  ) : null;

  return (
    <View style={styles.screen}>
      <FlatList<any>
        data={tab === "farms" ? rows : stops}
        keyExtractor={(item) => (tab === "farms" ? `farm-${item.id}` : `stop-${item.sequence}`)}
        ListHeaderComponent={header}
        ListFooterComponent={footer}
        removeClippedSubviews={false}
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={styles.content}
        ListEmptyComponent={
          <Text style={styles.empty}>
            {tab === "route" ? "Select farms and choose Calculate Route."
              : listing.isLoading ? "Loading farms…"
                : listing.isError ? "Could not load the farms for this map."
                  : farms.length ? "No farm matches that search." : "No farms match these filters."}
          </Text>
        }
        renderItem={({ item }) => tab === "farms" ? farmRow(item) : (
          <View style={styles.row}>
            <Text style={styles.seq}>{item.sequence}</Text>
            <Text style={[styles.name, styles.flex]}>
              {item.label}{item.kind === "start" ? " (Start)" : item.kind === "end" ? " (End)" : ""}
            </Text>
            <Text style={styles.strong}>{item.leg_distance_km ? km(item.leg_distance_km) : "—"}</Text>
          </View>
        )}
      />

      <View style={styles.bar}>
        <View style={styles.flex}>
          <Button title={busy === "suggest" ? "Suggesting…" : "Auto-Suggest"} variant="ghost"
                  onPress={autoSuggest} disabled={busy === "suggest"} />
        </View>
        <View style={styles.flex}>
          <Button title={`Calculate Route${selected.size ? ` (${selected.size})` : ""}`} onPress={calculate}
                  loading={busy === "calculate"} />
        </View>
      </View>

      {picking ? (
        <PickSheet title={choices[picking].title} options={choices[picking].list} value={choices[picking].value}
                   onPick={pick} onClose={() => setPicking(null)} />
      ) : null}

      {sheetFarm ? (
        <FarmSheet
          farm={sheetFarm}
          selected={selected.has(sheetFarm.id)}
          onToggle={() => { toggle(sheetFarm.id); setOpenFarm(null); }}
          onShow={() => {
            setFocus({ lat: sheetFarm.latitude, lng: sheetFarm.longitude, key: Date.now() });
            setOpenFarm(null);
          }}
          onView={data.can.farm ? () => {
            setOpenFarm(null);
            navigation.navigate("List", { resourceKey: "broiler-farms" });
          } : undefined}
          onClose={() => setOpenFarm(null)}
        />
      ) : null}

      {full ? (
        <Modal visible animationType="fade" onRequestClose={() => setFull(false)}>
          <View style={styles.flex}>{map}</View>
          <Button title={placing ? "Tap the map to place the start" : "Close full screen"}
                  onPress={() => setFull(false)} />
        </Modal>
      ) : null}

      {naming !== null ? (
        <Modal visible transparent animationType="fade" onRequestClose={() => setNaming(null)}>
          <View style={styles.dialogShade}>
            <View style={styles.dialog}>
              <Text style={styles.sectionTitle}>Template name</Text>
              <TextInput value={naming} onChangeText={setNaming} autoFocus style={styles.input}
                         placeholder="e.g. Monday round" placeholderTextColor={colors.textFaint} />
              <Button title="Save" onPress={keepTemplate} disabled={!naming.trim()} />
              <Button title="Cancel" variant="ghost" onPress={() => setNaming(null)} />
            </View>
          </View>
        </Modal>
      ) : null}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  content: { padding: spacing.sm, paddingBottom: spacing.lg },
  header: { gap: spacing.sm, marginBottom: spacing.sm },
  line: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: spacing.xs },
  flex: { flex: 1 },
  shrink: { flexShrink: 1 },
  box: {
    flexDirection: "row", alignItems: "center", borderWidth: 1, borderColor: colors.border,
    borderRadius: radius.sm, paddingHorizontal: spacing.sm, paddingVertical: spacing.xs,
    backgroundColor: colors.surface,
  },
  boxLabel: { fontSize: 10, color: colors.textMuted },
  boxValue: { ...type.label, color: colors.text },
  chip: {
    flexDirection: "row", alignItems: "center", gap: 4, borderWidth: 1, borderColor: colors.border,
    borderRadius: radius.pill, paddingHorizontal: spacing.sm, paddingVertical: 5,
    backgroundColor: colors.surface,
  },
  chipOn: { borderColor: colors.tint, backgroundColor: colors.primaryLight },
  chipText: { ...type.caption, color: colors.textMuted },
  chipTextOn: { color: colors.tint, fontWeight: "700" },
  stats: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  stat: {
    flexGrow: 1, flexBasis: "31%", borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm,
    paddingHorizontal: spacing.sm, paddingVertical: spacing.xs, backgroundColor: colors.surface,
  },
  statLabel: { fontSize: 10, color: colors.textMuted },
  statValue: { ...type.title, color: colors.text },
  notice: { borderRadius: radius.sm, padding: spacing.sm },
  noticeText: { ...type.caption, color: colors.text },
  info: { backgroundColor: colors.infoLight },
  success: { backgroundColor: colors.successLight },
  warning: { backgroundColor: colors.warningLight },
  danger: { backgroundColor: colors.dangerLight },
  pad: { padding: spacing.sm, borderRadius: radius.sm },
  startText: { ...type.caption, color: colors.textMuted, flex: 1 },
  strong: { ...type.label, color: colors.text },
  hint: { ...type.caption, color: colors.textFaint },
  map: {
    height: 320, borderRadius: radius.md, overflow: "hidden", borderWidth: 1, borderColor: colors.border,
  },
  legend: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  legendItem: { flexDirection: "row", alignItems: "center", gap: 4 },
  dot: { width: 9, height: 9, borderRadius: 5 },
  missing: {
    borderWidth: 1, borderColor: colors.danger, borderRadius: radius.sm, padding: spacing.sm, gap: 4,
  },
  missingText: { ...type.label, color: colors.danger },
  tabs: { flexDirection: "row", borderBottomWidth: 1, borderBottomColor: colors.border },
  tab: { flex: 1, alignItems: "center", paddingVertical: spacing.sm },
  tabOn: { borderBottomWidth: 2, borderBottomColor: colors.tint },
  tabText: { ...type.label, color: colors.textMuted },
  tabTextOn: { color: colors.tint },
  summary: { gap: 4 },
  pair: { flexDirection: "row", justifyContent: "space-between", gap: spacing.sm },
  sectionTitle: { ...type.title, color: colors.text, marginTop: spacing.xs },
  row: {
    flexDirection: "row", alignItems: "center", gap: spacing.sm, padding: spacing.sm,
    borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm, marginBottom: spacing.xs,
    backgroundColor: colors.surface,
  },
  rowOn: { borderColor: colors.tint, backgroundColor: colors.primaryLight },
  name: { ...type.label, color: colors.text },
  meta: { ...type.caption, color: colors.textMuted },
  seq: {
    minWidth: 22, textAlign: "center", borderRadius: 11, overflow: "hidden", paddingHorizontal: 4,
    paddingVertical: 2, backgroundColor: "#2563eb", color: "#fff", fontSize: 11, fontWeight: "700",
  },
  empty: { ...type.caption, color: colors.textMuted, textAlign: "center", padding: spacing.md },
  bar: {
    flexDirection: "row", gap: spacing.sm, padding: spacing.sm, borderTopWidth: 1,
    borderTopColor: colors.border, backgroundColor: colors.surface,
  },
  dialogShade: {
    flex: 1, backgroundColor: "rgba(0,0,0,0.5)", justifyContent: "center", padding: spacing.lg,
  },
  dialog: { backgroundColor: colors.surface, borderRadius: radius.lg, padding: spacing.md, gap: spacing.sm },
  input: {
    ...type.body, color: colors.text, borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm,
    paddingHorizontal: spacing.sm, paddingVertical: spacing.sm,
  },
}));
