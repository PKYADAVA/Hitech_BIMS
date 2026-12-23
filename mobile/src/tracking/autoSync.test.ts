import AsyncStorage from "@react-native-async-storage/async-storage";
import * as Location from "expo-location";

import { http } from "@/api/client";
import { tokenStore } from "@/api/tokenStore";
import { savePunchOut } from "@/attendance/pendingPunch";

import { runAutoSync, startAutoSync, stopAutoSync } from "./autoSync";
import { addToQueue, waitingFor } from "./queue";
import type { RoutePoint } from "./queue";
import { flushWaiting, refreshRouteRecording, sendRoute, stopRouteRecording } from "./routeRecording";

type NetState = { isConnected: boolean | null; isInternetReachable: boolean | null; type?: string };
let mockListener: ((state: NetState) => void) | null = null;
const mockUnsubscribe = jest.fn();
const mockAddListener = jest.fn((listener: (state: NetState) => void) => {
  mockListener = listener;
  return mockUnsubscribe;
});
jest.mock("@react-native-community/netinfo", () => ({
  __esModule: true,
  default: { addEventListener: (l: (state: NetState) => void) => mockAddListener(l), fetch: jest.fn() },
}));

let mockTask: (body: { data?: unknown; error?: unknown }) => Promise<void>;
jest.mock("./native", () => ({
  ROUTE_TASK: "route",
  TRACKING_SUPPORTED: true,
  batteryPercent: async () => 55,
  batteryRestricted: async () => false,
  taskManager: () => ({ defineTask: (_name: string, fn: typeof mockTask) => { mockTask = fn; } }),
}));

jest.mock("expo-location", () => {
  let running = false;
  return {
    Accuracy: { Balanced: 3, High: 4 },
    hasStartedLocationUpdatesAsync: jest.fn(async () => running),
    startLocationUpdatesAsync: jest.fn(async () => { running = true; }),
    stopLocationUpdatesAsync: jest.fn(async () => { running = false; }),
    getCurrentPositionAsync: jest.fn(),
    getLastKnownPositionAsync: jest.fn(),
    getBackgroundPermissionsAsync: jest.fn(async () => ({ granted: true })),
    getForegroundPermissionsAsync: jest.fn(async () => ({ granted: true })),
  };
});
jest.mock("./phoneStatus", () => ({ reportPhone: jest.fn(async () => {}) }));
jest.mock("@/ui/confirm", () => ({ confirm: jest.fn(async () => true), notify: jest.fn() }));
jest.mock("@/lockSuppress", () => ({ withPrivilegedUI: (work: () => unknown) => work() }));

// Taken now: the restart test loads a second copy of the app, with its own task.
let routeTask: typeof mockTask;
beforeAll(() => {
  routeTask = mockTask;
});

const get = http.get as jest.Mock;
const post = http.post as jest.Mock;

const USER = "7";
const MINUTE = 60 * 1000;
let now = 0;

interface Answer { [key: string]: unknown }
let answer: Answer = {};
const server = (over: Answer = {}) => {
  answer = {
    track: true, selected: true, since: new Date(now - 30 * MINUTE).toISOString(),
    interval_seconds: 30, auto_sync: true, user: USER, ...over,
  };
  get.mockImplementation(async () => ({ data: { data: answer } }));
};
/** What the server answers for an upload it took, in its own envelope. */
type Body = { points: unknown[]; events: unknown[] };
const taken = (body: Body, over: Answer = {}) => ({
  accepted: body.points.length, duplicates: 0,
  rejected: { mock: 0, accuracy: 0, invalid: 0, outside_shift: 0 }, track: true,
  ...(body.events.length ? { events: { accepted: body.events.length, rejected: { invalid: 0, outside_shift: 0 } } } : {}),
  ...over,
});
const enveloped = (data: unknown, status = 200) => ({ status, data: { success: true, data, error: null, meta: {} } });
const ok = (body: Body, over: Answer = {}) => enveloped(taken(body, over));
const accepts = (track = true) => post.mockImplementation(async (_url, body: Body) => ok(body, { track }));
const refuses = (error: object) => post.mockRejectedValue(error);
const NO_SIGNAL = { message: "Network Error", code: "network_error" };

/** A shift as the app sets it up: the server's answer applied to the phone. */
async function punchedIn(over: Answer = {}) {
  server(over);
  await refreshRouteRecording(USER);
  await sendRoute(USER);
  get.mockClear();
  post.mockClear();
  (Location.startLocationUpdatesAsync as jest.Mock).mockClear();
}

let made = 0;
const points = (count: number, user = USER): RoutePoint[] => Array.from({ length: count }, () => {
  made += 1;
  return {
    user, recorded_at: new Date(now - 20 * MINUTE + made * 10).toISOString(), latitude: 26.4,
    longitude: 82.5, accuracy_m: 9, speed_kmh: 3, battery_pct: 60, is_mock: false,
  };
});
const waiting = async (user = USER) => (await waitingFor(user)).length;
const batches = () => post.mock.calls.map(([, body]) => body.points.length);

const emit = (connected: boolean | null, type = "cellular") =>
  mockListener!({ isConnected: connected, isInternetReachable: connected, type });
/** The network goes and comes back; resolves when the run it started is over. */
const restored = () => {
  emit(false);
  emit(true);
  return runAutoSync();
};
const idle = () => new Promise((resolve) => setTimeout(resolve, 30));

beforeEach(async () => {
  now = Date.parse("2026-12-21T06:00:00Z");
  jest.spyOn(Date, "now").mockImplementation(() => now);
  stopAutoSync();
  await stopRouteRecording();
  await AsyncStorage.clear();
  jest.clearAllMocks();
  mockListener = null;
  jest.spyOn(tokenStore, "getAccess").mockReturnValue("access");
  accepts();
  server();
  startAutoSync();
});

afterAll(() => stopAutoSync());

describe("the listener", () => {
  it("is registered once however often it is started, and can be taken off", () => {
    startAutoSync();
    startAutoSync();
    expect(mockAddListener).toHaveBeenCalledTimes(1);
    stopAutoSync();
    stopAutoSync();
    expect(mockUnsubscribe).toHaveBeenCalledTimes(1);
    startAutoSync();
    expect(mockAddListener).toHaveBeenCalledTimes(2);
  });

  it("sends what is waiting when the network comes back", async () => {
    await punchedIn();
    await addToQueue(points(2));
    emit(false);
    await idle();
    expect(post).not.toHaveBeenCalled();
    emit(true);
    await runAutoSync();
    expect(batches()).toEqual([2]);
    expect(await waiting()).toBe(0);
  });

  it("does nothing while the network simply stays on", async () => {
    await punchedIn();
    await addToQueue(points(2));
    // The first answer is not a restoration; nor is a change of network.
    emit(true);
    emit(true, "wifi");
    emit(null);
    emit(true);
    await idle();
    expect(get).not.toHaveBeenCalled();
    expect(post).not.toHaveBeenCalled();
    expect(await waiting()).toBe(2);
  });

  it("waits until a new connection is known to reach the internet", async () => {
    await punchedIn();
    await addToQueue(points(1));
    emit(false);
    mockListener!({ isConnected: true, isInternetReachable: false });
    await idle();
    expect(post).not.toHaveBeenCalled();
    emit(true);
    await runAutoSync();
    expect(batches()).toEqual([1]);
  });

  it("never asks for a position", async () => {
    await punchedIn();
    await addToQueue(points(3));
    await restored();
    expect(Location.getCurrentPositionAsync).not.toHaveBeenCalled();
    expect(Location.getLastKnownPositionAsync).not.toHaveBeenCalled();
    expect(Location.startLocationUpdatesAsync).not.toHaveBeenCalled();
  });
});

describe("how much and how often", () => {
  it("makes no request at all when nothing is waiting, and keeps its turn", async () => {
    await punchedIn();
    await restored();
    expect(get).not.toHaveBeenCalled();
    expect(post).not.toHaveBeenCalled();
    await addToQueue(points(1));
    await restored();
    expect(batches()).toEqual([1]);
  });

  it.each([
    [150, [150]],
    [350, [200, 150]],
    [600, [200, 200, 200]],
  ])("sends %i waiting points as %j", async (count, expected) => {
    await punchedIn();
    await addToQueue(points(count));
    await restored();
    expect(batches()).toEqual(expected);
    expect(await waiting()).toBe(0);
  });

  it("stops at three batches and leaves the rest for a later run", async () => {
    await punchedIn();
    await addToQueue(points(1000));
    await restored();
    expect(batches()).toEqual([200, 200, 200]);
    expect(await waiting()).toBe(400);
    now += 5 * MINUTE;
    await restored();
    expect(batches()).toEqual([200, 200, 200, 200, 200]);
    expect(await waiting()).toBe(0);
  });

  it("runs at most once in five minutes", async () => {
    await punchedIn();
    await addToQueue(points(1));
    await restored();
    await addToQueue(points(1));
    now += 5 * MINUTE - 1;
    await restored();
    expect(get).toHaveBeenCalledTimes(1);
    expect(await waiting()).toBe(1);
    now += 1;
    await restored();
    expect(batches()).toEqual([1, 1]);
  });

  it("is not locked out by a phone clock that has been set back", async () => {
    await punchedIn({ since: new Date(now - 3 * 60 * MINUTE).toISOString() });
    await addToQueue(points(1));
    await restored();
    await addToQueue(points(1));
    now -= 60 * MINUTE;
    await restored();
    expect(batches()).toEqual([1, 1]);
  });

  it("counts a run that got no answer as this five minutes' run", async () => {
    await punchedIn();
    await addToQueue(points(1));
    get.mockRejectedValue(NO_SIGNAL);
    await restored();
    server();
    await restored();
    expect(get).toHaveBeenCalledTimes(1);
    expect(post).not.toHaveBeenCalled();
    expect(await waiting()).toBe(1);
  });

  it("never runs twice at once", async () => {
    await punchedIn();
    await addToQueue(points(450));
    let out = 0;
    let most = 0;
    post.mockImplementation(async (_url, body: Body) => {
      out += 1;
      most = Math.max(most, out);
      await idle();
      out -= 1;
      return ok(body);
    });
    emit(false);
    emit(true);
    emit(false);
    emit(true);
    await Promise.all([runAutoSync(), runAutoSync(), runAutoSync(), sendRoute(USER, 2)]);
    await runAutoSync();
    expect(most).toBe(1);
    expect(get).toHaveBeenCalledTimes(1);
    expect(batches().reduce((a, b) => a + b, 0)).toBe(450);
    expect(await waiting()).toBe(0);
  });
});

describe("keeping points until the server has them", () => {
  it.each([
    ["no signal", NO_SIGNAL],
    ["a server fault", { status: 500, code: "server_error" }],
    ["a busy server", { status: 503, code: "server_error" }],
    ["another login's session", { status: 409, code: "conflict" }],
    ["a proxy's refusal", { status: 403, code: "network_error" }],
  ])("keeps them through %s", async (_name, error) => {
    await punchedIn();
    await addToQueue(points(450));
    refuses(error);
    await restored();
    expect(post).toHaveBeenCalledTimes(1);
    expect(await waiting()).toBe(450);
  });

  it("keeps what a later batch could not send", async () => {
    await punchedIn();
    await addToQueue(points(450));
    post.mockImplementationOnce(async (_url, body: Body) => ok(body))
      .mockRejectedValue(NO_SIGNAL);
    await restored();
    expect(await waiting()).toBe(250);
  });

  it("adds nothing twice and sends nothing twice", async () => {
    await punchedIn();
    const batch = points(5);
    await addToQueue(batch);
    await addToQueue(batch);
    await restored();
    now += 5 * MINUTE;
    await restored();
    expect(batches()).toEqual([5]);
  });
});

describe("who may be synced", () => {
  it("sends only the signed-in person's points", async () => {
    await punchedIn();
    await addToQueue([...points(2), ...points(3, "8")]);
    await restored();
    expect(batches()).toEqual([2]);
    expect(post.mock.calls[0][1].user).toBe(USER);
    expect(await waiting("8")).toBe(3);
  });

  it("does nothing when the phone's login is no longer the shift's", async () => {
    await punchedIn();
    await addToQueue(points(2));
    server({ user: "8" });
    await restored();
    expect(post).not.toHaveBeenCalled();
    expect(await waiting()).toBe(2);
  });

  it("does nothing when nobody is signed in", async () => {
    await punchedIn();
    await addToQueue(points(2));
    jest.spyOn(tokenStore, "getAccess").mockReturnValue(null);
    jest.spyOn(tokenStore, "hydrate").mockResolvedValue();
    await restored();
    expect(get).not.toHaveBeenCalled();
    expect(await waiting()).toBe(2);
  });
});

describe("the pilot switch", () => {
  it.each([
    ["switched off", { auto_sync: false }],
    ["not on the pilot list (an older server says nothing)", { auto_sync: undefined }],
  ])("makes no request when %s", async (_name, over) => {
    await punchedIn(over);
    await addToQueue(points(2));
    await restored();
    expect(get).not.toHaveBeenCalled();
    expect(post).not.toHaveBeenCalled();
    expect(await waiting()).toBe(2);
  });

  it("stops at once when switched off on the server, and stops asking", async () => {
    await punchedIn();
    await addToQueue(points(2));
    server({ auto_sync: false });
    await restored();
    now += 5 * MINUTE;
    server();
    await restored();
    expect(get).toHaveBeenCalledTimes(1);
    expect(post).not.toHaveBeenCalled();
    expect(await waiting()).toBe(2);
  });

  it("comes on again the next time the app reads the server", async () => {
    await punchedIn({ auto_sync: false });
    await punchedIn();
    await addToQueue(points(1));
    await restored();
    expect(batches()).toEqual([1]);
  });
});

describe("the shift", () => {
  it("does nothing after Punch Out", async () => {
    await punchedIn();
    await addToQueue(points(2));
    await stopRouteRecording();
    await restored();
    expect(get).not.toHaveBeenCalled();
    expect(post).not.toHaveBeenCalled();
    expect(await waiting()).toBe(2);
  });

  it("does nothing when the server says the shift is over", async () => {
    await punchedIn();
    await addToQueue(points(2));
    server({ track: false, since: null });
    await restored();
    expect(post).not.toHaveBeenCalled();
    expect(await waiting()).toBe(2);
  });

  it("does nothing when the server has a different shift from the phone", async () => {
    await punchedIn();
    await addToQueue(points(2));
    server({ since: new Date(now - MINUTE).toISOString() });
    await restored();
    expect(post).not.toHaveBeenCalled();
  });

  it("stops between batches when Punch Out arrives during a run", async () => {
    await punchedIn();
    await addToQueue(points(600));
    post.mockImplementation(async (_url, body: Body) => {
      await stopRouteRecording();
      return ok(body);
    });
    await restored();
    expect(batches()).toEqual([200]);
    expect(await waiting()).toBe(400);
  });

  it("stops at once on a Punch Out made without signal, keeping the points", async () => {
    await punchedIn();
    await addToQueue(points(2));
    await savePunchOut({
      user: USER, occurred_at: new Date(now).toISOString(), latitude: "26.4", longitude: "82.5",
      attendance_type: "Office", remarks: "",
    });
    // Even before the recorder has cleared the shift.
    await restored();
    expect(get).not.toHaveBeenCalled();
    await stopRouteRecording(); // as the Punch Out button does
    await restored();
    expect(get).not.toHaveBeenCalled();
    expect(post).not.toHaveBeenCalled();
    expect(await waiting()).toBe(2);
    // The existing recovery is untouched: opening the app still sends them.
    await sendRoute(USER);
    expect(await waiting()).toBe(0);
  });

  it("does nothing for a shift older than sixteen hours", async () => {
    await punchedIn();
    await addToQueue(points(2));
    now += 16 * 60 * MINUTE;
    await restored();
    expect(get).not.toHaveBeenCalled();
    expect(await waiting()).toBe(2);
  });
});

describe("after the app restarts", () => {
  it("remembers when it last ran", async () => {
    await punchedIn();
    await addToQueue(points(1));
    await restored();
    await addToQueue(points(1));
    const disk = await AsyncStorage.multiGet(await AsyncStorage.getAllKeys());

    // A new process: nothing in memory, the same storage.
    jest.resetModules();
    const storage = require("@react-native-async-storage/async-storage");
    await (storage.default ?? storage).multiSet(disk);
    const fresh: typeof import("./autoSync") = require("./autoSync");
    const client: typeof import("@/api/client") = require("@/api/client");
    const tokens: typeof import("@/api/tokenStore") = require("@/api/tokenStore");
    jest.spyOn(tokens.tokenStore, "getAccess").mockReturnValue("access");
    const get2 = client.http.get as jest.Mock;
    const post2 = client.http.post as jest.Mock;
    get2.mockImplementation(async () => ({ data: { data: answer } }));
    post2.mockImplementation(async (_url, body: Body) => ok(body));

    now += 4 * MINUTE;
    await fresh.runAutoSync();
    expect(get2).not.toHaveBeenCalled();
    now += MINUTE;
    await fresh.runAutoSync();
    expect(post2).toHaveBeenCalledTimes(1);
  });
});

/** Uploads that take a moment, so that another trigger can arrive while one is out. */
function slow() {
  const flight = { out: 0, most: 0, times: [] as string[] };
  post.mockImplementation(async (_url, body: Body) => {
    flight.out += 1;
    flight.most = Math.max(flight.most, flight.out);
    await idle();
    flight.out -= 1;
    flight.times.push(...(body.points as RoutePoint[]).map((p) => p.recorded_at));
    return ok(body);
  });
  return flight;
}
/** Resolves once this many uploads have gone out. */
async function posted(count: number) {
  while (post.mock.calls.length < count) await new Promise((resolve) => setTimeout(resolve, 1));
}
let deliveries = 0; // each a new position, at its own time
const location = () => routeTask({
  data: { locations: [{ timestamp: now - MINUTE + (deliveries += 1), mocked: false, coords: { latitude: 26.4, longitude: 82.5, accuracy: 9, speed: 1 } }] },
});
const times = async () => (await waitingFor(USER)).map((item) => item.recorded_at);

describe("the automatic run beside the app's other sends", () => {
  it("1. an unrestricted send goes on beyond three batches", async () => {
    await punchedIn();
    await addToQueue(points(1000));
    await sendRoute(USER);
    expect(batches()).toEqual([200, 200, 200, 200, 200]);
    expect(await waiting()).toBe(0);
  });

  it("2. a limited run sends no more than three batches", async () => {
    await punchedIn();
    await addToQueue(points(1000));
    await flushWaiting(USER, 3);
    expect(batches()).toEqual([200, 200, 200]);
    expect(await waiting()).toBe(400);
  });

  it("3. a limited trigger cannot stop an unrestricted send", async () => {
    await punchedIn();
    await addToQueue(points(1000));
    const flight = slow();
    const everything = sendRoute(USER);
    await posted(1);
    const automatic = restored();
    await everything;
    expect(await waiting()).toBe(0);
    await automatic;
    expect(batches()).toEqual([200, 200, 200, 200, 200]);
    expect(flight.most).toBe(1);
  });

  it("4. an unrestricted send does not take on an automatic run's limit", async () => {
    await punchedIn();
    await addToQueue(points(1000));
    const flight = slow();
    const automatic = restored();
    await posted(1);
    const everything = sendRoute(USER);
    await automatic;
    expect(post.mock.calls.length).toBeLessThanOrEqual(4); // three, and perhaps the next turn's first
    await everything;
    expect(batches()).toEqual([200, 200, 200, 200, 200]);
    expect(await waiting()).toBe(0);
    expect(flight.most).toBe(1);
  });

  it("4. nor the two batches of a location delivery's send", async () => {
    await punchedIn();
    await addToQueue(points(999));
    slow();
    const delivery = location();
    await posted(1);
    const everything = sendRoute(USER);
    await Promise.all([delivery, everything]);
    expect(await waiting()).toBe(0);
  });

  it("5. a second trigger cannot get past the limit", async () => {
    await punchedIn();
    await addToQueue(points(1000));
    slow();
    const first = restored();
    await posted(1);
    now += 5 * MINUTE; // even with the five minutes over while the first is out
    const second = restored();
    await Promise.all([first, second]);
    expect(batches()).toEqual([200, 200, 200]);
    expect(await waiting()).toBe(400);
  });

  it("6. a location delivery during a run adds no fourth batch", async () => {
    await punchedIn();
    await addToQueue(points(1000));
    slow();
    const automatic = restored();
    await posted(1);
    await location(); // does not wait for the run either
    expect(post.mock.calls.length).toBeLessThan(3);
    await automatic;
    await idle();
    expect(batches()).toEqual([200, 200, 200]);
    expect(await waiting()).toBe(401); // its point is kept for the next send
    await location();
    expect(await waiting()).toBe(2); // the delivery's own two batches, as before
  });

  it("a delivery does not wait for a send that is already out", async () => {
    await punchedIn();
    await addToQueue(points(1));
    let release = () => {};
    post.mockImplementationOnce((_url, body: Body) => new Promise((resolve) => {
      release = () => resolve(ok(body));
    }));
    const out = sendRoute(USER);
    await posted(1);
    const done = await Promise.race([location().then(() => true), idle().then(() => false)]);
    release();
    await out;
    expect(done).toBe(true);
  });

  it("6. a run that starts behind a delivery's send still sends only three", async () => {
    await punchedIn();
    await addToQueue(points(1199));
    const flight = slow();
    const delivery = location();
    await posted(1);
    const automatic = restored();
    await Promise.all([delivery, automatic]);
    expect(batches()).toEqual([200, 200, 200, 200, 200]); // two the delivery's, three the run's
    expect(await waiting()).toBe(200);
    expect(flight.most).toBe(1);
  });
});

describe("what counts as the server having the points", () => {
  const good = (body: Body) => taken(body);
  const without = (body: Body, key: string) => {
    const data: Answer = { ...taken(body) };
    delete data[key];
    return data;
  };
  const retained = async (answerFor: (body: Body) => unknown) => {
    await punchedIn();
    await addToQueue(points(450));
    post.mockImplementation(async (_url, body: Body) => answerFor(body));
    await restored();
    expect(post).toHaveBeenCalledTimes(1);
    expect(await waiting()).toBe(450);
  };

  it.each<[string, (body: Body) => unknown]>([
    ["a sign-in page", () => ({ status: 200, data: "<!DOCTYPE html><title>Wi-Fi login</title>" })],
    ["an empty body", () => ({ status: 200, data: "" })],
  ])("7. keeps the batch when the answer is %s", (_name, answerFor) => retained(answerFor));

  it.each<[string, (body: Body) => unknown]>([
    ["someone else's JSON", () => ({ status: 200, data: { ok: true } })],
    ["JSON without the envelope", (body) => ({ status: 200, data: { data: good(body) } })],
    ["an envelope that says it failed", (body) => ({ status: 200, data: { success: false, data: good(body) } })],
    ["an envelope round something else", () => enveloped({ track: true })],
    ["no body at all", () => ({ status: 200, data: null })],
  ])("8. keeps the batch for %s", (_name, answerFor) => retained(answerFor));

  it.each<[string, (body: Body) => unknown]>([
    ["counts that fall short", (body) => ok(body, { accepted: 199 })],
    ["counts that add to too many", (body) => ok(body, { duplicates: 1 })],
    ["a count that is text", (body) => ok(body, { accepted: "200" })],
    ["a negative count", (body) => ok(body, { accepted: 201, duplicates: -1 })],
    ["no refusal counts", (body) => enveloped(without(body, "rejected"))],
    ["refusals as a list", (body) => ok(body, { rejected: [] })],
    ["no word on the shift", (body) => enveloped(without(body, "track"))],
    ["another success status", (body) => enveloped(good(body), 202)],
  ])("9. keeps the batch for %s", (_name, answerFor) => retained(answerFor));

  it("9. keeps a batch with Location changes unless they are answered for too", async () => {
    await punchedIn();
    await addToQueue([...points(2), {
      user: USER, recorded_at: new Date(now - MINUTE).toISOString(), event: "gps_off", airplane: false,
    }]);
    post.mockImplementation(async (_url, body: Body) => ok(body, { events: undefined }));
    await restored();
    expect(await waiting()).toBe(3);
    accepts();
    now += 5 * MINUTE;
    await restored();
    expect(await waiting()).toBe(0);
  });

  it("10. removes only the acknowledged points", async () => {
    await punchedIn();
    await addToQueue([...points(450), ...points(3, "8")]);
    const before = await times();
    post.mockImplementationOnce(async (_url, body: Body) => ok(body))
      .mockImplementation(async () => ({ status: 200, data: "<html></html>" }));
    await restored();
    expect(await times()).toEqual(before.slice(200));
    expect(await waiting("8")).toBe(3);
  });

  it("10. takes an answer that refused or already had some of the points", async () => {
    await punchedIn();
    await addToQueue(points(10));
    post.mockImplementation(async (_url, body: Body) =>
      ok(body, { accepted: 6, duplicates: 1, rejected: { mock: 1, accuracy: 2, invalid: 0, outside_shift: 0 } }));
    await restored();
    expect(await waiting()).toBe(0);
  });

  it("10. takes one count for a time that was queued twice", async () => {
    await punchedIn();
    const [point] = points(1);
    await addToQueue([point, { ...point }]);
    post.mockImplementation(async (_url, body: Body) => ok(body, { accepted: 1 }));
    await restored();
    expect(await waiting()).toBe(0);
  });

  it.each([
    ["no signal", NO_SIGNAL],
    ["a timeout", { code: "network_error", message: "timeout of 20000ms exceeded" }],
  ])("11. keeps the batch through %s", async (_name, error) => {
    await punchedIn();
    await addToQueue(points(450));
    refuses(error);
    await restored();
    expect(await waiting()).toBe(450);
  });

  it.each([500, 502, 503, 504, 404, 429])("12. keeps the batch through a %i", async (status) => {
    await punchedIn();
    await addToQueue(points(450));
    refuses({ status, code: "error" });
    await restored();
    expect(post).toHaveBeenCalledTimes(1);
    expect(await waiting()).toBe(450);
  });
});

describe("the app's other sends keep the same rule", () => {
  const PAGE = { status: 200, data: "<!DOCTYPE html><title>Wi-Fi login</title>" };
  const senders: [string, () => Promise<unknown>][] = [
    ["an open app's send", () => sendRoute(USER)],
    ["the recording service's nudge", () => flushWaiting(USER)],
    ["a location delivery", () => location()],
    ["a refresh of the screen", async () => {
      await refreshRouteRecording(USER);
      await sendRoute(USER);
    }],
  ];

  it.each(senders)("%s keeps the batch behind a sign-in page", async (_name, send) => {
    await punchedIn();
    await addToQueue(points(450));
    const before = await times();
    post.mockImplementation(async () => PAGE);
    await send();
    expect(post).toHaveBeenCalled();
    expect((await times()).slice(0, 450)).toEqual(before);
  });

  it.each(senders)("%s removes what the server acknowledges", async (_name, send) => {
    await punchedIn();
    await addToQueue(points(150));
    const before = await times();
    await send();
    expect((await times()).filter((t) => before.includes(t))).toEqual([]);
  });

  it.each<[string, unknown]>([
    ["someone else's JSON", { status: 200, data: { data: { track: false } } }],
    ["counts that fall short", enveloped({
      accepted: 1, duplicates: 0, rejected: {}, track: false,
    })],
  ])("neither drops points nor stops recording on %s", async (_name, reply) => {
    await punchedIn();
    await addToQueue(points(5));
    post.mockImplementation(async () => reply);
    await sendRoute(USER);
    expect(await waiting()).toBe(5);
    expect(await Location.hasStartedLocationUpdatesAsync("route")).toBe(true);
  });

  it("an offline Punch Out's points stay until the server has them", async () => {
    await punchedIn();
    await addToQueue(points(2));
    await stopRouteRecording();
    post.mockImplementationOnce(async () => PAGE);
    await sendRoute(USER);
    expect(await waiting()).toBe(2);
    await sendRoute(USER);
    expect(await waiting()).toBe(0);
  });
});

describe("many triggers at once", () => {
  it("13. never has two uploads out, sends nothing twice and loses nothing", async () => {
    await punchedIn();
    await addToQueue(points(1800));
    const all = await times();
    const flight = slow();
    const first = restored();
    await posted(1);
    await Promise.all([
      first, restored(), runAutoSync(), sendRoute(USER), sendRoute(USER), sendRoute(USER, 2),
      flushWaiting(USER), flushWaiting(USER, 3), location(),
    ]);
    expect(flight.most).toBe(1);
    expect(new Set(flight.times).size).toBe(flight.times.length);
    const left = await times();
    const sentSet = new Set(flight.times);
    expect(all.filter((t) => !sentSet.has(t) && !left.includes(t))).toEqual([]);
    expect(left.filter((t) => sentSet.has(t))).toEqual([]);
  });

  it("13. a failed upload in the middle leaves its points for the next turn", async () => {
    await punchedIn();
    await addToQueue(points(600));
    const flight = slow();
    post.mockImplementationOnce(async () => {
      await idle();
      throw NO_SIGNAL;
    });
    const automatic = restored();
    await posted(1);
    await Promise.all([automatic, sendRoute(USER)]);
    expect(new Set(flight.times).size).toBe(600);
    expect(flight.times).toHaveLength(600);
    expect(await waiting()).toBe(0);
  });

  it("14. an empty queue makes no upload request, whatever triggers", async () => {
    await punchedIn();
    await Promise.all([restored(), sendRoute(USER), sendRoute(USER, 2), flushWaiting(USER), flushWaiting(USER, 3)]);
    expect(post).not.toHaveBeenCalled();
    expect(get).not.toHaveBeenCalled();
  });
});
