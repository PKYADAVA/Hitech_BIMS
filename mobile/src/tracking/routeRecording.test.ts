import AsyncStorage from "@react-native-async-storage/async-storage";
import * as Location from "expo-location";
import { Linking } from "react-native";

import { http } from "@/api/client";
import { tokenStore } from "@/api/tokenStore";

import {
  allowAlways, allowRouteRecording, offerAlwaysAllow, refreshRouteRecording, sendRoute, stopRouteRecording, useRouteStore,
} from "./routeRecording";
import { addToQueue } from "./queue";

let mockTask: (body: { data?: unknown; error?: unknown }) => Promise<void>;
jest.mock("./native", () => ({
  ROUTE_TASK: "route",
  TRACKING_SUPPORTED: true,
  batteryPercent: async () => 55,
  batteryRestricted: async () => true,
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
jest.mock("@/ui/confirm", () => ({ confirm: jest.fn(async () => true), notify: jest.fn() }));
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
const accepts = (track = true) => post.mockResolvedValue({ data: { data: { track } } });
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
