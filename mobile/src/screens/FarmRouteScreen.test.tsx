/**
 * My Route, when nothing is planned for today: the screen offers the round the server
 * suggests, says why each farm is in it, and saves it only when the supervisor says yes.
 */
jest.setTimeout(60_000);

const words = (n: any): string => (typeof n === "string" ? n : (n.children ?? []).map(words).join(""));

const SUGGESTION = {
  farms: [
    { farm_id: 11, name: "Alpha Farm", code: "A1", reason: "never visited", days_since_visit: null, sequence: 2, leg_distance_km: 12.5, leg_minutes: 20 },
    { farm_id: 12, name: "Bravo Farm", code: "B2", reason: "last visited 12 days ago, critical priority", days_since_visit: 12, sequence: 3, leg_distance_km: 8, leg_minutes: 15 },
  ],
  stops: [
    { sequence: 1, kind: "start", farm_id: null, label: "Lucknow", latitude: 26.84, longitude: 80.94, leg_distance_km: 0, cumulative_distance_km: 0 },
    { sequence: 2, kind: "farm", farm_id: 11, label: "Alpha Farm", latitude: 26.9, longitude: 81.1, leg_distance_km: 12.5, cumulative_distance_km: 12.5 },
    { sequence: 3, kind: "farm", farm_id: 12, label: "Bravo Farm", latitude: 26.7, longitude: 80.9, leg_distance_km: 8, cumulative_distance_km: 20.5 },
    { sequence: 4, kind: "end", farm_id: null, label: "Lucknow", latitude: 26.84, longitude: 80.94, leg_distance_km: 9, cumulative_distance_km: 29.5 },
  ],
  farm_count: 2, distance_km: 29.5, minutes: 55, duration_label: "55m", estimated: false,
  notes: [], left_out: 3, max_farms: 6, max_km: 200,
};

async function open(opts: { route?: object | null; suggestion?: object | null; message?: string; data?: object; location?: object }) {
  jest.resetModules();
  const mutate = jest.fn();
  const suggestionHook = jest.fn(() => ({
    data: opts.data ?? { suggestion: opts.suggestion ?? null, message: opts.message ?? "" },
    isLoading: false, isFetching: false, isRefetching: false, refetch: jest.fn(),
  }));
  jest.doMock("react-native-webview", () => ({ WebView: () => null }));
  jest.doMock("expo-location", () => opts.location ?? {});
  // The drop-down is the form's own; here it is a list of tappable options, which is
  // all these tests need to choose one.
  jest.doMock("@/components/form", () => {
    const R = require("react");
    return {
      FormControl: ({ field, onChange }: any) =>
        R.createElement("View", null,
          R.createElement("Text", null, field.label),
          ...field.options.map((o: any) =>
            R.createElement("Pressable", { key: o.value, onPress: () => onChange(o.value) },
              R.createElement("Text", null, o.label)))),
    };
  });
  jest.doMock("@/api/farmRoute", () => ({
    durationLabel: (m: number) => `${m}m`,
    useMyRoute: () => ({ data: { route: opts.route ?? null, message: "No round is planned for this day." },
      isLoading: false, refetch: jest.fn(), isRefetching: false }),
    useRouteActions: () => ({ startTrip: { isPending: false }, checkIn: {}, checkOut: {} }),
    useRoundSuggestion: suggestionHook,
    useAcceptSuggestion: () => ({ mutate, isPending: false, isError: false, error: null }),
  }));
  const React = require("react");
  const { act, create } = require("react-test-renderer");
  const { FarmRouteScreen } = require("./FarmRouteScreen");
  let tree: any;
  await act(async () => { tree = create(React.createElement(FarmRouteScreen)); });
  return {
    mutate, suggestionHook, act,
    text: () => tree.root.findAll((n: any) => n.type === "Text").map(words).join(" | "),
    press: async (label: string) => {
      const n = tree.root.findAll((x: any) => typeof x.props?.onPress === "function" && words(x).includes(label))[0];
      if (!n) throw new Error(`no control "${label}"`);
      await act(async () => { n.props.onPress(); });
    },
  };
}

describe("My Route with nothing planned", () => {
  it("offers the suggested round and says why each farm is in it", async () => {
    const h = await open({ suggestion: SUGGESTION });
    const text = h.text();
    expect(text).toContain("Suggested for today");
    expect(text).toContain("Alpha Farm");
    expect(text).toContain("never visited");
    expect(text).toContain("last visited 12 days ago, critical priority");
    expect(text).toContain("29.5 km");
  });

  it("says how many farms did not fit the day", async () => {
    const text = (await open({ suggestion: SUGGESTION })).text();
    expect(text).toContain("3 more farms did not fit in one day (up to 6 farms and 200 km)");
  });

  it("saves nothing until Use this round is pressed, then sends exactly those farms", async () => {
    const h = await open({ suggestion: SUGGESTION });
    expect(h.mutate).not.toHaveBeenCalled();
    await h.press("Use this round");
    expect(h.mutate).toHaveBeenCalledWith({ farmIds: [11, 12], start: null });
  });

  it("says where the round starts when the branch has no pin", async () => {
    const note = "This branch has no pinned location, so the round starts and ends at the middle of your farms.";
    const text = (await open({ suggestion: { ...SUGGESTION, start_derived: true, start_note: note } })).text();
    expect(text).toContain("middle of your farms");
  });

  it("says nothing about the start when the branch is pinned", async () => {
    const text = (await open({ suggestion: { ...SUGGESTION, start_derived: false, start_note: "" } })).text();
    expect(text).not.toContain("middle of your farms");
  });

  it("labels straight-line figures as estimates", async () => {
    const text = (await open({ suggestion: { ...SUGGESTION, estimated: true } })).text();
    expect(text).toContain("estimates, not road distances");
  });

  it("shows the server's reason when there is nothing to suggest", async () => {
    const text = (await open({ suggestion: null, message: "None of your farms has birds in it right now." })).text();
    expect(text).toContain("No round planned");
    expect(text).toContain("None of your farms has birds in it right now.");
    expect(text).not.toContain("Use this round");
  });
});

const OPTIONS = [
  { key: "branch", label: "Branch · Lucknow" },
  { key: "centre", label: "Middle of my farms" },
  { key: "here", label: "Where I am now" },
];
const GRANTED = {
  Accuracy: { Balanced: 3 },
  requestForegroundPermissionsAsync: async () => ({ status: "granted" }),
  getCurrentPositionAsync: async () => ({ coords: { latitude: 26.91234, longitude: 80.95678 } }),
};
const DENIED = { ...GRANTED, requestForegroundPermissionsAsync: async () => ({ status: "denied" }) };

describe("Choosing where the round starts", () => {
  const data = (extra: object = {}) => ({
    suggestion: { ...SUGGESTION, start_choice: "branch" }, start_options: OPTIONS, message: "", ...extra,
  });

  it("offers the starting points the server lists", async () => {
    const text = (await open({ data: data() })).text();
    expect(text).toContain("Start the round from");
    expect(text).toContain("Branch · Lucknow");
    expect(text).toContain("Middle of my farms");
    expect(text).toContain("Where I am now");
  });

  it("offers no choice when there is only one start", async () => {
    const text = (await open({ data: data({ start_options: [OPTIONS[1]] }) })).text();
    expect(text).not.toContain("Start the round from");
  });

  it("asks for the round again from the middle of the farms", async () => {
    const h = await open({ data: data() });
    await h.press("Middle of my farms");
    expect(h.suggestionHook).toHaveBeenLastCalledWith(true, null, { key: "centre" });
  });

  it("takes the phone's position for where I am now", async () => {
    const h = await open({ data: data(), location: GRANTED });
    await h.press("Where I am now");
    expect(h.suggestionHook).toHaveBeenLastCalledWith(true, null, {
      key: "here", latitude: 26.91234, longitude: 80.95678,
    });
  });

  it("says so and keeps the start when the phone gives no position", async () => {
    const h = await open({ data: data(), location: DENIED });
    // After open(): the screen reads the module registry that open() just reset.
    const { Alert } = require("react-native");
    const alert = jest.spyOn(Alert, "alert").mockImplementation(() => {});
    await h.press("Where I am now");
    expect(alert).toHaveBeenCalledWith("Location not available", expect.stringContaining("position"));
    expect(h.suggestionHook).toHaveBeenLastCalledWith(true, null, null);
    alert.mockRestore();
  });

  it("saves the round with the start that was chosen", async () => {
    const h = await open({ data: data(), location: GRANTED });
    await h.press("Middle of my farms");
    await h.press("Use this round");
    expect(h.mutate).toHaveBeenCalledWith({ farmIds: [11, 12], start: { key: "centre" } });
  });

  it("goes back to the default start when the office changes supervisor", async () => {
    const PEOPLE = [{ id: 5, name: "A. Verma", branch: "Lucknow" }, { id: 6, name: "B. Singh", branch: "Kanpur" }];
    const h = await open({ data: { ...data(), preview: true, supervisors: PEOPLE, supervisor: PEOPLE[0] } });
    await h.press("Middle of my farms");
    await h.press("B. Singh");
    expect(h.suggestionHook).toHaveBeenLastCalledWith(true, 6, null);
  });
});

describe("My Route with a round planned", () => {
  it("does not ask for a suggestion and shows the round", async () => {
    const route = {
      id: 1, route_no: "RT-1", date: "2026-12-27", status: "planned", supervisor: "A", branch: "B",
      start_label: "Lucknow", start_latitude: 1, start_longitude: 1, farm_count: 1, distance_km: 10,
      minutes: 20, duration_label: "20m", estimated: false, trip_id: null, trip_no: "",
      stops: [{ sequence: 1, kind: "farm", farm_id: 11, farm_code: "A1", label: "Alpha Farm", latitude: 1, longitude: 1,
        leg_distance_km: 10, leg_minutes: 20, cumulative_distance_km: 10, priority: "", visited_at: null, state: "pending" }],
    };
    const h = await open({ route, suggestion: SUGGESTION });
    expect(h.suggestionHook).toHaveBeenCalledWith(false, null, null);
    expect(h.text()).not.toContain("Suggested for today");
    expect(h.text()).toContain("Alpha Farm");
  });
});

describe("My Route for a login with no supervisor behind it (the office)", () => {
  const PEOPLE = [
    { id: 5, name: "A. Verma", branch: "Lucknow" },
    { id: 6, name: "B. Singh", branch: "Kanpur" },
  ];
  const preview = (extra: object = {}) => ({
    suggestion: null, preview: true, supervisors: PEOPLE,
    message: "Choose a supervisor to see the round the phone would suggest for them today.", ...extra,
  });

  it("lists the supervisors and asks the office to choose one", async () => {
    const text = (await open({ data: preview() })).text();
    expect(text).toContain("Suggested round, by supervisor");
    expect(text).toContain("A. Verma");
    expect(text).toContain("Kanpur");
    expect(text).toContain("Choose a supervisor");
    expect(text.split("Choose a supervisor").length - 1).toBe(1);
    expect(text).not.toContain("Use this round");
  });

  it("says so when there is no supervisor to choose", async () => {
    const text = (await open({ data: preview({ supervisors: [], message: "There is no supervisor in your branches to show a round for." }) })).text();
    expect(text).toContain("no supervisor in your branches");
  });

  it("looks up the supervisor that was tapped", async () => {
    const h = await open({ data: preview() });
    await h.press("B. Singh");
    expect(h.suggestionHook).toHaveBeenLastCalledWith(true, 6, null);
  });

  it("shows that supervisor's round as a look only, with no way to save it", async () => {
    const h = await open({ data: preview({ suggestion: SUGGESTION, supervisor: PEOPLE[0] }) });
    await h.press("A. Verma");
    const text = h.text();
    expect(text).toContain("A. Verma · Lucknow");
    expect(text).toContain("Alpha Farm");
    expect(text).toContain("never visited");
    expect(text).not.toContain("Use this round");
    expect(h.mutate).not.toHaveBeenCalled();
  });

  it("shows why there is no round, so the office can put it right", async () => {
    const h = await open({ data: preview({ supervisor: PEOPLE[0],
      message: "Your branch has no pinned location, so a round cannot be started from it." }) });
    await h.press("A. Verma");
    expect(h.text()).toContain("no pinned location");
  });
});
