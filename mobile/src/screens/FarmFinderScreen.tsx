/**
 * Broiler > Tools & Utilities > Farm Distance Finder, as a native screen of the app.
 *
 * Pick where a vehicle starts (this phone, an office, a saved pickup point, a spot on the map, an address
 * or typed coordinates), tick farms, and the server measures road distance and time with the website
 * Finder's own code. The phone only sends the pickup and farm ids and shows what comes back; it never
 * measures a road, never writes a saved farm, pickup point or route, and does not queue a calculation
 * for later: a figure is either fresh from the server or not shown.
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Alert, AppState, FlatList, Linking, Pressable, Text, TextInput, View } from "react-native";
import * as Location from "expo-location";

import { useOnline } from "@/attendance/useAttendance";
import {
  calculateDistance, compareFarms, reverseAddress, searchAddress, useFinderFarms, useFinderOptions,
  useFinderPoints, Found,
} from "@/api/farmFinder";
import { durationLabel } from "@/api/farmRoute";
import { openLocationSettings } from "@/capture";
import { AppIcon, IconName } from "@/components/AppIcon";
import { PickSheet } from "@/components/documentForm";
import { PlannerMap } from "@/components/planner/PlannerMap";
import { Badge, Button, EmptyOrError, Loading, SearchBar } from "@/components/ui";
import { km } from "@/domain/farmPlanner";
import {
  accuracyLabel, basisLine, timePart, CalculateAnswer, CompareAnswer, CompareRow, describeFailure, directionsLink,
  FinderFarm, gpsFailure, GpsFailure, GpsFix, guarded, hasWork, isEstimate, locateOnce, lossWorthAsking, makeEpoch,
  nearestRow, needsCheck, outsideCoverage, parseCoordinates, parseWithin, Pickup, POOR_ACCURACY_M,
  searchFarms, visibleRows,
} from "@/domain/farmFinder";
import { MapState } from "@/domain/plannerMap";
import { withPrivilegedUI } from "@/lockSuppress";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";

type Tone = "info" | "success" | "warning" | "danger";
type Notice = { tone: Tone; text: string; retry?: () => void };
type Panel = "address" | "coords" | null;
type Sheet = "branch" | "office" | "saved" | null;

/**
 * What a person typed or ticked, kept while they leave the screen and come back (a phone call, a
 * lost signal, another screen). Held in memory only: figures from the server are never kept, and Clear
 * empties this too.
 */
interface Draft {
  pickup: Pickup | null; chosen: number[]; term: string; branch: string; within: string;
  coords: string; address: string;
}
const EMPTY_DRAFT: Draft = { pickup: null, chosen: [], term: "", branch: "", within: "", coords: "", address: "" };
let draft: Draft = EMPTY_DRAFT;

const BLUE = "#2563eb", GREY = "#94a3b8", GREEN = "#16a34a", AMBER = "#d97706";
const LOCATE_TIMEOUT_MS = 20_000;

/** Said before the phone's own permission dialog, so the person knows why it is about to appear. */
function explainLocation(): Promise<boolean> {
  return new Promise((resolve) => {
    Alert.alert(
      "Use your location?",
      "The Finder reads your location once, now, to set the pickup point. It is not saved, shared or tracked, "
        + "and nothing is read in the background.",
      [
        { text: "Not now", style: "cancel", onPress: () => resolve(false) },
        { text: "Continue", onPress: () => resolve(true) },
      ],
      { cancelable: true, onDismiss: () => resolve(false) },
    );
  });
}

/** Opens the page that can fix it, without the App Lock reading the trip to Settings as the app being put away. */
function openFix(action: GpsFix): void {
  void withPrivilegedUI(async () => {
    try { if (action === "location") await openLocationSettings(); else await Linking.openSettings(); }
    catch { /* nothing more can be done from here; the message stays up */ }
  });
}

export function FarmFinderScreen() {
  const styles = useStyles();
  const { colors } = useTheme();
  const online = useOnline();

  const options = useFinderOptions();
  const farmsQ = useFinderFarms();
  const pointsQ = useFinderPoints();
  const farms = farmsQ.data?.farms ?? [];
  const missing = farmsQ.data?.gps_missing ?? [];
  const coverage = farmsQ.data?.coverage ?? options.data?.coverage ?? null;

  const epoch = useRef(makeEpoch()).current;
  const [pickup, setPickup] = useState<Pickup | null>(draft.pickup);
  const [chosen, setChosen] = useState<Set<number>>(new Set(draft.chosen));
  const [term, setTerm] = useState(draft.term);
  const [branch, setBranch] = useState(draft.branch);
  const [within, setWithin] = useState(draft.within);
  const [coords, setCoords] = useState(draft.coords);
  const [address, setAddress] = useState(draft.address);
  const [panel, setPanel] = useState<Panel>(null);
  const [sheet, setSheet] = useState<Sheet>(null);
  const [found, setFound] = useState<Found[] | null>(null);
  const [single, setSingle] = useState<CalculateAnswer | null>(null);
  const [compared, setCompared] = useState<CompareAnswer | null>(null);
  const [gps, setGps] = useState<GpsFailure | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [busy, setBusy] = useState<"" | "locate" | "search" | "calculate" | "compare">("");
  const [tab, setTab] = useState<"farms" | "results">("farms");
  const [placing, setPlacing] = useState(false);
  // Map display preferences: Clear leaves these alone.
  const [satellite, setSatellite] = useState(false);
  const [labels, setLabels] = useState(true);
  const [showMap, setShowMap] = useState(true);
  const [focus, setFocus] = useState<MapState["focus"]>(null);
  const [resultNo, setResultNo] = useState(0);

  useEffect(() => {
    draft = { pickup, chosen: [...chosen], term, branch, within, coords, address };
  }, [pickup, chosen, term, branch, within, coords, address]);

  const withinFilter = parseWithin(within);
  const typedNotApplied = !!coords.trim() && !pickup;

  // A request still on its way is work too: Clear is how a person stops waiting for it.
  const work = busy !== "" || hasWork({
    pickup, chosen: chosen.size, term, branch, within, coords, address, single, compared,
    // A message is not work: after Clear its own note stays on screen, and Clear should rest.
    notice: null, pickedFarm: found,
  });

  // ---- the farm list ---------------------------------------------------------------------------
  const branches = useMemo(() => {
    const seen = new Map<string, string>();
    for (const f of farms) if (f.branch_id !== null && f.branch) seen.set(String(f.branch_id), f.branch);
    return [...seen].map(([value, label]) => ({ value, label })).sort((a, b) => a.label.localeCompare(b.label));
  }, [farms]);

  // A farm that has left the list (a filter, or a reload that no longer offers it) cannot stay ticked.
  useEffect(() => {
    if (!farmsQ.data) return;
    const known = new Set(farmsQ.data.farms.map((f) => f.id));
    setChosen((now) => (now.size && [...now].some((id) => !known.has(id))
      ? new Set([...now].filter((id) => known.has(id))) : now));
  }, [farmsQ.data]);

  const listed = useMemo(
    () => searchFarms(farms.filter((f) => !branch || String(f.branch_id) === branch), term),
    [farms, branch, term]);

  // ---- what a verdict means --------------------------------------------------------------------
  const rows = useMemo(() => visibleRows(compared?.rows ?? [], withinFilter.ok ? withinFilter.value : null),
                       [compared, within]);
  const nearest = useMemo(() => nearestRow(rows), [rows]);
  const rank = useMemo(() => new Map(rows.filter((r) => r.distance_km !== null).map((r, i) => [r.id, i + 1])),
                       [rows]);
  const byId = useMemo(() => new Map((compared?.rows ?? []).map((r) => [r.id, r])), [compared]);

  // ---- the pickup point ------------------------------------------------------------------------
  /** Every new pickup drops the figures measured from the old one, and any answer still on its way. */
  const place = useCallback((next: Pickup) => {
    epoch.bump();
    setBusy("");
    setSingle(null);
    setCompared(null);
    setFound(null);
    setGps(null);
    setNotice(null);
    setPlacing(false);
    setPickup(next);
    setFocus({ lat: next.latitude, lng: next.longitude, key: Date.now() });
    if (online && (next.source === "gps" || next.source === "map")) {
      // A readable address is a convenience: it fills in if it arrives in time and is dropped if not.
      guarded(epoch, () => reverseAddress(next)).then((out) => {
        if (!out.stale && out.ok && out.value.address) {
          setPickup((now) => (now && now.latitude === next.latitude && now.longitude === next.longitude
            ? { ...now, address: out.value.address } : now));
        }
      });
    }
  }, [online, epoch]);

  const locate = async () => {
    epoch.bump();
    setBusy("locate");
    setNotice(null);
    setGps(null);
    const out = await guarded(epoch, () => locateOnce({
      getPermission: () => Location.getForegroundPermissionsAsync(),
      requestPermission: () => withPrivilegedUI(() => Location.requestForegroundPermissionsAsync()),
      explain: explainLocation,
      servicesEnabled: () => Location.hasServicesEnabledAsync(),
      currentPosition: async () => {
        const fix = await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.High });
        return { latitude: fix.coords.latitude, longitude: fix.coords.longitude,
                 accuracy: fix.coords.accuracy ?? null, timestamp: fix.timestamp };
      },
      now: () => Date.now(), timeoutMs: LOCATE_TIMEOUT_MS,
    }));
    if (out.stale) return;   // cleared, or another pickup was chosen, while the phone was looking
    setBusy("");
    if (!out.ok) { setGps(gpsFailure("unavailable")); return; }
    if (!out.value.ok) {
      // "Not now" on the explanation: the person chose not to, so there is nothing to report.
      if (out.value.problem !== "cancelled") setGps(gpsFailure(out.value.problem));
      return;
    }
    place({ ...out.value.point, label: "My Location", source: "gps", accuracy: out.value.accuracy });
  };

  const applyCoordinates = () => {
    const point = parseCoordinates(coords);
    if (!point) {
      setNotice({ tone: "warning",
                  text: "That is not a usable position. Type latitude and longitude such as 26.4358, 82.5246, "
                    + "or paste a Google Maps link." });
      return;
    }
    place({ ...point, label: "Typed position", source: "typed" });
    setPanel(null);
  };

  const lookUp = async () => {
    const q = address.trim();
    if (q.length < 3) { setNotice({ tone: "warning", text: "Type at least three letters of the address." }); return; }
    if (!online) return;
    epoch.bump();
    setBusy("search");
    setNotice(null);
    setFound(null);
    const out = await guarded(epoch, () => searchAddress(q));
    if (out.stale) return;
    setBusy("");
    if (!out.ok) { setNotice({ tone: "danger", text: describeFailure(out.error, "The address search").message }); return; }
    if (!out.value.results.length) {
      setNotice({ tone: "info", text: "No place matched that. Try more of the address, or set the point on the map." });
      return;
    }
    setFound(out.value.results);
  };

  // ---- measuring -------------------------------------------------------------------------------
  const origin = pickup ? { latitude: pickup.latitude, longitude: pickup.longitude, label: pickup.label } : null;

  const refuse = (): string | null => {
    if (!online) return "You are offline. Distances are worked out on the server, so connect and try again.";
    if (!pickup) return "Choose a pickup point first.";
    return null;
  };

  const calculate = async (farmId?: number) => {
    const id = farmId ?? (chosen.size === 1 ? [...chosen][0] : null);
    const why = refuse() ?? (id === null ? "Tick exactly one farm to Calculate, or use Compare for several." : null);
    if (why || !origin || id === null) { setNotice({ tone: "warning", text: why ?? "" }); return; }
    epoch.bump();
    setBusy("calculate");
    setNotice(null);
    const out = await guarded(epoch, () => calculateDistance(origin, id));
    if (out.stale) return;
    setBusy("");
    if (!out.ok) {
      const f = describeFailure(out.error, "The distance");
      setNotice({ tone: f.kind === "refused" || f.kind === "no_access" ? "danger" : "warning", text: f.message,
                  retry: f.kind === "refused" || f.kind === "no_access" ? undefined : () => calculate(id) });
      return;
    }
    setSingle(out.value);
    setResultNo((n) => n + 1);
    setTab("results");
    // A route line is only worth drawing where it can be seen.
    if (farmId !== undefined) setShowMap(true);
  };

  const compare = async () => {
    const why = refuse() ?? (chosen.size ? null : "Tick at least one farm to compare.");
    if (why || !origin) { setNotice({ tone: "warning", text: why ?? "" }); return; }
    const ids = [...chosen];
    epoch.bump();
    setBusy("compare");
    setNotice(null);
    const out = await guarded(epoch, () => compareFarms(origin, ids));
    if (out.stale) return;
    setBusy("");
    if (!out.ok) {
      const f = describeFailure(out.error, "The comparison");
      setNotice({ tone: f.kind === "refused" || f.kind === "no_access" ? "danger" : "warning", text: f.message,
                  retry: f.kind === "refused" || f.kind === "no_access" ? undefined : compare });
      return;
    }
    setCompared(out.value);
    setSingle(null);
    setResultNo((n) => n + 1);
    setTab("results");
  };

  // Back from Settings (or any other app): the old location message may no longer be true, so drop it.
  useEffect(() => {
    const sub = AppState.addEventListener("change", (state) => {
      if (state === "active") setGps((now) => (now?.action ? null : now));
    });
    return () => sub.remove();
  }, []);

  // Back on the network after a failure: say so, and let the person retry; nothing runs by itself.
  const wasOnline = useRef(online);
  useEffect(() => {
    if (online && !wasOnline.current) {
      setNotice((now) => (now?.retry ? { ...now, tone: "info", text: "You are back online. Try again." } : now));
    }
    wasOnline.current = online;
  }, [online]);

  // ---- Clear -----------------------------------------------------------------------------------
  const clearAll = () => {
    // Anything still on its way (a location fix, an address, a distance) now belongs to a screen that is gone.
    epoch.bump();
    draft = EMPTY_DRAFT;
    setBusy("");
    setPickup(null); setChosen(new Set()); setTerm(""); setBranch(""); setWithin("");
    setCoords(""); setAddress(""); setPanel(null); setSheet(null); setFound(null);
    setSingle(null); setCompared(null); setGps(null); setPlacing(false);
    setFocus(null); setTab("farms");
    setNotice({ tone: "info", text: "Cleared. Saved farms, pickup points and routes are untouched." });
  };

  const askClear = () => {
    const lost = lossWorthAsking(chosen.size, typedNotApplied);
    if (!lost.length) { clearAll(); return; }
    Alert.alert("Clear the Finder?", `This will clear everything on this screen; ${lost.join("; ")}.`, [
      { text: "Keep", style: "cancel" },
      { text: "Clear", style: "destructive", onPress: clearAll },
    ]);
  };

  // ---- the map ---------------------------------------------------------------------------------
  const mapState: MapState = useMemo(() => ({
    pins: listed.map((f) => {
      const row = byId.get(f.id);
      const colour = nearest && nearest.id === f.id ? (nearest.verified ? GREEN : AMBER)
        : row && needsCheck(row) ? AMBER : chosen.has(f.id) ? BLUE : GREY;
      return { id: f.id, lat: f.latitude, lng: f.longitude, name: f.name, colour, seq: rank.get(f.id) ?? null };
    }),
    labels, satellite, picking: placing,
    start: pickup ? { lat: pickup.latitude, lng: pickup.longitude, label: pickup.label } : null,
    plan: single && pickup ? {
      geometry: single.geometry,
      stops: [
        // Both are "farm" stops so the map draws no extra pins: the pickup has its own S pin and the farm its own.
        { lat: pickup.latitude, lng: pickup.longitude, seq: 1, kind: "farm", label: pickup.label, leg: "" },
        { lat: single.farm.latitude, lng: single.farm.longitude, seq: 2, kind: "farm", label: single.farm.name,
          leg: single.distance_km === null ? "" : km(single.distance_km) },
      ],
    } : null,
    live: [],
    fit: single ? `route:${resultNo}` : compared ? `compare:${resultNo}` : `pins:${pickup ? `${pickup.latitude},${pickup.longitude}` : ""}:`
      + listed.map((f) => f.id).join(","),
    focus,
  }), [listed, byId, nearest, chosen, rank, labels, satellite, placing, pickup, single, compared, resultNo, focus]);

  if (options.isLoading || (farmsQ.isLoading && online)) return <Loading label="Loading the Finder…" />;
  if (!options.data || !farmsQ.data) {
    return (
      <EmptyOrError
        message={!online ? "You are offline and the farm list has not been saved on this phone yet. "
          + "Connect once to load it." : describeFailure(farmsQ.error ?? options.error, "The Finder").message}
        onRetry={() => { options.refetch(); farmsQ.refetch(); }} />
    );
  }
  const data = options.data;

  const toggle = (id: number) => setChosen((now) => {
    const next = new Set(now);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });

  // ---- little builders -------------------------------------------------------------------------
  const chip = (label: string, on: boolean, press: () => void, icon?: IconName, disabled = false) => (
    <Pressable onPress={press} disabled={disabled} accessibilityRole="button" accessibilityLabel={label}
               accessibilityState={{ selected: on, disabled }}
               style={[styles.chip, on && styles.chipOn, disabled && styles.off]}>
      {icon ? <AppIcon name={icon} size={13} color={on ? colors.tint : colors.textMuted} /> : null}
      <Text style={[styles.chipText, on && styles.chipTextOn]}>{label}</Text>
    </Pressable>
  );

  const offices = data.offices.map((o) => ({ value: String(o.id), label: o.name }));
  const saved = (pointsQ.data?.points ?? []).map((p) => ({ value: String(p.id), label: p.name, detail: p.address }));
  const sheets: Record<Exclude<Sheet, null>, { title: string; value: string; list: { value: string; label: string; detail?: string }[] }> = {
    branch: { title: "Branch", value: branch, list: [{ value: "", label: "All Branches" }, ...branches] },
    office: { title: "Branch office", value: "", list: offices },
    saved: { title: "Saved pickup point", value: "", list: saved },
  };
  const onPick = (value: string) => {
    if (sheet === "branch") setBranch(value);
    else if (sheet === "office") {
      const o = data.offices.find((x) => String(x.id) === value);
      if (o) place({ latitude: o.latitude, longitude: o.longitude, label: o.name, source: "office" });
    } else if (sheet === "saved") {
      const p = pointsQ.data?.points.find((x) => String(x.id) === value);
      if (p) place({ latitude: p.latitude, longitude: p.longitude, label: p.name, source: "saved", address: p.address });
    }
  };

  const outside = pickup ? outsideCoverage(pickup, coverage) : false;
  const poor = pickup?.source === "gps" && (pickup.accuracy ?? 0) > POOR_ACCURACY_M;

  const resultCard = (row: CompareRow) => {
    const isNearest = nearest?.id === row.id;
    const reached = row.distance_km !== null;
    return (
      <View style={[styles.row, isNearest && nearest?.verified && styles.rowNearest]}>
        <View style={styles.flex}>
          <View style={styles.line}>
            {rank.has(row.id) ? <Text style={styles.seq}>{rank.get(row.id)}</Text> : null}
            <Text style={[styles.name, styles.shrink]} numberOfLines={1}>{row.name}</Text>
            {isNearest ? <Badge label={isEstimate(compared) ? "Nearest (estimate)"
                                  : nearest?.verified ? "Nearest" : "Nearest (unverified)"}
                                tone={nearest?.verified && !isEstimate(compared) ? "success" : "warning"} /> : null}
            {needsCheck(row) ? <Badge label="Position needs checking" tone="warning" /> : null}
          </View>
          <Text style={styles.meta}>{[row.code, row.branch].filter(Boolean).join(" · ")}</Text>
          <Text style={styles.figure}>
            {reached ? `${km(row.distance_km)}${timePart(row.minutes, durationLabel)}` : "No road found"}
            {reached && isEstimate(compared) ? "  (estimate)" : ""}
          </Text>
          {row.snap_note ? <Text style={styles.warn}>{row.snap_note}</Text> : null}
          {isNearest && nearest && nearest.closerUnverified.length ? (
            <Text style={styles.warn}>
              {nearest.closerUnverified.length === 1 ? "A closer farm has" : `${nearest.closerUnverified.length} closer farms have`}
              {" a position that needs checking: "}
              {nearest.closerUnverified.map((id) => byId.get(id)?.name).filter(Boolean).join(", ")}.
            </Text>
          ) : null}
        </View>
        <View style={styles.actions}>
          {chip("Route", false, () => calculate(row.id), "map-marker-path", !reached || busy !== "" || !online)}
          {chip("Navigate", false, () => pickup && Linking.openURL(
            directionsLink(pickup, { latitude: row.latitude, longitude: row.longitude })), "navigation-variant")}
        </View>
      </View>
    );
  };

  const farmRow = (farm: FinderFarm) => {
    const on = chosen.has(farm.id);
    return (
      <Pressable style={[styles.row, on && styles.rowOn]} onPress={() => toggle(farm.id)}
                 accessibilityRole="checkbox" accessibilityState={{ checked: on }}
                 accessibilityLabel={`${farm.name}${on ? ", ticked" : ""}`}>
        <AppIcon name={on ? "checkbox-marked" : "checkbox-blank-outline"} size={20}
                 color={on ? colors.tint : colors.textMuted} />
        <View style={styles.flex}>
          <Text style={styles.name} numberOfLines={1}>{farm.name}</Text>
          <Text style={styles.meta} numberOfLines={1}>
            {[farm.code, farm.branch, farm.active ? "" : "Inactive"].filter(Boolean).join(" · ")}
          </Text>
          {farm.address ? <Text style={styles.meta} numberOfLines={1}>{farm.address}</Text> : null}
        </View>
      </Pressable>
    );
  };

  const header = (
    <View style={styles.header}>
      {!online ? (
        <View style={[styles.notice, styles.warning]} accessibilityRole="alert">
          <Text style={styles.noticeText}>
            You are offline. {farms.length ? "The farm list is the one saved on this phone. " : ""}Typing and ticking
            still work; distances need the server, so nothing is calculated or queued until you are back.
          </Text>
        </View>
      ) : null}

      <View style={styles.titleLine}>
        <Text style={[styles.title, styles.flex]}>Farm Distance Finder</Text>
        <Pressable onPress={askClear} disabled={!work} accessibilityRole="button" accessibilityLabel="Clear"
                   style={[styles.clear, !work && styles.off]}>
          <AppIcon name="broom" size={15} color={colors.danger} />
          <Text style={styles.clearText}>Clear</Text>
        </Pressable>
      </View>

      <View style={styles.card}>
        <Text style={styles.sectionTitle}>Pickup point</Text>
        {pickup ? (
          <View style={styles.pickup}>
            <View style={styles.flex}>
              <Text style={styles.strong} numberOfLines={1}>{pickup.label}</Text>
              <Text style={styles.meta}>
                {pickup.latitude.toFixed(5)}, {pickup.longitude.toFixed(5)}
                {pickup.accuracy != null ? ` · accuracy ${accuracyLabel(pickup.accuracy)}` : ""}
              </Text>
              {pickup.address ? <Text style={styles.meta} numberOfLines={2}>{pickup.address}</Text> : null}
            </View>
            <Pressable onPress={() => { epoch.bump(); setBusy(""); setPickup(null); setSingle(null); setCompared(null); }}
                       hitSlop={10} accessibilityRole="button" accessibilityLabel="Clear the pickup point">
              <AppIcon name="close-circle-outline" size={22} color={colors.textMuted} />
            </Pressable>
          </View>
        ) : <Text style={styles.hint}>Not set. Choose where the vehicle starts.</Text>}
        {poor ? <Text style={styles.warn}>This location is only accurate to {accuracyLabel(pickup?.accuracy)}. Check it on the map, or set the point by hand.</Text> : null}
        {outside ? <Text style={styles.warn}>This point is outside the area the road service covers, so expect a straight-line estimate.</Text> : null}

        <View style={styles.line}>
          {chip(busy === "locate" ? "Locating…" : "My Location", false, locate, "crosshairs-gps", busy === "locate")}
          {chip("Office", false, () => setSheet("office"), "office-building-outline", !offices.length)}
          {chip("Saved", false, () => setSheet("saved"), "bookmark-outline", !saved.length)}
          {chip("On map", placing, () => setPlacing(!placing), "crosshairs")}
          {chip("Address", panel === "address", () => setPanel(panel === "address" ? null : "address"), "magnify")}
          {chip("Coordinates", panel === "coords", () => setPanel(panel === "coords" ? null : "coords"), "keyboard-outline")}
        </View>
        {placing ? <Text style={styles.hint}>Tap the map to place the pickup point.</Text> : null}

        {gps ? (
          <View style={[styles.notice, styles.warning]}>
            <Text style={styles.noticeText}>{gps.message}</Text>
            {gps.action ? (
              <Button title={gps.action === "location" ? "Open Location Settings" : "Open App Settings"}
                      variant="ghost" onPress={() => openFix(gps.action as GpsFix)} />
            ) : null}
          </View>
        ) : null}

        {panel === "address" ? (
          <View style={styles.panel}>
            <View style={styles.line}>
              <TextInput value={address} onChangeText={setAddress} style={[styles.input, styles.flex]}
                         placeholder="Village, town or road" placeholderTextColor={colors.textFaint}
                         returnKeyType="search" onSubmitEditing={lookUp} accessibilityLabel="Address" />
              <Button title={busy === "search" ? "Searching…" : "Search"} onPress={lookUp}
                      disabled={!online || busy === "search"} />
            </View>
            {!online ? <Text style={styles.hint}>Address search needs the server; connect to use it.</Text> : null}
            {found?.map((f, i) => (
              <Pressable key={`${f.label}-${i}`} style={styles.found} accessibilityRole="button"
                         onPress={() => { place({ latitude: f.latitude, longitude: f.longitude, label: f.label.split(",")[0],
                                                  source: "address", address: f.label }); setPanel(null); }}>
                <Text style={styles.name} numberOfLines={2}>{f.label}</Text>
              </Pressable>
            ))}
          </View>
        ) : null}

        {panel === "coords" ? (
          <View style={styles.panel}>
            <View style={styles.line}>
              <TextInput value={coords} onChangeText={setCoords} style={[styles.input, styles.flex]}
                         placeholder="26.4358, 82.5246" placeholderTextColor={colors.textFaint}
                         autoCapitalize="none" autoCorrect={false} onSubmitEditing={applyCoordinates}
                         accessibilityLabel="Coordinates" />
              <Button title="Use" onPress={applyCoordinates} disabled={!coords.trim()} />
            </View>
            <Text style={styles.hint}>Latitude, longitude, a Google Maps link, or degrees-minutes-seconds.</Text>
          </View>
        ) : null}
      </View>

      {notice ? (
        <View style={[styles.notice, styles[notice.tone]]}>
          <Pressable onPress={() => setNotice(null)}><Text style={styles.noticeText}>{notice.text}</Text></Pressable>
          {notice.retry ? <Button title="Try again" variant="ghost" onPress={notice.retry}
                                  disabled={!online || busy !== ""} /> : null}
        </View>
      ) : null}

      <View style={styles.line}>
        {chip("Satellite", satellite, () => setSatellite(!satellite))}
        {chip("Labels", labels, () => setLabels(!labels))}
        {chip(showMap ? "Hide map" : "Show map", false, () => setShowMap(!showMap), "map-outline")}
        <View style={styles.flex} />
        <Text style={styles.hint}>{listed.length} on map</Text>
      </View>
      {showMap ? (
      <View style={styles.map}>
        <PlannerMap tiles={data.tiles} state={mapState}
                    onFarm={toggle}
                    onTap={(lat, lng) => place({ latitude: Number(lat.toFixed(6)), longitude: Number(lng.toFixed(6)),
                                                 label: "Map point", source: "map" })} />
      </View>
      ) : null}
      <View style={styles.line}>
        <View style={[styles.dot, { backgroundColor: BLUE }]} /><Text style={styles.hint}>Ticked</Text>
        <View style={[styles.dot, { backgroundColor: GREEN }]} /><Text style={styles.hint}>Nearest</Text>
        <View style={[styles.dot, { backgroundColor: AMBER }]} /><Text style={styles.hint}>Position unverified</Text>
      </View>

      {missing.length ? (
        <Text style={styles.warn}>{missing.length} farm(s) have no GPS recorded and cannot be measured.</Text>
      ) : null}

      <View style={styles.tabs}>
        {(["farms", "results"] as const).map((t) => (
          <Pressable key={t} onPress={() => setTab(t)} style={[styles.tab, tab === t && styles.tabOn]}
                     accessibilityRole="tab" accessibilityState={{ selected: tab === t }}>
            <Text style={[styles.tabText, tab === t && styles.tabTextOn]}>
              {t === "farms" ? `Farms (${listed.length})` : `Results${compared ? ` (${rows.length})` : ""}`}
            </Text>
          </Pressable>
        ))}
      </View>

      {tab === "farms" ? (
        <>
          <SearchBar value={term} onChangeText={setTerm} placeholder="Farm name or code" />
          <View style={styles.line}>
            {chip(branches.find((b) => b.value === branch)?.label ?? "All Branches", !!branch,
                  () => setSheet("branch"), "filter-variant", branches.length < 2)}
            {chip("All", false, () => setChosen(new Set([...chosen, ...listed.map((f) => f.id)])))}
            {chip("None", false, () => setChosen(new Set()))}
            <View style={styles.flex} />
            <Text style={styles.strong}>{chosen.size} selected</Text>
          </View>
        </>
      ) : (
        <View style={styles.results}>
          {single ? (
            <View style={styles.answer}>
              <Text style={styles.name}>{single.farm.name}</Text>
              <Text style={styles.figure}>
                {single.distance_km === null ? "No road found"
                  : `${km(single.distance_km)}${timePart(single.minutes, durationLabel)}`}
                {isEstimate(single) ? "  (estimate)" : ""}
              </Text>
              <Text style={isEstimate(single) ? styles.warn : styles.meta}>{basisLine(single)}</Text>
              {single.snap?.warnings?.map((w) => <Text key={w} style={styles.warn}>{w}</Text>)}
              <Text style={styles.meta}>Straight line {km(single.straight_km)}</Text>
              {pickup ? chip("Navigate", false, () => Linking.openURL(directionsLink(
                pickup, { latitude: single.farm.latitude, longitude: single.farm.longitude })), "navigation-variant") : null}
            </View>
          ) : null}
          {compared ? (
            <>
              <Text style={isEstimate(compared) ? styles.warn : styles.meta}>{basisLine(compared)}</Text>
              {compared.summary ? (
                <Text style={styles.meta}>
                  Average {km(compared.summary.average_km)}{timePart(compared.summary.average_minutes, durationLabel)} ·
                  calculated {new Date(compared.calculated_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}
                </Text>
              ) : null}
              <View style={styles.line}>
                <Text style={styles.meta}>Only within (km)</Text>
                <TextInput value={within} onChangeText={setWithin} keyboardType="numeric" style={[styles.input, styles.short]}
                           placeholder="any" placeholderTextColor={colors.textFaint} accessibilityLabel="Only within km" />
              </View>
              {!withinFilter.ok ? <Text style={styles.warn}>Type a distance above zero, or leave it blank.</Text> : null}
            </>
          ) : null}
        </View>
      )}
    </View>
  );

  const body: (FinderFarm | CompareRow)[] = tab === "farms" ? listed : rows;
  const emptyText = tab === "farms"
    ? (farms.length ? "No farm matches that." : "No farms with a recorded position.")
    : compared ? "No farm is within that distance." : single ? "" : "Choose a pickup point and farms, then Calculate or Compare.";

  return (
    <View style={styles.screen}>
      <FlatList<FinderFarm | CompareRow>
        data={body}
        keyExtractor={(item) => `${tab}-${item.id}`}
        ListHeaderComponent={header}
        ListEmptyComponent={emptyText ? <Text style={styles.empty}>{emptyText}</Text> : null}
        renderItem={({ item }) => (tab === "farms" ? farmRow(item as FinderFarm) : resultCard(item as CompareRow))}
        removeClippedSubviews={false}
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={styles.content}
      />
      <View style={styles.bar}>
        <View style={styles.flex}>
          <Button title="Calculate" variant="ghost" onPress={() => calculate()}
                  loading={busy === "calculate"} disabled={busy !== "" || !online || chosen.size !== 1 || !pickup} />
        </View>
        <View style={styles.flex}>
          <Button title={`Compare${chosen.size ? ` (${chosen.size})` : ""}`} onPress={compare}
                  loading={busy === "compare"} disabled={busy !== "" || !online || !chosen.size || !pickup} />
        </View>
      </View>
      {sheet ? (
        <PickSheet title={sheets[sheet].title} options={sheets[sheet].list} value={sheets[sheet].value}
                   onPick={onPick} onClose={() => setSheet(null)} />
      ) : null}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  content: { padding: spacing.sm, paddingBottom: spacing.lg },
  header: { gap: spacing.sm, marginBottom: spacing.sm },
  titleLine: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  title: { ...type.title, color: colors.text },
  clear: {
    flexDirection: "row", alignItems: "center", gap: 4, borderWidth: 1, borderColor: colors.danger,
    borderRadius: radius.pill, paddingHorizontal: spacing.sm, paddingVertical: 6,
  },
  clearText: { ...type.label, color: colors.danger },
  off: { opacity: 0.4 },
  card: {
    gap: spacing.sm, padding: spacing.sm, borderWidth: 1, borderColor: colors.border, borderRadius: radius.md,
    backgroundColor: colors.surface,
  },
  pickup: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  panel: { gap: spacing.xs },
  found: {
    padding: spacing.sm, borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm,
    backgroundColor: colors.surfaceAlt,
  },
  line: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: spacing.xs },
  flex: { flex: 1 },
  shrink: { flexShrink: 1 },
  chip: {
    flexDirection: "row", alignItems: "center", gap: 4, borderWidth: 1, borderColor: colors.border,
    borderRadius: radius.pill, paddingHorizontal: spacing.sm, paddingVertical: 5, backgroundColor: colors.surface,
  },
  chipOn: { borderColor: colors.tint, backgroundColor: colors.primaryLight },
  chipText: { ...type.caption, color: colors.textMuted },
  chipTextOn: { color: colors.tint, fontWeight: "700" },
  notice: { borderRadius: radius.sm, padding: spacing.sm, gap: spacing.xs },
  noticeText: { ...type.caption, color: colors.text },
  info: { backgroundColor: colors.infoLight },
  success: { backgroundColor: colors.successLight },
  warning: { backgroundColor: colors.warningLight },
  danger: { backgroundColor: colors.dangerLight },
  sectionTitle: { ...type.title, color: colors.text },
  strong: { ...type.label, color: colors.text },
  hint: { ...type.caption, color: colors.textFaint },
  warn: { ...type.caption, color: colors.warning },
  map: { height: 280, borderRadius: radius.md, overflow: "hidden", borderWidth: 1, borderColor: colors.border },
  dot: { width: 9, height: 9, borderRadius: 5 },
  tabs: { flexDirection: "row", borderBottomWidth: 1, borderBottomColor: colors.border },
  tab: { flex: 1, alignItems: "center", paddingVertical: spacing.sm },
  tabOn: { borderBottomWidth: 2, borderBottomColor: colors.tint },
  tabText: { ...type.label, color: colors.textMuted },
  tabTextOn: { color: colors.tint },
  results: { gap: spacing.xs },
  answer: {
    gap: 4, padding: spacing.sm, borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm,
    backgroundColor: colors.surface,
  },
  figure: { ...type.title, color: colors.text },
  row: {
    flexDirection: "row", alignItems: "center", gap: spacing.sm, padding: spacing.sm, borderWidth: 1,
    borderColor: colors.border, borderRadius: radius.sm, marginBottom: spacing.xs, backgroundColor: colors.surface,
  },
  rowOn: { borderColor: colors.tint, backgroundColor: colors.primaryLight },
  rowNearest: { borderColor: colors.success },
  actions: { gap: spacing.xs },
  name: { ...type.label, color: colors.text },
  meta: { ...type.caption, color: colors.textMuted },
  seq: {
    minWidth: 22, textAlign: "center", borderRadius: 11, overflow: "hidden", paddingHorizontal: 4,
    paddingVertical: 2, backgroundColor: "#2563eb", color: "#fff", fontSize: 11, fontWeight: "700",
  },
  empty: { ...type.caption, color: colors.textMuted, textAlign: "center", padding: spacing.md },
  bar: {
    flexDirection: "row", gap: spacing.sm, padding: spacing.sm, borderTopWidth: 1, borderTopColor: colors.border,
    backgroundColor: colors.surface,
  },
  input: {
    ...type.body, color: colors.text, borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm,
    paddingHorizontal: spacing.sm, paddingVertical: spacing.xs, backgroundColor: colors.surface,
  },
  short: { minWidth: 70 },
}));
