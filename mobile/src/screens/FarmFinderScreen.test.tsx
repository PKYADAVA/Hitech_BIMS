/**
 * The Farm Distance Finder screen: what a person sees and what Clear, GPS, offline and late answers do.
 * The server is replaced by promises the test settles by hand, so "the answer arrives after Clear" is real.
 */
const FARMS = [
  { id: 1, code: "A1", name: "Alpha Farm", branch: "North", branch_id: 1, address: "Road 1", active: true, latitude: 20.1, longitude: 70.1 },
  { id: 2, code: "B2", name: "Bravo Farm", branch: "North", branch_id: 1, address: "", active: true, latitude: 20.2, longitude: 70.2 },
  { id: 3, code: "C3", name: "Charlie Farm", branch: "South", branch_id: 2, address: "", active: true, latitude: 20.3, longitude: 70.3 },
];
const row = (f: (typeof FARMS)[number], km: number | null, snap = "ok", note = "") => ({
  ...f, distance_km: km, straight_km: km, minutes: km === null ? null : km * 2, snap_m: 0, snap_status: snap,
  snap_note: note, needs_correction: snap !== "ok",
});
const answer = (rows: object[], basis = "road") => ({
  rows, summary: { count: rows.length, nearest: 3, farthest: 9, average_km: 6, average_minutes: 12 },
  basis, provider: "osrm", calculated_at: "2026-12-24T10:00:00Z", estimate_reason: basis === "road" ? "" : "The routing service was not reached.",
  pickup_snap: null, needs_correction: 0,
});

type Settle<T> = { promise: Promise<T>; resolve: (v: T) => void; reject: (e: unknown) => void };
const later = <T,>(): Settle<T> => {
  let resolve!: (v: T) => void, reject!: (e: unknown) => void;
  const promise = new Promise<T>((a, b) => { resolve = a; reject = b; });
  return { promise, resolve, reject };
};

interface Harness {
  alerts: { title: string }[]; explain: { answer: "Continue" | "Not now" };
  openLocationSettings: jest.Mock; openSettings: jest.SpyInstance;
  tree: { root: any; toJSON: () => unknown; unmount: () => void };
  text: () => string;
  press: (label: string) => Promise<void>;
  type: (label: string, value: string) => Promise<void>;
  api: any; Location: any; online: { value: boolean }; mapProps: { current: any }; act: (w: () => unknown) => Promise<void>;
}

let h: Harness;
jest.setTimeout(60_000);
const words = (n: any): string => (typeof n === "string" ? n : (n.children ?? []).map(words).join(""));

async function open(online = true): Promise<Harness> {
  jest.resetModules();
  const state = { value: online };
  const mapProps = { current: null as any };
  const openLocationSettings = jest.fn(async () => undefined);
  jest.doMock("@/capture", () => ({ openLocationSettings }));
  jest.doMock("@/attendance/useAttendance", () => ({ useOnline: () => state.value }));
  jest.doMock("@/components/planner/PlannerMap", () => ({ PlannerMap: (p: unknown) => { mapProps.current = p; return null; } }));
  jest.doMock("@/api/farmFinder", () => ({
    useFinderOptions: () => ({ isLoading: false, data: { offices: [{ id: 9, name: "North Office", latitude: 20, longitude: 70 }],
      tiles: { url: "t", attribution: "", max_zoom: 18 }, coverage: [8, 68, 37, 97], can: { planner: true } }, refetch: jest.fn() }),
    useFinderFarms: () => ({ isLoading: false, data: { farms: FARMS, gps_missing: [], coverage: [8, 68, 37, 97] }, refetch: jest.fn() }),
    useFinderPoints: () => ({ data: { points: [] } }),
    calculateDistance: jest.fn(), compareFarms: jest.fn(), searchAddress: jest.fn(), reverseAddress: jest.fn(async () => ({ address: "" })),
  }));
  jest.doMock("expo-location", () => ({
    Accuracy: { High: 4 },
    getForegroundPermissionsAsync: jest.fn(async () => ({ status: "granted", canAskAgain: true })),
    requestForegroundPermissionsAsync: jest.fn(async () => ({ status: "granted", canAskAgain: true })),
    hasServicesEnabledAsync: jest.fn(async () => true),
    getCurrentPositionAsync: jest.fn(async () => ({ coords: { latitude: 20.0, longitude: 70.0, accuracy: 8 }, timestamp: Date.now() })),
  }));
  const React = require("react");
  const { act, create } = require("react-test-renderer");
  const { FarmFinderScreen } = require("./FarmFinderScreen");
  const api = require("@/api/farmFinder");
  const Location = require("expo-location");
  // The location explanation answers itself the way a test says; the Clear question is always "Clear".
  const RN = require("react-native");
  const alerts: { title: string }[] = [];
  const explain = { answer: "Continue" as "Continue" | "Not now" };
  jest.spyOn(RN.Alert, "alert").mockImplementation(((title: string, _m: string, buttons: any[]) => {
    alerts.push({ title });
    const want = title === "Use your location?" ? explain.answer : "Clear";
    buttons?.find((b) => b.text === want)?.onPress?.();
  }) as any);
  const openSettings = jest.spyOn(RN.Linking, "openSettings").mockImplementation(async () => undefined);

  let tree: any;
  await act(async () => { tree = create(React.createElement(FarmFinderScreen)); });
  const find = (label: string, prop: string) => tree.root.findAll(
    (n: any) => n.props?.accessibilityLabel === label && typeof n.props[prop] === "function");
  return {
    tree, api, Location, online: state, mapProps, act, alerts, explain, openLocationSettings, openSettings,
    text: () => tree.root.findAll((n: any) => n.type === "Text").map(words).join(" | "),
    press: async (label) => { const n = find(label, "onPress")[0]; if (!n) throw new Error(`no control "${label}"`); await act(async () => { n.props.onPress(); }); },
    type: async (label, value) => { const n = find(label, "onChangeText")[0]; if (!n) throw new Error(`no box "${label}"`); await act(async () => { n.props.onChangeText(value); }); },
  };
}

/** Buttons made by the shared Button have only a title; find one by it. */
const pressTitle = async (title: string) => {
  const node = h.tree.root.findAll((n: any) => n.props?.title === title && typeof n.props.onPress === "function")[0];
  if (!node) throw new Error(`no button "${title}"`);
  await h.act(async () => { node.props.onPress(); });
};
const tick = (id: number) => h.tree.root.findAll((n: any) => n.props?.accessibilityRole === "checkbox"
  && String(n.props.accessibilityLabel).startsWith(FARMS[id - 1].name))[0];
const toggleFarm = async (id: number) => { await h.act(async () => { tick(id).props.onPress(); }); };
const clearDisabled = () => h.tree.root.findAll((n: any) => n.props?.accessibilityLabel === "Clear" && "disabled" in n.props)[0].props.disabled;

afterEach(async () => { if (h) await h.act(async () => h.tree.unmount()); });

describe("pickup by hand", () => {
  it("typed coordinates become the pickup; nonsense is refused with a reason", async () => {
    h = await open();
    await h.press("Coordinates");
    await h.type("Coordinates", "0, 0");
    await pressTitle("Use");
    expect(h.text()).toContain("not a usable position");
    await h.type("Coordinates", "20.5, 70.5");
    await pressTitle("Use");
    expect(h.text()).toContain("Typed position");
    expect(h.text()).toContain("20.50000, 70.50000");
  });
  it("works with no signal: typing and ticking still do, measuring is switched off and says why", async () => {
    h = await open(false);
    expect(h.text()).toContain("You are offline");
    expect(h.text()).toContain("nothing is calculated or queued");
    await h.press("Coordinates");
    await h.type("Coordinates", "20.5, 70.5");
    await pressTitle("Use");
    await toggleFarm(1);
    expect(h.text()).toContain("1 selected");
    const compare = h.tree.root.findAll((n: any) => n.props?.title === "Compare (1)")[0];
    expect(compare.props.disabled).toBe(true);
    await pressTitle("Compare (1)");   // pressing a disabled control does nothing
    expect(h.api.compareFarms).not.toHaveBeenCalled();
  });
});

describe("My Location", () => {
  it("denied: no pickup is invented, and the reason is shown", async () => {
    h = await open();
    h.Location.getForegroundPermissionsAsync.mockResolvedValue({ status: "denied", canAskAgain: true });
    h.Location.requestForegroundPermissionsAsync.mockResolvedValue({ status: "denied", canAskAgain: true });
    await h.press("My Location");
    expect(h.text()).toContain("Location permission was not given");
    expect(h.text()).not.toContain("Settings");
    expect(h.text()).toContain("Not set");
    expect(h.Location.getCurrentPositionAsync).not.toHaveBeenCalled();
  });
  it("blocked for good: offers Settings and does not ask again", async () => {
    h = await open();
    h.Location.getForegroundPermissionsAsync.mockResolvedValue({ status: "denied", canAskAgain: false });
    await h.press("My Location");
    expect(h.text()).toContain("Open App Settings");
    expect(h.Location.requestForegroundPermissionsAsync).not.toHaveBeenCalled();
    expect(h.alerts).toEqual([]);   // nothing to explain: the phone will not ask
    await pressTitle("Open App Settings");
    expect(h.openSettings).toHaveBeenCalledTimes(1);
    expect(h.openLocationSettings).not.toHaveBeenCalled();
  });
  it("Location switched off: opens the phone's Location settings, not the app's", async () => {
    h = await open();
    h.Location.hasServicesEnabledAsync.mockResolvedValue(false);
    await h.press("My Location");
    expect(h.text()).toContain("switched off on this phone");
    expect(h.text()).toContain("Open Location Settings");
    await pressTitle("Open Location Settings");
    expect(h.openLocationSettings).toHaveBeenCalledTimes(1);
    expect(h.openSettings).not.toHaveBeenCalled();
  });
  it("explains first when the phone is about to ask, and Not now asks nothing and reads nothing", async () => {
    h = await open();
    h.Location.getForegroundPermissionsAsync.mockResolvedValue({ status: "undetermined", canAskAgain: true });
    h.explain.answer = "Not now";
    await h.press("My Location");
    expect(h.alerts.map((a) => a.title)).toEqual(["Use your location?"]);
    expect(h.Location.requestForegroundPermissionsAsync).not.toHaveBeenCalled();
    expect(h.Location.getCurrentPositionAsync).not.toHaveBeenCalled();
    expect(h.text()).toContain("Not set");
    expect(h.text()).not.toContain("permission was not given");   // the person chose; nothing to report
    h.explain.answer = "Continue";
    await h.press("My Location");
    expect(h.Location.requestForegroundPermissionsAsync).toHaveBeenCalledTimes(1);
    expect(h.Location.getCurrentPositionAsync).toHaveBeenCalledTimes(1);
  });
  it("no question at all when location is already allowed", async () => {
    h = await open();
    await h.press("My Location");
    expect(h.alerts).toEqual([]);
    expect(h.Location.requestForegroundPermissionsAsync).not.toHaveBeenCalled();
  });
  it("opening the screen asks for nothing and reads nothing", async () => {
    h = await open();
    expect(h.Location.requestForegroundPermissionsAsync).not.toHaveBeenCalled();
    expect(h.Location.getCurrentPositionAsync).not.toHaveBeenCalled();
    expect(h.alerts).toEqual([]);
  });
  it("a good fix shows its accuracy", async () => {
    h = await open();
    await h.press("My Location");
    expect(h.text()).toContain("accuracy about 8 m");
    expect(h.text()).toContain("My Location");
  });
  it("a fix that lands after Clear is dropped", async () => {
    h = await open();
    const fix = later<any>();
    h.Location.getCurrentPositionAsync.mockReturnValue(fix.promise);
    await h.press("My Location");
    await h.press("Clear");           // still waiting for the phone: Clear is how to stop waiting
    await h.act(async () => { fix.resolve({ coords: { latitude: 20, longitude: 70, accuracy: 5 }, timestamp: Date.now() }); });
    expect(h.text()).toContain("Not set");
  });
});

describe("Route", () => {
  it("shows the map again when it was hidden, so the line can be seen", async () => {
    h = await open();
    await h.press("Coordinates");
    await h.type("Coordinates", "20.5, 70.5");
    await pressTitle("Use");
    await toggleFarm(1); await toggleFarm(2);
    h.api.compareFarms.mockResolvedValue(answer([row(FARMS[0], 3), row(FARMS[1], 5)]));
    await pressTitle("Compare (2)");
    await h.press("Hide map");
    h.mapProps.current = null;
    h.api.calculateDistance.mockResolvedValue({
      distance_km: 3, straight_km: 2.5, minutes: 6, geometry: { type: "LineString", coordinates: [[70.5, 20.5], [70.1, 20.1]] },
      summary: "", provider: "osrm", basis: "road", calculated_at: "2026-12-24T10:00:00Z", estimate_reason: "",
      snap: null, farm: FARMS[0],
    });
    await h.press("Route");
    expect(h.api.calculateDistance).toHaveBeenCalledTimes(1);
    expect(h.text()).toContain("Hide map");       // the chip reads Hide again: the map is back
    expect(h.mapProps.current).not.toBeNull();
  });
});

describe("compare", () => {
  const setup = async () => {
    h = await open();
    await h.press("Coordinates");
    await h.type("Coordinates", "20.5, 70.5");
    await pressTitle("Use");
    await toggleFarm(1); await toggleFarm(2); await toggleFarm(3);
  };

  it("sends the pickup and the ticked farm ids, and shows the nearest verified farm", async () => {
    await setup();
    h.api.compareFarms.mockResolvedValue(answer([row(FARMS[2], 3), row(FARMS[0], 5), row(FARMS[1], 9)]));
    await pressTitle("Compare (3)");
    expect(h.api.compareFarms).toHaveBeenCalledWith(
      { latitude: 20.5, longitude: 70.5, label: "Typed position" }, [1, 2, 3]);
    const out = h.text();
    expect(out).toContain("Results (3)");
    expect(out).toContain("Nearest");
    expect(out).toContain("3.0 km");
    expect(out).toContain("Road distance (osrm)");
  });

  it("a closer farm whose position needs checking is flagged, not crowned", async () => {
    await setup();
    h.api.compareFarms.mockResolvedValue(answer([
      row(FARMS[0], 2, "review", "The farm pin is 640 m from the nearest road."), row(FARMS[1], 5), row(FARMS[2], 9)]));
    await pressTitle("Compare (3)");
    const out = h.text();
    expect(out).toContain("Position needs checking");
    expect(out).toContain("The farm pin is 640 m from the nearest road.");
    expect(out).toContain("A closer farm has a position that needs checking: Alpha Farm");
  });

  it("when the road service is down the figures are labelled estimates", async () => {
    await setup();
    h.api.compareFarms.mockResolvedValue(answer([row(FARMS[0], 4), row(FARMS[1], 6), row(FARMS[2], 8)], "straight"));
    await pressTitle("Compare (3)");
    expect(h.text()).toContain("Straight-line estimate, not a road distance");
    expect(h.text()).toContain("(estimate)");
  });

  it("the server's refusal and its limit are shown in words, with a way to try again", async () => {
    await setup();
    h.api.compareFarms.mockRejectedValueOnce({ status: 429, code: "throttled", message: "x" });
    await pressTitle("Compare (3)");
    expect(h.text()).toContain("Too many distance requests just now");
    h.api.compareFarms.mockResolvedValue(answer([row(FARMS[0], 4)]));
    await pressTitle("Try again");
    expect(h.api.compareFarms).toHaveBeenCalledTimes(2);
    expect(h.text()).toContain("Results (1)");
  });

  it("no network in the middle of a call: says nothing was saved or queued", async () => {
    await setup();
    h.api.compareFarms.mockRejectedValueOnce({ code: "network_error", message: "Network error" });
    await pressTitle("Compare (3)");
    expect(h.text()).toContain("nothing was saved or queued");
  });

  it("an answer that arrives after Clear never appears", async () => {
    await setup();
    const slow = later<any>();
    h.api.compareFarms.mockReturnValue(slow.promise);
    await pressTitle("Compare (3)");
    await h.press("Clear");
    await h.act(async () => { slow.resolve(answer([row(FARMS[0], 4)])); });
    const out = h.text();
    expect(out).not.toContain("Results (");
    expect(out).toContain("Not set");
    expect(out).toContain("0 selected");
    expect(out).toContain("Cleared. Saved farms, pickup points and routes are untouched.");
  });

  it("an old answer cannot replace the one for a newer pickup", async () => {
    await setup();
    const slow = later<any>();
    h.api.compareFarms.mockReturnValue(slow.promise);
    await pressTitle("Compare (3)");
    await h.press("Coordinates");
    await h.type("Coordinates", "21.0, 71.0");
    await pressTitle("Use");           // a new pickup point: the first measurement is for a place no longer chosen
    await h.act(async () => { slow.resolve(answer([row(FARMS[0], 4)])); });
    expect(h.text()).not.toContain("Results (");
    expect(h.text()).toContain("21.00000, 71.00000");
  });

  it("Clear empties everything typed and measured but leaves the map's display choices", async () => {
    await setup();
    h.api.compareFarms.mockResolvedValue(answer([row(FARMS[0], 4)]));
    await pressTitle("Compare (3)");
    await h.press("Satellite");
    expect(h.mapProps.current.state.satellite).toBe(true);
    await h.press("Labels");
    expect(h.mapProps.current.state.labels).toBe(false);
    await h.press("Clear");
    const out = h.text();
    expect(out).not.toContain("Results (");
    expect(out).toContain("0 selected");
    expect(out).toContain("Not set");
    expect(h.mapProps.current.state.start).toBeNull();
    expect(h.mapProps.current.state.satellite).toBe(true);
    expect(h.mapProps.current.state.labels).toBe(false);
    expect(clearDisabled()).toBe(true);    // nothing left to clear; its own note does not count
  });

  it("Clear writes nothing: only the read-only measuring calls exist on the phone", () => {
    const api = jest.requireActual("@/api/farmFinder");
    expect(Object.keys(api).filter((k) => /^(save|delete|update|rename|create)/i.test(k))).toEqual([]);
  });
});
