/**
 * Every way the app uploads the queue, against the same answers: a batch leaves
 * the phone only when the server acknowledges it. The screen's own timer, app
 * open and reconnect are driven through the real RouteRecorder component.
 */
import AsyncStorage from "@react-native-async-storage/async-storage";
import * as Location from "expo-location";
import { onlineManager } from "@tanstack/react-query";
import { createElement } from "react";
import { AppState } from "react-native";

import { http } from "@/api/client";
import { tokenStore } from "@/api/tokenStore";
import { savePunchOut } from "@/attendance/pendingPunch";

import { runAutoSync } from "./autoSync";
import { addToQueue, waitingFor } from "./queue";
import type { RoutePoint } from "./queue";
import { RouteRecorder } from "./RouteRecorder";
import { refreshRouteRecording, sendRoute, stopRouteRecording } from "./routeRecording";

const { act, create } = require("react-test-renderer") as {
  act: (work: () => Promise<void>) => Promise<void>;
  create: (element: unknown) => { unmount: () => void };
};

let mockTask: (body: { data?: unknown; error?: unknown }) => Promise<void>;
jest.mock("./native", () => ({
  ROUTE_TASK: "route",
  TRACKING_SUPPORTED: true,
  batteryPercent: async () => 55,
  batteryRestricted: async () => false,
  taskManager: () => ({ defineTask: (_name: string, fn: typeof mockTask) => { mockTask = fn; } }),
}));
jest.mock("@react-native-community/netinfo", () => ({
  __esModule: true,
  default: {
    addEventListener: jest.fn(() => () => {}),
    fetch: jest.fn(async () => ({ isConnected: true, isInternetReachable: true, type: "wifi" })),
  },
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
  };
});
jest.mock("./phoneStatus", () => ({ reportPhone: jest.fn(async () => {}) }));
jest.mock("@/ui/confirm", () => ({ confirm: jest.fn(async () => true), notify: jest.fn() }));
jest.mock("@/lockSuppress", () => ({ withPrivilegedUI: (work: () => unknown) => work() }));
jest.mock("@/api/myAttendance", () => ({
  postPunch: jest.fn(async () => { throw { code: "network_error", message: "Network Error" }; }),
}));
jest.mock("@/store/authStore", () => ({
  useAuthStore: (pick: (state: unknown) => unknown) => pick({ status: "signedIn", user: { id: 7 } }),
}));

const get = http.get as jest.Mock;
const post = http.post as jest.Mock;
const USER = "7";
const MINUTE = 60 * 1000;
let now = 0;
let since = "";
let autoSync = true;

type Body = { points: RoutePoint[]; events: unknown[] };
const taken = (body: Body, over: object = {}) => ({
  accepted: body.points.length, duplicates: 0,
  rejected: { mock: 0, accuracy: 0, invalid: 0, outside_shift: 0 }, track: true, ...over,
});
const enveloped = (data: unknown, status = 200) => ({ status, data: { success: true, data, error: null, meta: {} } });
const serverAnswers = (over: object = {}) =>
  post.mockImplementation(async (_url, body: Body) => enveloped(taken(body, over)));

let made = 0;
const points = (count: number): RoutePoint[] => Array.from({ length: count }, () => {
  made += 1;
  return {
    user: USER, recorded_at: new Date(now - 20 * MINUTE + made).toISOString(), latitude: 26.4,
    longitude: 82.5, accuracy_m: 9, speed_kmh: 3, battery_pct: 60, is_mock: false,
  };
});
const times = async () => (await waitingFor(USER)).map((item) => item.recorded_at);
const batches = () => post.mock.calls.map(([, body]) => body.points.length);
/** Long enough for a send nobody waits for, with a pretend server that answers at once. */
const settle = () => new Promise<void>((resolve) => setTimeout(resolve, 40));

const realSetInterval = global.setInterval;
let screen: { unmount: () => void } | null = null;
let appState: (next: string) => void = () => {};
let timers: (() => void)[] = [];
const mount = () => act(async () => {
  screen = create(createElement(RouteRecorder));
  await settle();
});

let deliveries = 0;
const deliver = (locations: unknown[]) => mockTask({ data: { locations } });
const position = () => ({
  timestamp: now - MINUTE + (deliveries += 1), mocked: false,
  coords: { latitude: 26.4, longitude: 82.5, accuracy: 9, speed: 1 },
});

/** Each way an upload starts: queue the points, then set it off. */
const PATHS: [string, (queued: RoutePoint[]) => Promise<unknown>, number[]][] = [
  ["the open app's 60-second timer", async (queued) => {
    await mount();
    await addToQueue(queued);
    expect(timers).toHaveLength(1);
    timers[0]();
  }, [200, 200, 50]],
  ["opening the app", async (queued) => {
    await addToQueue(queued);
    await mount();
  }, [200, 200, 50]],
  ["coming back to the app", async (queued) => {
    await mount();
    await addToQueue(queued);
    appState("active");
  }, [200, 200, 50]],
  ["the network coming back with the app open", async (queued) => {
    await mount();
    await addToQueue(queued);
    onlineManager.setOnline(false);
    onlineManager.setOnline(true);
  }, [200, 200, 50]],
  ["a location delivery", async (queued) => {
    await addToQueue(queued);
    await deliver([position()]);
  }, [200, 200]],
  ["the recording service's nudge", async (queued) => {
    await addToQueue(queued);
    await deliver([]);
  }, [200, 200, 50]],
  ["automatic sync", async (queued) => {
    await addToQueue(queued);
    await runAutoSync();
  }, [200, 200, 50]],
  ["a Punch Out made without signal", async (queued) => {
    await addToQueue(queued);
    await savePunchOut({
      user: USER, occurred_at: new Date(now).toISOString(), latitude: "26.4", longitude: "82.5",
      attendance_type: "Office", remarks: "",
    });
    await refreshRouteRecording(USER);
  }, [200, 200, 50]],
];

const BAD_ANSWERS: [string, (body: Body) => Promise<unknown>][] = [
  ["a sign-in page", async () => ({ status: 200, data: "<!DOCTYPE html><title>Wi-Fi login</title>" })],
  ["unexpected JSON", async () => ({ status: 200, data: { data: { track: false } } })],
  ["a malformed reply", async (body) => enveloped(taken(body, { accepted: "200", track: false }))],
  ["another success status", async (body) => enveloped(taken(body, { track: false }), 204)],
  ["HTTP 500", async () => { throw { status: 500, code: "server_error" }; }],
  ["a timeout", async () => { throw { code: "network_error", message: "timeout of 20000ms exceeded" }; }],
];

beforeEach(async () => {
  await stopRouteRecording();
  await AsyncStorage.clear();
  jest.clearAllMocks();
  now = Date.parse("2026-12-21T06:00:00Z");
  jest.spyOn(Date, "now").mockImplementation(() => now);
  since = new Date(now - 30 * MINUTE).toISOString();
  autoSync = true;
  jest.spyOn(tokenStore, "getAccess").mockReturnValue("access");
  get.mockImplementation(async () => enveloped({
    track: true, selected: true, since, interval_seconds: 30, auto_sync: autoSync, user: USER,
  }));
  serverAnswers();
  onlineManager.setOnline(true);
  timers = [];
  jest.spyOn(global, "setInterval").mockImplementation(((work: () => void, ms?: number) => {
    if (ms !== 60000) return realSetInterval(work, ms);
    timers.push(work);
    return 0 as unknown as ReturnType<typeof setInterval>;
  }) as typeof setInterval);
  jest.spyOn(AppState, "addEventListener").mockImplementation(((_type: string, listener: typeof appState) => {
    appState = listener;
    return { remove: jest.fn() };
  }) as unknown as typeof AppState.addEventListener);
  // Punched in, with nothing waiting.
  await refreshRouteRecording(USER);
  await sendRoute(USER);
  post.mockClear();
});

afterEach(async () => {
  await act(async () => {
    screen?.unmount();
    screen = null;
    await settle();
  });
});

describe.each(PATHS)("%s", (_path, send, sizes) => {
  const run = async (queued: RoutePoint[]) => {
    await send(queued);
    await settle();
  };

  it("removes what the server acknowledges, up to its usual amount", async () => {
    const queued = points(450);
    await run(queued);
    expect(batches()).toEqual(sizes);
    const sent = new Set(post.mock.calls.flatMap(([, body]) => body.points).map((p: RoutePoint) => p.recorded_at));
    expect((await times()).filter((t) => sent.has(t))).toEqual([]);
    const total = sizes.reduce((a, b) => a + b, 0);
    expect(queued.filter((p) => !sent.has(p.recorded_at))).toHaveLength(450 - total);
  });

  it("removes a batch whose points the server answered for by refusing them", async () => {
    post.mockImplementation(async (_url, body: Body) => enveloped(taken(body, {
      accepted: body.points.length - 3, rejected: { mock: 1, accuracy: 2, invalid: 0, outside_shift: 0 },
    })));
    const queued = points(150);
    await run(queued);
    const left = await times();
    expect(queued.filter((p) => left.includes(p.recorded_at))).toEqual([]);
  });

  it.each(BAD_ANSWERS)("keeps every point, and goes no further, on %s", async (_name, answer) => {
    post.mockImplementation(async (_url, body: Body) => answer(body));
    const queued = points(450);
    await run(queued);
    expect(post).toHaveBeenCalledTimes(1);
    const left = new Set(await times());
    expect(queued.filter((p) => !left.has(p.recorded_at))).toEqual([]);
  });
});

describe("the app's own sends are not limited by automatic sync", () => {
  it("send everything with the pilot switch off, as often as they are asked", async () => {
    autoSync = false;
    await mount();
    await addToQueue(points(1000));
    timers[0]();
    await settle();
    expect(batches()).toEqual([200, 200, 200, 200, 200]);
    await addToQueue(points(1));
    timers[0]();
    await settle();
    expect(batches()).toEqual([200, 200, 200, 200, 200, 1]);
    expect(await times()).toEqual([]);
    expect(Location.startLocationUpdatesAsync).toHaveBeenCalled();
  });
});
