/**
 * When a saved Punch Out may leave the phone: only once the server confirms it.
 * The real HTTP client, against a pretend server.
 */
import AsyncStorage from "@react-native-async-storage/async-storage";
import axios, { AxiosError, InternalAxiosRequestConfig } from "axios";
import * as FileSystem from "expo-file-system/legacy";

import { tokenStore } from "@/api/tokenStore";
import { notify } from "@/ui/confirm";

import {
  confirmsPunchOut, loadRefused, PendingPunch, punchOutWaiting, punchRef, removeRefused, retryRefused,
  savePunchOut, sendPendingPunch, usePendingPunch, useRefusedPunches,
} from "./pendingPunch";
import { runAutoSync } from "@/tracking/autoSync";
import { addToQueue, waitingFor } from "@/tracking/queue";

jest.unmock("@/api/client");
jest.mock("@/monitoring", () => ({ reportApiFailure: jest.fn(), reportSlowRequest: jest.fn() }));
jest.mock("@/query/queryClient", () => ({ queryClient: { invalidateQueries: jest.fn() } }));
jest.mock("@/ui/confirm", () => ({ confirm: jest.fn(), notify: jest.fn() }));
jest.mock("expo-file-system/legacy", () => ({
  documentDirectory: "file:///docs/", copyAsync: jest.fn(async () => {}), deleteAsync: jest.fn(async () => {}),
  getInfoAsync: jest.fn(async () => ({ exists: false })),
}));
jest.mock("@/tracking/native", () => ({
  ROUTE_TASK: "route", TRACKING_SUPPORTED: true, taskManager: () => ({ defineTask: () => {} }),
}));

const { http } = jest.requireActual<typeof import("@/api/client")>("@/api/client");

const PENDING = "bims.punch.pending";
const REFUSED = "bims.punch.refused";
/** 11:30 UTC is 5:00 PM in India. */
const saved: PendingPunch = {
  user: "5", occurred_at: "2026-12-14T11:30:40.000Z", latitude: "26.4", longitude: "82.5",
  attendance_type: "regular", remarks: "",
};

const nameOf = (config: InternalAxiosRequestConfig) => config.headers["Idempotency-Key"] as string;
/** The server's reply to the request it was sent, with anything put wrong. */
const answer = (config: InternalAxiosRequestConfig, data: object = {}) => ({
  success: true, error: null, meta: {},
  data: {
    message: "Checked out.", time: "05:00 PM", date: "14 Dec 2026", late: false,
    user: "5", employee_id: 3, attendance_id: 8, check_out_at: "2026-12-14T17:00:40+05:30",
    punch_ref: nameOf(config), ...data,
  },
});
const confirmed = (data: object = {}) => (config: InternalAxiosRequestConfig) => answer(config, data);
const refusal = (code: string, message: string) =>
  ({ success: false, data: null, error: { code, message, fields: {} }, meta: {} });

/** Our server's refusal of the request it was sent, with anything put wrong. */
const rejected = (message: string, extra: object = {}) => (config: InternalAxiosRequestConfig) => ({
  ...refusal("validation_error", message),
  error: {
    code: "validation_error", message, fields: {},
    user: "5", punch_ref: nameOf(config), place_refused: false, ...extra,
  },
});

type Reply = [number, unknown, Record<string, string>?];
let requests: InternalAxiosRequestConfig[] = [];
/** The server's next answers; the last one repeats. */
function server(...replies: Reply[]) {
  const left = [...replies];
  http.defaults.adapter = async (config) => {
    requests.push(config);
    const [status, body, headers = {}] = left.length > 1 ? left.shift()! : left[0];
    const data = typeof body === "function" ? body(config) : body;
    const response = { status, data, statusText: "", headers, config };
    if (status >= 400) throw new AxiosError("failed", "ERR_BAD_RESPONSE", config, {}, response);
    return response;
  };
}
const offline = () => {
  http.defaults.adapter = async (config) => {
    requests.push(config);
    throw new AxiosError("Network Error", "ERR_NETWORK", config, {});
  };
};
const stored = async (key = PENDING) => {
  const value = JSON.parse((await AsyncStorage.getItem(key)) ?? "[]");
  return Array.isArray(value) ? value : [value];
};
/** What the request carried, field by field, whichever FormData the runtime has. */
const fields = (config: InternalAxiosRequestConfig) => {
  const form = config.data as unknown as { _parts?: [string, unknown][]; entries?: () => Iterable<[string, unknown]> };
  return Object.fromEntries(form._parts ?? Array.from(form.entries!()));
};

beforeEach(async () => {
  jest.clearAllMocks();
  await AsyncStorage.clear();
  usePendingPunch.setState({ pending: null });
  useRefusedPunches.setState({ refused: [] });
  requests = [];
  jest.spyOn(tokenStore, "getAccess").mockReturnValue("access");
  jest.spyOn(tokenStore, "getRefresh").mockReturnValue(null);
  server([200, confirmed()]);
});

const kept = async () => {
  await expect(sendPendingPunch("5")).resolves.toBe(true);
  expect(await stored()).toEqual([saved]);
  expect(usePendingPunch.getState().pending).toEqual(saved);
  expect(notify).not.toHaveBeenCalled();
};

describe("the confirmation", () => {
  beforeEach(() => savePunchOut(saved));

  it("removes the saved punch out, and says it is recorded", async () => {
    await expect(sendPendingPunch("5")).resolves.toBe(false);
    expect(await stored()).toEqual([]);
    expect(usePendingPunch.getState().pending).toBeNull();
    expect(notify).toHaveBeenCalledWith("Punch Out sent", expect.any(String));
    expect(requests[0].url).toBe("/hr/my-attendance/check_out");
  });

  it("keeps it when a Wi-Fi sign-in page answers", async () => {
    server([200, "<!DOCTYPE html><title>Wi-Fi login</title>"]);
    await kept();
  });

  it.each([
    ["someone else's JSON", { ok: true }],
    ["JSON without the envelope", { data: { message: "Checked out." } }],
    ["an envelope that says it failed", { success: false, data: { message: "Checked out." } }],
    ["an empty body", ""],
    ["no data", { success: true, data: null }],
  ])("keeps it on %s", async (_name, body) => {
    server([200, body]);
    await kept();
  });

  it.each([
    ["a Punch In's answer", { message: "Checked in." }],
    ["the reply of a server without this update", {
      user: undefined, employee_id: undefined, attendance_id: undefined,
      check_out_at: undefined, punch_ref: undefined,
    }],
    ["another person", { user: "6" }],
    ["another request", { punch_ref: "punch-out-5-1" }],
    ["no request named", { punch_ref: "" }],
    ["no attendance record", { attendance_id: undefined }],
    ["a record number that is not one", { attendance_id: 0 }],
    ["no time", { check_out_at: undefined }],
    ["a time without its zone", { check_out_at: "2026-12-14T17:00:40" }],
    ["a time that is not one", { check_out_at: "soon" }],
  ])("keeps it on %s", async (_name, data) => {
    server([200, confirmed(data)]);
    await kept();
  });

  it("keeps it on another success status", async () => {
    server([201, confirmed()]);
    await kept();
  });

  it.each([
    ["a proxy's plain page", "<html>Bad Request</html>"],
    ["something else's JSON", { error: "Bad Request" }],
    ["a look-alike naming no request", refusal("validation_error", "Bad Request")],
    ["a refusal of another request", rejected("No.", { punch_ref: "punch-out-5-1" })],
    ["a refusal about another person", rejected("No.", { user: "6" })],
  ])("keeps it on a 400 that is %s", async (_name, body) => {
    server([400, body]);
    await kept();
    expect(await stored(REFUSED)).toEqual([]);
  });

  it("sets aside, without deleting, what our server refuses", async () => {
    server([400, rejected("No shift was running.")]);
    await expect(sendPendingPunch("5")).resolves.toBe(false);
    expect(await stored()).toEqual([]);
    expect(await stored(REFUSED)).toEqual([{ ...saved, reason: "No shift was running." }]);
    expect(useRefusedPunches.getState().refused).toHaveLength(1);
    expect(notify).toHaveBeenCalledWith("Punch Out not accepted", expect.stringContaining("No shift was running."));
    expect(FileSystem.deleteAsync).not.toHaveBeenCalled();
    await sendPendingPunch("5"); // not sent again
    expect(requests).toHaveLength(1);
  });

  it.each([
    ["our server", refusal("permission_denied", "No access.")],
    ["a proxy", "<html>blocked</html>"],
    ["something else's JSON", { error: "Forbidden" }],
  ])("keeps it, to be tried again, on a 403 from %s", async (_name, body) => {
    server([403, body]);
    await kept();
  });

  it.each([500, 502, 503, 409, 429])("keeps it on a %i", async (status) => {
    server([status, refusal("server_error", "Busy.")]);
    await kept();
  });

  it("keeps it when the request times out, and when there is no network", async () => {
    http.defaults.adapter = async (config) => {
      throw new AxiosError("timeout of 20000ms exceeded", "ECONNABORTED", config, {});
    };
    await kept();
    offline();
    await kept();
  });
});

describe("the request's name", () => {
  const BUSY: Reply = [409, refusal("idempotency_in_progress", "Still being processed.")];
  const REPLAY = { "idempotent-replay": "true" };
  const recent = { ...saved, occurred_at: new Date(Date.now() - 60 * 1000).toISOString() };

  it("stays the same while the punch is new, so the server does it once", async () => {
    await savePunchOut(recent);
    server(BUSY, BUSY, [200, confirmed()]);
    await sendPendingPunch("5");
    await sendPendingPunch("5");
    await expect(sendPendingPunch("5")).resolves.toBe(false);
    expect(requests.map(nameOf)).toEqual([punchRef(recent), punchRef(recent), punchRef(recent)]);
  });

  it.each<[string, Reply]>([
    ["a request stuck half way", BUSY],
    ["an old answer the server repeats", [200, confirmed({ punch_ref: undefined }), REPLAY]],
    ["an old 429 the server repeats", [429, refusal("throttled", "Slow down."), REPLAY]],
  ])("is changed for an old punch to get past %s", async (_name, first) => {
    await savePunchOut(saved);
    server(first, [200, confirmed()]);
    await expect(sendPendingPunch("5")).resolves.toBe(false);
    expect(requests).toHaveLength(2);
    expect(nameOf(requests[1])).toMatch(new RegExp(`^${punchRef(saved)}-\\d+$`));
  });

  it.each<[string, Reply]>([
    ["a server failure", [500, refusal("server_error", "Busy.")]],
    ["a lost sign-in", [401, refusal("not_authenticated", "Sign in.")]],
    ["a sign-in page", [200, "<html></html>"]],
  ])("is not changed after %s", async (_name, reply) => {
    await savePunchOut(saved);
    server(reply);
    await sendPendingPunch("5");
    expect(requests).toHaveLength(1);
  });
});

describe("the sign-in", () => {
  beforeEach(async () => {
    await savePunchOut(saved);
    let access = "expired";
    jest.spyOn(tokenStore, "getAccess").mockImplementation(() => access);
    jest.spyOn(tokenStore, "getRefresh").mockReturnValue("refresh");
    jest.spyOn(tokenStore, "set").mockImplementation(async (next) => { access = next; });
    jest.spyOn(tokenStore, "clear").mockResolvedValue();
    http.defaults.adapter = async (config) => {
      requests.push(config);
      const response = { data: answer(config), status: 200, statusText: "OK", headers: {}, config };
      if (config.headers.Authorization !== "Bearer new") {
        throw new AxiosError("expired", "ERR_BAD_REQUEST", config, {},
          { ...response, status: 401, data: refusal("not_authenticated", "expired") });
      }
      return response;
    };
  });

  it("is renewed, and the punch out is then delivered", async () => {
    const renew = jest.spyOn(axios, "post").mockResolvedValue({ data: { data: { access: "new", refresh: "next" } } });
    await expect(sendPendingPunch("5")).resolves.toBe(false);
    expect(renew).toHaveBeenCalledTimes(1);
    expect(requests).toHaveLength(2);
    expect(nameOf(requests[1])).toBe(punchRef(saved));
    expect(await stored()).toEqual([]);
  });

  it.each([
    ["gets no answer", new AxiosError("Network Error", "ERR_NETWORK")],
    ["is rejected", new AxiosError("rejected", "ERR_BAD_REQUEST", undefined, {}, {
      status: 401, data: refusal("token_not_valid", "Signed out."), statusText: "", headers: {},
      config: {} as InternalAxiosRequestConfig,
    })],
  ])("keeps the punch out when the renewal %s", async (_name, error) => {
    jest.spyOn(axios, "post").mockRejectedValue(error);
    await expect(sendPendingPunch("5")).resolves.toBe(true);
    expect(await stored()).toEqual([saved]);
  });
});

describe("waiting, retrying and whose it is", () => {
  it("is still there after the app restarts, and is sent then", async () => {
    await savePunchOut(saved);
    const disk = await AsyncStorage.multiGet(await AsyncStorage.getAllKeys());
    jest.resetModules();
    const storage = require("@react-native-async-storage/async-storage");
    await (storage.default ?? storage).multiSet(disk);
    const fresh: typeof import("./pendingPunch") = require("./pendingPunch");
    await expect(fresh.punchOutWaiting("5")).resolves.toBe(true);
    const client = jest.requireActual<typeof import("@/api/client")>("@/api/client");
    client.http.defaults.adapter = async () => { throw new AxiosError("Network Error", "ERR_NETWORK"); };
    await expect(fresh.sendPendingPunch("5")).resolves.toBe(true);
    expect(fresh.usePendingPunch.getState().pending).toEqual(saved);
  });

  it("reads a punch out saved by the version before this one", async () => {
    await AsyncStorage.setItem(PENDING, JSON.stringify(saved));
    await expect(sendPendingPunch("5")).resolves.toBe(false);
    expect(requests).toHaveLength(1);
  });

  it("stores a single punch out in the shape the version before this one reads", async () => {
    await savePunchOut(saved);
    expect(JSON.parse((await AsyncStorage.getItem(PENDING))!)).toEqual(saved);
  });

  it("goes through once the network is back", async () => {
    await savePunchOut(saved);
    offline();
    await expect(sendPendingPunch("5")).resolves.toBe(true);
    server([200, confirmed()]);
    await expect(sendPendingPunch("5")).resolves.toBe(false);
    expect(await stored()).toEqual([]);
  });

  it("sends the same punch every time, and once however many ask", async () => {
    const recent = { ...saved, occurred_at: new Date(Date.now() - 60 * 1000).toISOString() };
    await savePunchOut(recent);
    server([200, "<html></html>"], [200, confirmed()]);
    await Promise.all([sendPendingPunch("5"), sendPendingPunch("5")]);
    expect(requests).toHaveLength(1);
    await Promise.all([sendPendingPunch("5"), sendPendingPunch("5")]);
    await sendPendingPunch("5");
    expect(requests).toHaveLength(2);
    // The server tells a repeat by these, so they must not change between tries.
    expect(requests.map((r) => fields(r).occurred_at)).toEqual([recent.occurred_at, recent.occurred_at]);
    expect(new Set(requests.map(nameOf)).size).toBe(1);
  });

  it("goes only under its own person's sign-in, with its own time and place", async () => {
    await savePunchOut(saved);
    await expect(sendPendingPunch("6")).resolves.toBe(false);
    expect(requests).toHaveLength(0);
    expect(await punchOutWaiting("5")).toBe(true);
    await sendPendingPunch("5");
    expect(fields(requests[0])).toEqual({
      occurred_at: saved.occurred_at, latitude: "26.4", longitude: "82.5",
      attendance_type: "regular", remarks: "",
    });
  });

  it("removes only the punch out that was confirmed", async () => {
    const other = { ...saved, user: "6", occurred_at: "2026-12-14T12:00:00.000Z" };
    await savePunchOut(saved);
    await savePunchOut(other);
    await sendPendingPunch("5");
    expect(await stored()).toEqual([other]);
  });

  it("never writes over an unsent punch out, or its selfie, with the next one", async () => {
    const next = { ...saved, occurred_at: "2026-12-15T11:30:00.000Z" };
    await savePunchOut({ ...saved, photo: "file:///cache/one.jpg" });
    await savePunchOut({ ...next, photo: "file:///cache/two.jpg" });
    const both = await stored();
    expect(both.map((p: PendingPunch) => p.occurred_at)).toEqual([saved.occurred_at, next.occurred_at]);
    expect(new Set(both.map((p: PendingPunch) => p.photo)).size).toBe(2);
    await expect(sendPendingPunch("5")).resolves.toBe(false);
    expect(requests.map((r) => fields(r).occurred_at)).toEqual([saved.occurred_at, next.occurred_at]);
    expect(new Set(requests.map(nameOf)).size).toBe(2);
    expect(await stored()).toEqual([]);
  });

  it("keeps a punch out saved while an older one is being confirmed", async () => {
    const next = { ...saved, occurred_at: "2026-12-14T13:00:00.000Z" };
    await savePunchOut(saved);
    http.defaults.adapter = async (config) => {
      await savePunchOut(next);
      return { status: 200, data: answer(config), statusText: "OK", headers: {}, config };
    };
    await expect(sendPendingPunch("5")).resolves.toBe(true);
    expect(await stored()).toEqual([next]);
  });

  it("deletes the selfie only once the punch out is confirmed", async () => {
    await savePunchOut({ ...saved, photo: "file:///cache/me.jpg" });
    server([200, "<html></html>"], [200, confirmed()]);
    await sendPendingPunch("5");
    expect(FileSystem.deleteAsync).not.toHaveBeenCalled();
    await sendPendingPunch("5");
    expect(FileSystem.deleteAsync).toHaveBeenCalledTimes(1);
  });

  it("holds automatic route uploads back while it is unconfirmed", async () => {
    const made = new Date(Date.now() - 60 * 1000).toISOString();
    await savePunchOut({ ...saved, occurred_at: made });
    server([200, "<html></html>"]);
    await sendPendingPunch("5");
    requests = [];
    await AsyncStorage.setItem("bims.route.session",
      JSON.stringify({ user: "5", since: Date.now() - 60 * 60 * 1000, autoSync: true }));
    await addToQueue([{
      user: "5", recorded_at: made, latitude: 26.4, longitude: 82.5, accuracy_m: 9, speed_kmh: 0,
      battery_pct: 60, is_mock: false,
    }]);
    await runAutoSync();
    expect(requests).toHaveLength(0);
    expect(await waitingFor("5")).toHaveLength(1);
  });
});

describe("one the server refused", () => {
  const entry = { ...saved, photo: "file:///docs/me.jpg", reason: "No shift was running." };
  beforeEach(async () => {
    await AsyncStorage.setItem(REFUSED, JSON.stringify([entry, { ...entry, user: "6" }]));
    await loadRefused("5");
  });
  const mine = async () => (await stored(REFUSED)).filter((p: PendingPunch) => p.user === "5");

  it("is shown to its own person only", () => {
    expect(useRefusedPunches.getState().refused).toEqual([entry]);
  });

  it("can be asked for again, under a new name, and goes once confirmed", async () => {
    await expect(retryRefused(entry)).resolves.toMatchObject({ state: "confirmed" });
    expect(nameOf(requests[0])).toMatch(new RegExp(`^${punchRef(entry)}-\\d+$`));
    expect(fields(requests[0]).occurred_at).toBe(entry.occurred_at);
    expect(fields(requests[0]).reason).toBeUndefined();
    expect(await mine()).toEqual([]);
    expect(await stored(REFUSED)).toHaveLength(1); // the other person's
    expect(useRefusedPunches.getState().refused).toEqual([]);
    expect(FileSystem.deleteAsync).toHaveBeenCalledTimes(1);
  });

  it("stays, with the new reason, when refused again", async () => {
    server([400, rejected("Too old.")]);
    await expect(retryRefused(entry)).resolves.toMatchObject({ state: "refused" });
    expect(await mine()).toEqual([{ ...entry, reason: "Too old." }]);
    expect(FileSystem.deleteAsync).not.toHaveBeenCalled();
  });

  it("stays, and holds nothing up, when the answer is uncertain", async () => {
    server([200, "<html></html>"]);
    await expect(retryRefused(entry)).resolves.toMatchObject({ state: "kept" });
    expect(await mine()).toEqual([entry]);
    await expect(punchOutWaiting("5")).resolves.toBe(false);
    expect(usePendingPunch.getState().pending).toBeNull();
  });

  it("is never sent again when it was refused for its place", async () => {
    await savePunchOut(saved);
    server([400, rejected("You are too far from the office.", { place_refused: true })]);
    await sendPendingPunch("5");
    const held = useRefusedPunches.getState().refused.find((p) => p.occurred_at === saved.occurred_at
      && p.final)!;
    requests = [];
    server([200, confirmed()]);
    await expect(retryRefused(held)).resolves.toMatchObject({ state: "refused", final: true });
    expect(requests).toHaveLength(0);
  });

  it("is deleted only when the person removes it", async () => {
    await removeRefused(entry);
    expect(await mine()).toEqual([]);
    expect(requests).toHaveLength(0);
    expect(FileSystem.deleteAsync).toHaveBeenCalledTimes(1);
  });
});

describe("the time in the confirmation", () => {
  const reply = (check_out_at: string) => ({
    status: 200,
    data: { success: true, data: {
      message: "Checked out.", user: "5", attendance_id: 8, punch_ref: "ref", check_out_at,
    } },
  });

  it.each([
    ["India", "2026-12-14T17:00:40.123456+05:30"],
    ["UTC", "2026-12-14T11:30:40+00:00"],
    ["UTC written Z", "2026-12-14T11:30:40Z"],
    ["a zone behind, on summer time", "2026-07-14T07:30:40-04:00"],
    ["the next day where the server is", "2026-12-15T00:05:00+05:30"],
    ["earlier than the tap, from a phone clock running fast", "2026-12-14T16:56:00+05:30"],
  ])("%s", (_name, at) => {
    expect(confirmsPunchOut(reply(at), "5", "ref")).toBe(true);
  });

  it("does not depend on the phone's own time zone", async () => {
    const zone = process.env.TZ;
    process.env.TZ = "America/New_York";
    try {
      await savePunchOut(saved);
      await expect(sendPendingPunch("5")).resolves.toBe(false);
      expect(fields(requests[0]).occurred_at).toBe("2026-12-14T11:30:40.000Z");
    } finally {
      process.env.TZ = zone;
    }
  });
});
