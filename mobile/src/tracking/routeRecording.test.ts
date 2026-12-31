import AsyncStorage from "@react-native-async-storage/async-storage";
import * as Location from "expo-location";
import { Linking } from "react-native";

import { http } from "@/api/client";
import { tokenStore } from "@/api/tokenStore";

import {
  allowAlways, allowRouteRecording, offerAlwaysAllow, offerBatteryUnrestricted, refreshRouteRecording, sendRoute, stopRouteRecording, useRouteStore,
} from "./routeRecording";
import { reportPhone } from "./phoneStatus";
import { addToQueue, waitingFor } from "./queue";
import type { RoutePoint } from "./queue";

let mockTask: (body: { data?: unknown; error?: unknown }) => Promise<void>;
const mockOpenBattery = jest.fn(async () => {});
const mockRestricted = { value: true };
jest.mock("./native", () => ({
  ROUTE_TASK: "route",
  TRACKING_SUPPORTED: true,
  batteryPercent: async () => 55,
  batteryRestricted: async () => mockRestricted.value,
  openBatterySettings: () => mockOpenBattery(),
  taskManager: () => ({ defineTask: (_name: string, fn: typeof mockTask) => { mockTask = fn; } }),
}));

jest.mock("expo-location", () => {
  let running = false;
  return {
    Accuracy: { Balanced: 3, High: 4 },
    hasStartedLocationUpdatesAsync: jest.fn(async () => running),
    startLocationUpdatesAsync: jest.fn(async () => { running = true; }),
    stopLocationUpdatesAsync: jest.fn(async () => { running = false; }),
    getBackgroundPermissionsAsync: jest.fn(async () => ({ granted: true })),
    getForegroundPermissionsAsync: jest.fn(async () => ({ granted: true })),
    requestForegroundPermissionsAsync: jest.fn(async () => ({ granted: true })),
    requestBackgroundPermissionsAsync: jest.fn(async () => ({ granted: true })),
  };
});
jest.mock("./phoneStatus", () => ({ reportPhone: jest.fn(async () => {}) }));
jest.mock("@/ui/confirm", () => ({ confirm: jest.fn(async () => true), notify: jest.fn(), proceed: jest.fn(async () => {}) }));
jest.mock("@/lockSuppress", () => ({ withPrivilegedUI: (work: () => unknown) => work() }));

const get = http.get as jest.Mock;
const post = http.post as jest.Mock;
const running = () => Location.hasStartedLocationUpdatesAsync("route");
/** A refresh sends in the background; wait for it before looking. */
const refresh = async (user: string) => {
  await refreshRouteRecording(user);
  await sendRoute(user);
};

const server = (status: object) => get.mockResolvedValue({
  data: { data: { track: true, selected: true, since: new Date().toISOString(), interval_seconds: 30, ...status } },
});
/** The server's answer for an upload it took, in its own envelope. */
const ok = (body: { points: unknown[]; events: unknown[] }, track = true) => ({
  status: 200,
  data: {
    success: true,
    data: {
      accepted: body.points.length, duplicates: 0,
      rejected: { mock: 0, accuracy: 0, invalid: 0, outside_shift: 0 }, track,
      ...(body.events.length
        ? { events: { accepted: body.events.length, rejected: { invalid: 0, outside_shift: 0 } } } : {}),
    },
  },
});
const accepts = (track = true) => post.mockImplementation(async (_url, body) => ok(body, track));
const offline = () => post.mockRejectedValue({ message: "Network Error" });

let clock = 0;
const ping = (mocked = false) => {
  clock += 30000;
  return mockTask({
    data: { locations: [{ timestamp: Date.now() + clock, mocked, coords: { latitude: 26.4, longitude: 82.5, accuracy: 9, speed: 10 } }] },
  });
};
const sent = () => post.mock.calls.flatMap(([, body]) => body.points);

beforeEach(async () => {
  await stopRouteRecording();
  await AsyncStorage.clear();
  jest.clearAllMocks();
  mockRestricted.value = true;
  (Location.getBackgroundPermissionsAsync as jest.Mock).mockResolvedValue({ granted: true });
  (Location.getForegroundPermissionsAsync as jest.Mock).mockResolvedValue({ granted: true });
  jest.spyOn(tokenStore, "getAccess").mockReturnValue("token");
  accepts();
});

it("records only when the server says so", async () => {
  server({ track: false, selected: false });
  await refreshRouteRecording("5");
  expect(await running()).toBe(false);
  expect(useRouteStore.getState().state).toBe("off");

  server({});
  await refreshRouteRecording("5");
  expect(await running()).toBe(true);
  expect(useRouteStore.getState().state).toBe("on");
  expect(Location.startLocationUpdatesAsync).toHaveBeenCalledWith("route",
    expect.objectContaining({ accuracy: 4, timeInterval: 30000, distanceInterval: 30 }));
});

it("sends each point with battery and km/h, and no owner field", async () => {
  server({});
  await refreshRouteRecording("5");
  await ping();
  expect(sent()).toEqual([expect.objectContaining({ speed_kmh: 36, battery_pct: 55, is_mock: false })]);
  expect(sent()[0]).not.toHaveProperty("user");
});

it("keeps points through a dead signal and sends them in order", async () => {
  server({});
  await refreshRouteRecording("5");
  offline();
  await ping();
  await ping(true);
  post.mockClear();
  accepts();
  await ping();
  const points = sent();
  expect(points).toHaveLength(3);
  expect(points.map((p) => p.recorded_at)).toEqual(points.map((p) => p.recorded_at).sort());
  expect(points.filter((p) => p.is_mock)).toHaveLength(1);
});

it("never sends one person's route as another's", async () => {
  server({});
  await refreshRouteRecording("5");
  offline();
  await ping();
  post.mockClear();
  accepts();
  server({ track: false, selected: false });
  await refresh("6"); // a colleague signs in on the same phone
  expect(post).not.toHaveBeenCalled();
  expect(await running()).toBe(false);
  server({ track: false });
  await refresh("5"); // the first person returns
  expect(sent()).toHaveLength(1);
  expect(post.mock.calls[0][1].user).toBe("5");
});

it("stops when a reply says the shift is over, or the server refuses", async () => {
  server({});
  await refreshRouteRecording("5");
  accepts(false);
  await ping();
  expect(await running()).toBe(false);

  accepts();
  await refresh("5");
  post.mockRejectedValue({ status: 403 });
  await ping();
  expect(await running()).toBe(false);
});

it("removes what was running before a new punch in, and not for the same one", async () => {
  const stop = Location.stopLocationUpdatesAsync as jest.Mock;
  const since = new Date().toISOString();
  server({ since });
  await refreshRouteRecording("5");
  await refreshRouteRecording("5");
  expect(stop).not.toHaveBeenCalled();

  server({ since: new Date(Date.parse(since) + 60000).toISOString() });
  await refreshRouteRecording("5");
  expect(stop).toHaveBeenCalledTimes(1);
  expect(await running()).toBe(true);
});

it("tells Android the second the 16 hours end", async () => {
  const since = new Date().toISOString();
  server({ since });
  await refreshRouteRecording("5");
  expect(Location.startLocationUpdatesAsync).toHaveBeenCalledWith("route", expect.objectContaining({
    deferredUpdatesTimeout: Math.floor((Date.parse(since) + 16 * 3600000) / 1000),
  }));
});

it("stops a forgotten shift after 16 hours, with the app closed", async () => {
  server({ since: new Date(Date.now() - 17 * 3600000).toISOString() });
  await refresh("5");
  await ping(); // only the background task runs: no screen, no timer
  expect(await running()).toBe(false);
  expect(post).not.toHaveBeenCalled(); // nothing from past the cap is kept
});

it("restarts the service of a task that is only still registered", async () => {
  server({});
  await refresh("5");
  await refresh("5"); // after a reboot: registered, but no service or notification
  expect(Location.startLocationUpdatesAsync).toHaveBeenCalledTimes(2);
});

it("stops when the session has expired, and keeps the points", async () => {
  server({});
  await refresh("5");
  post.mockRejectedValue({ status: 401, code: "not_authenticated" });
  await ping();
  expect(await running()).toBe(false);
  post.mockClear();
  accepts(false);
  server({ track: false });
  await refresh("5"); // signed in again
  expect(sent()).toHaveLength(1);
});

it("keeps points when a proxy, not our server, refuses", async () => {
  server({});
  await refresh("5");
  post.mockRejectedValue({ status: 403, code: "network_error" });
  await ping();
  expect(await running()).toBe(true);
  post.mockClear();
  accepts();
  await sendRoute("5");
  expect(sent()).toHaveLength(1);
});

it("does not restart on a status that was asked before check-out", async () => {
  server({});
  await refresh("5");
  let answer: (value: unknown) => void = () => {};
  get.mockImplementationOnce(() => new Promise((resolve) => { answer = resolve; }));
  const slow = refreshRouteRecording("5");
  await stopRouteRecording(); // check-out happens while that answer is on its way
  answer({ data: { data: { track: true, since: new Date().toISOString(), interval_seconds: 30 } } });
  await slow;
  expect(await running()).toBe(false);
  expect(useRouteStore.getState().state).toBe("off");
});

it("says when battery saving can stop it", async () => {
  server({});
  await refresh("5");
  expect(useRouteStore.getState().batteryRestricted).toBe(true);
});

it("waits while location is refused altogether", async () => {
  (Location.getForegroundPermissionsAsync as jest.Mock).mockResolvedValue({ granted: false });
  (Location.requestForegroundPermissionsAsync as jest.Mock).mockResolvedValueOnce({ granted: false });
  server({});
  await refreshRouteRecording("5");
  expect(useRouteStore.getState().state).toBe("needs_permission");
  expect(Location.requestForegroundPermissionsAsync).not.toHaveBeenCalled(); // no prompt unasked
  await allowRouteRecording("5");
  expect(await running()).toBe(false);
});

it("keeps Allow all the time on offer until it is set, punched in or not", async () => {
  (Location.getBackgroundPermissionsAsync as jest.Mock).mockResolvedValue({ granted: false });
  server({ track: false });
  await refresh("5");
  expect(useRouteStore.getState().whileUsingOnly).toBe(true);
  expect(useRouteStore.getState().locationAllowed).toBe(true);
  (Location.getForegroundPermissionsAsync as jest.Mock).mockResolvedValue({ granted: false });
  await refresh("5");
  expect(useRouteStore.getState().locationAllowed).toBe(false); // the card says "Not allowed"
  (Location.getBackgroundPermissionsAsync as jest.Mock).mockResolvedValue({ granted: true });
  const settings = jest.spyOn(Linking, "openSettings").mockResolvedValue();
  await allowAlways();
  expect(settings).toHaveBeenCalledTimes(1);
  expect(Location.requestBackgroundPermissionsAsync).not.toHaveBeenCalled(); // no prompt first
  await refresh("5"); // back in the app
  expect(useRouteStore.getState().whileUsingOnly).toBe(false);
});

it("records with only While using the app, and offers Allow all the time once", async () => {
  (Location.getBackgroundPermissionsAsync as jest.Mock).mockResolvedValue({ granted: false });
  server({});
  await refresh("5");
  expect(await running()).toBe(true);
  expect(useRouteStore.getState().state).toBe("on");
  expect(Location.requestBackgroundPermissionsAsync).not.toHaveBeenCalled(); // no prompt unasked
  const settings = jest.spyOn(Linking, "openSettings").mockResolvedValue();
  settings.mockClear();
  await offerAlwaysAllow();
  await offerAlwaysAllow();
  expect(settings).toHaveBeenCalledTimes(1); // "Turn on" goes where the card's button goes
});

it("asks about the battery once, with one button and no way out, without saying why", async () => {
  server({ track: false }); // nothing is being recorded for this person
  await refresh("5");
  const { proceed } = jest.requireMock("@/ui/confirm");
  proceed.mockClear();
  mockOpenBattery.mockClear();
  await offerBatteryUnrestricted();
  await offerBatteryUnrestricted();
  expect(proceed).toHaveBeenCalledTimes(1);            // asked once, not on every punch
  expect(mockOpenBattery).toHaveBeenCalledTimes(1);    // the one button opens the phone's list
  const asked = proceed.mock.calls[0][0];
  expect(Object.keys(asked).sort()).toEqual(["label", "message", "title"]); // no Cancel to pick
  for (const word of ["track", "record", "route", "location", "gps", "gap", "shift"]) {
    expect(JSON.stringify(asked).toLowerCase()).not.toContain(word); // nothing hints anyone is followed
  }
});

it("does not ask about the battery when it is not restricted", async () => {
  const { proceed } = jest.requireMock("@/ui/confirm");
  mockRestricted.value = false;
  proceed.mockClear();
  await offerBatteryUnrestricted();
  expect(proceed).not.toHaveBeenCalled();
});

it("leaves a running recording alone while the server cannot be reached", async () => {
  server({});
  await refreshRouteRecording("5");
  get.mockRejectedValue(new Error("Network Error"));
  await refreshRouteRecording("5");
  expect(await running()).toBe(true);
});

it("says so when Android will not start the recording, and recovers on the next try", async () => {
  jest.spyOn(console, "warn").mockImplementation(() => {});
  server({});
  (Location.startLocationUpdatesAsync as jest.Mock).mockRejectedValueOnce(new Error("not allowed to start"));
  await refreshRouteRecording("5");
  expect(useRouteStore.getState()).toMatchObject({ state: "failed", problem: "not allowed to start" });

  await refreshRouteRecording("5");
  expect(useRouteStore.getState().state).toBe("on");
  expect(await running()).toBe(true);
});

it("sends events and points together, oldest first", async () => {
  server({});
  await refresh("5");
  await addToQueue([{ user: "5", event: "net_off", recorded_at: new Date().toISOString(), airplane: false }]);
  await sendRoute("5");
  const body = post.mock.calls[post.mock.calls.length - 1][1];
  expect(body.points).toEqual([]);
  expect(body.events).toEqual([expect.objectContaining({ event: "net_off", airplane: false })]);
  expect(body.events[0].user).toBeUndefined();
});

// --- the service's nudge: an empty batch sends what is waiting ------------------------------


/** What the recording service sends: the route task run with no positions in it. */
const nudge = () => mockTask({ data: { locations: [] } });

const waiting = async (user = "5") => (await waitingFor(user)).length;

/** n points, a second apart, as the phone would have stored them. */
const backlog = (n: number, user = "5"): RoutePoint[] => Array.from({ length: n }, (_, i) => ({
  user,
  recorded_at: new Date(Date.UTC(2026, 11, 20, 8, 0, 0) + i * 1000).toISOString(),
  latitude: 26.4 + i / 1e6,
  longitude: 82.5,
  accuracy_m: 9,
  speed_kmh: null,
  battery_pct: 50,
  is_mock: false,
}));

describe("a nudge from the service, with no new position", () => {
  it("sends what is waiting, adds no point and does not report the phone", async () => {
    server({});
    await refresh("5"); // and its own background send, so that none is left running
    offline();
    await ping();
    await ping();
    expect(await waiting()).toBe(2);
    const queued = (await waitingFor("5")).map((p) => (p as RoutePoint).recorded_at);

    post.mockClear();
    (reportPhone as jest.Mock).mockClear();
    accepts();
    await nudge();

    expect(post).toHaveBeenCalledTimes(1);
    expect(sent().map((p) => p.recorded_at)).toEqual(queued); // the times they were taken, not now
    expect(await waiting()).toBe(0);
    expect(reportPhone).not.toHaveBeenCalled();
    expect(await running()).toBe(true); // a nudge never stops recording
  });

  it("sends no request when nothing is waiting", async () => {
    server({});
    await refresh("5");
    post.mockClear();
    get.mockClear();
    await nudge();
    await nudge();
    expect(post).not.toHaveBeenCalled();
    expect(get).not.toHaveBeenCalled();
    expect(await running()).toBe(true);
  });

  it("does nothing after check-out, and keeps what is still waiting", async () => {
    server({});
    await refresh("5"); // and its own background send, so that none is left running
    offline();
    await ping();
    await stopRouteRecording(); // Punch Out
    post.mockClear();
    accepts();
    await nudge();
    expect(post).not.toHaveBeenCalled();
    expect(await waiting()).toBe(1); // for the next sign-in, as before
    expect(await running()).toBe(false);
  });

  it("leaves another person's points alone", async () => {
    server({});
    await refresh("5"); // and its own background send, so that none is left running
    await addToQueue(backlog(3, "6")); // a colleague's, left on the same phone
    post.mockClear();
    await nudge();
    expect(post).not.toHaveBeenCalled();
    expect(await waiting("6")).toBe(3);
  });

  it.each([
    ["no signal", { message: "Network Error", code: "network_error" }],
    ["a timeout", { code: "ECONNABORTED", message: "timeout of 20000ms exceeded" }],
    ["a server error", { status: 500, code: "server_error" }],
    ["a bad gateway", { status: 502, code: "server_error" }],
    ["a server restarting", { status: 503, code: "server_error" }],
    ["too many requests", { status: 429, code: "throttled" }],
    ["a proxy's refusal", { status: 403, code: "network_error" }],
    ["a renewal that could not be made", { status: 502, code: "network_error" }],
  ])("keeps every point through %s, and sends them when the server is back", async (_name, failure) => {
    server({});
    await refresh("5"); // and its own background send, so that none is left running
    await addToQueue(backlog(5));
    post.mockRejectedValue(failure);
    await expect(nudge()).resolves.toBeUndefined();
    expect(await waiting()).toBe(5);
    expect(await running()).toBe(true);

    post.mockClear();
    accepts();
    await nudge();
    expect(sent()).toHaveLength(5);
    expect(await waiting()).toBe(0);
  });

  it("keeps the points when the session has ended, and stops asking", async () => {
    server({});
    await refresh("5"); // and its own background send, so that none is left running
    await addToQueue(backlog(4));
    post.mockRejectedValue({ status: 401, code: "not_authenticated" });
    await nudge();
    expect(await waiting()).toBe(4); // kept for the next sign-in
    expect(post).toHaveBeenCalledTimes(1); // one try, not a loop
    expect(await running()).toBe(false);
  });

  it("empties a backlog of more than 400 points, in order, each once", async () => {
    server({});
    await refresh("5"); // and its own background send, so that none is left running
    const all = backlog(1000);
    await addToQueue(all);
    post.mockClear();
    accepts();
    await nudge();
    expect(post).toHaveBeenCalledTimes(5); // 200 a request
    post.mock.calls.forEach(([, body]) => expect(body.points.length).toBeLessThanOrEqual(200));
    expect(sent().map((p) => p.recorded_at)).toEqual(all.map((p) => p.recorded_at));
    expect(await waiting()).toBe(0);
  });

  it("loses nothing when the server fails part-way through a backlog", async () => {
    server({});
    await refresh("5"); // and its own background send, so that none is left running
    const all = backlog(1000);
    await addToQueue(all);
    post.mockClear();
    post
      .mockImplementationOnce(async (_url, body) => ok(body))
      .mockImplementationOnce(async (_url, body) => ok(body))
      .mockRejectedValue({ status: 503, code: "server_error" });
    await nudge();
    expect(await waiting()).toBe(600); // two batches were acknowledged, the rest kept
    // The first two requests were acknowledged; the third is the one that failed.
    const acknowledged = post.mock.calls.slice(0, 2).flatMap(([, body]) => body.points);
    expect(acknowledged.map((p: RoutePoint) => p.recorded_at)).toEqual(all.slice(0, 400).map((p) => p.recorded_at));

    post.mockClear();
    accepts();
    await nudge();
    expect(sent().map((p) => p.recorded_at)).toEqual(all.slice(400).map((p) => p.recorded_at));
    expect(await waiting()).toBe(0);
  });

  it("does not run two sends at once, whatever wakes it", async () => {
    server({});
    await refresh("5"); // and its own background send, so that none is left running
    await addToQueue(backlog(10));
    post.mockClear();
    let release: (value: unknown) => void = () => {};
    post.mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
    const first = nudge(); // a request is now out
    await new Promise((resolve) => setTimeout(resolve, 20));
    const second = nudge(); // the next nudge, and a new position, arrive meanwhile
    const third = ping();
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(post).toHaveBeenCalledTimes(1); // still the one request
    release(ok(post.mock.calls[0][1]));
    accepts();
    await Promise.all([first, second, third]);
    // The ten went out once; the new position went out after, and nothing twice.
    const times = sent().map((p) => p.recorded_at);
    expect(new Set(times).size).toBe(times.length);
    expect(await waiting()).toBe(0);
  });

  it("queues a position that comes twice once, so it is sent once", async () => {
    server({});
    await refresh("5"); // and its own background send, so that none is left running
    const one = backlog(1);
    await addToQueue(one);
    await addToQueue(one);
    expect(await waiting()).toBe(1);
    post.mockClear();
    accepts();
    await nudge();
    expect(sent()).toHaveLength(1);
  });

  it("sends the Location and internet events the service noted, with no points", async () => {
    server({});
    await refresh("5"); // and its own background send, so that none is left running
    await addToQueue([{ user: "5", event: "net_on", recorded_at: new Date().toISOString(), airplane: true }]);
    post.mockClear();
    await nudge();
    const body = post.mock.calls[0][1];
    expect(body.points).toEqual([]);
    expect(body.events).toEqual([expect.objectContaining({ event: "net_on", airplane: true })]);
  });
});
