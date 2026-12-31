/**
 * The Punch Out button with a signal: kept on the phone first, and finished only
 * on the server's confirmation. The real hook and HTTP client, a pretend server.
 */
import AsyncStorage from "@react-native-async-storage/async-storage";
import axios, { AxiosError, InternalAxiosRequestConfig } from "axios";
import { createElement } from "react";

import { tokenStore } from "@/api/tokenStore";
import { MyAttendance, PunchEvent } from "@/api/myAttendance";
import { stopRouteRecording } from "@/tracking/routeRecording";
import { notify } from "@/ui/confirm";

import {
  punchOutNow, retryRefused, sendPendingPunch, usePendingPunch, useRefusedPunches,
} from "./pendingPunch";
import { usePunch } from "./usePunch";

jest.unmock("@/api/client");
jest.mock("@/monitoring", () => ({ reportApiFailure: jest.fn(), reportSlowRequest: jest.fn() }));
jest.mock("@/query/queryClient", () => ({ queryClient: { invalidateQueries: jest.fn() } }));
jest.mock("@/ui/confirm", () => ({ confirm: jest.fn(async () => true), notify: jest.fn() }));
jest.mock("@/capture", () => ({
  appendImage: jest.fn(),
  LocationUnavailableError: class extends Error {},
  requireLocation: jest.fn(async () => ({ latitude: "26.4", longitude: "82.5" })),
}));
jest.mock("@/attendance/selfie", () => ({ selfieMode: () => "off", takeSelfie: jest.fn() }));
jest.mock("@/store/authStore", () => ({
  useAuthStore: (pick: (s: object) => unknown) => pick({ user: { id: 5 } }),
}));
jest.mock("@/tracking/routeRecording", () => ({
  allowRouteRecording: jest.fn(), offerAlwaysAllow: jest.fn(), offerBatteryUnrestricted: jest.fn(), refreshRouteRecording: jest.fn(),
  stopRouteRecording: jest.fn(async () => {}), useRouteStore: { getState: () => ({ state: "off" }) },
}));
jest.mock("expo-file-system/legacy", () => ({
  documentDirectory: "file:///docs/", copyAsync: jest.fn(), deleteAsync: jest.fn(async () => {}),
}));

const { act, create } = require("react-test-renderer") as {
  act: (work: () => unknown) => Promise<void>;
  create: (element: unknown) => unknown;
};
const { http } = jest.requireActual<typeof import("@/api/client")>("@/api/client");

const stored = async (): Promise<{ occurred_at: string }[]> => {
  const value = JSON.parse((await AsyncStorage.getItem("bims.punch.pending")) ?? "[]");
  return Array.isArray(value) ? value : [value];
};
const fields = (config: InternalAxiosRequestConfig) => {
  const form = config.data as unknown as { _parts?: [string, unknown][]; entries?: () => Iterable<[string, unknown]> };
  return Object.fromEntries(form._parts ?? Array.from(form.entries!()));
};
const nameOf = (config: InternalAxiosRequestConfig) => config.headers["Idempotency-Key"] as string | undefined;

/** As the server does it: one record per request name, repeated from memory. */
let records: Map<string, object>;
let requests: InternalAxiosRequestConfig[];
function perform(config: InternalAxiosRequestConfig) {
  const name = nameOf(config) ?? `unnamed-${requests.length}`;
  const replayed = records.has(name);
  if (!replayed) {
    records.set(name, {
      success: true, error: null, meta: {},
      data: {
        message: "Checked out.", time: "05:00 PM", date: "21 Dec 2026", user: "5", employee_id: 3,
        attendance_id: records.size + 1, check_out_at: "2026-12-21T17:00:00+05:30",
        punch_ref: nameOf(config) ?? "",
      },
    });
  }
  const headers: Record<string, string> = replayed ? { "idempotent-replay": "true" } : {};
  return { status: 200, data: records.get(name), statusText: "OK", headers, config };
}
const online = () => {
  http.defaults.adapter = async (config) => {
    requests.push(config);
    return perform(config);
  };
};
function replies(status: number, data: unknown) {
  http.defaults.adapter = async (config) => {
    requests.push(config);
    const response = { status, data, statusText: "", headers: {}, config };
    if (status >= 400) throw new AxiosError("failed", "ERR_BAD_RESPONSE", config, {}, response);
    return response;
  };
}
/** The request arrives and is done; the reply never gets back. */
const replyLost = (code: string, text: string) => {
  http.defaults.adapter = async (config) => {
    requests.push(config);
    perform(config);
    throw new AxiosError(text, code, config, {});
  };
};

const reload = jest.fn(async () => {});
let hook: ReturnType<typeof usePunch>;
function Probe() {
  hook = usePunch({ can_check_out: true } as unknown as MyAttendance, reload);
  return null;
}
const press = async (event: PunchEvent = "check_out") => {
  await act(() => hook.record(event, { attendance_type: "regular", remarks: "Done" }));
};
const notRecorded = () => (notify as jest.Mock).mock.calls.filter(([title]) => title === "Not recorded");

beforeEach(async () => {
  jest.clearAllMocks();
  await AsyncStorage.clear();
  usePendingPunch.setState({ pending: null });
  requests = [];
  records = new Map();
  jest.spyOn(tokenStore, "getAccess").mockReturnValue("access");
  jest.spyOn(tokenStore, "getRefresh").mockReturnValue(null);
  online();
  await act(() => { create(createElement(Probe)); });
});

it("is written to the phone before it is sent, and finished on the confirmation", async () => {
  let onPhone: unknown[] = [];
  http.defaults.adapter = async (config) => {
    requests.push(config);
    onPhone = await stored();
    return perform(config);
  };
  await press();
  expect(onPhone).toHaveLength(1);
  expect(await stored()).toEqual([]);
  expect(usePendingPunch.getState().pending).toBeNull();
  expect(stopRouteRecording).toHaveBeenCalled();
  expect(notify).toHaveBeenCalledWith("Punched out.", "21 Dec 2026 05:00 PM");
  // Online: the server stamps the time and applies its rules for a punch made on the spot.
  expect(fields(requests[0])).toEqual({
    latitude: "26.4", longitude: "82.5", attendance_type: "regular", remarks: "Done",
  });
  expect(nameOf(requests[0])).toMatch(/^punch-out-5-\d+$/);
});

it.each([
  ["a Wi-Fi sign-in page", 200, "<!DOCTYPE html><title>Login</title>"],
  ["unexpected JSON", 200, { ok: true }],
  ["a malformed success", 200, { success: true, data: { message: "Checked out." } }],
  ["a server error", 500, "<h1>Server Error</h1>"],
  ["a refused access", 403, { success: false, error: { code: "permission_denied", message: "No.", fields: {} } }],
])("is kept, not reported as done, on %s", async (_name, status, body) => {
  replies(status, body);
  await press();
  expect(await stored()).toHaveLength(1);
  expect(usePendingPunch.getState().pending).not.toBeNull();
  expect(notify).toHaveBeenCalledTimes(1);
  expect(notify).toHaveBeenCalledWith("Punch Out saved",
    "The server has not confirmed it. It is kept on this phone and will be sent again.");
  expect(stopRouteRecording).toHaveBeenCalled();
});

it.each([
  ["times out", "ECONNABORTED", "timeout of 20000ms exceeded"],
  ["loses the reply", "ERR_NETWORK", "Network Error"],
])("adds no second record when the server took it but the request %s", async (_name, code, text) => {
  replyLost(code, text);
  await press();
  const [kept] = await stored();
  expect(notify).toHaveBeenCalledWith("Punch Out saved", expect.stringContaining("No internet"));
  online();
  await expect(sendPendingPunch("5")).resolves.toBe(false);
  expect(records.size).toBe(1);
  expect(nameOf(requests[1])).toBe(nameOf(requests[0]));
  expect(fields(requests[1]).occurred_at).toBe(kept.occurred_at);
  expect(await stored()).toEqual([]);
});

it("is kept when the sign-in cannot be renewed", async () => {
  jest.spyOn(tokenStore, "getRefresh").mockReturnValue("refresh");
  jest.spyOn(tokenStore, "clear").mockResolvedValue();
  jest.spyOn(axios, "post").mockRejectedValue(new AxiosError("Network Error", "ERR_NETWORK"));
  replies(401, { success: false, error: { code: "not_authenticated", message: "expired", fields: {} } });
  await press();
  expect(await stored()).toHaveLength(1);
});

/** Our server's refusal, naming the request it refuses. */
const refuses = (message: string, extra: object = {}) => async (config: InternalAxiosRequestConfig) => {
  requests.push(config);
  const data = { success: false, data: null, meta: {}, error: {
    code: "validation_error", message, fields: {}, user: "5", punch_ref: nameOf(config), ...extra,
  } };
  throw new AxiosError("failed", "ERR_BAD_RESPONSE", config, {},
    { status: 400, data, statusText: "", headers: {}, config });
};

it("is not kept when the server refuses it to the person's face, and recording goes on", async () => {
  http.defaults.adapter = refuses("You have not checked in.");
  await press();
  expect(await stored()).toEqual([]);
  expect(usePendingPunch.getState().pending).toBeNull();
  expect(notRecorded()).toEqual([["Not recorded", "You have not punched in."]]);
  expect(stopRouteRecording).not.toHaveBeenCalled();
});

it("is asked for once when the screen refreshes while it is being sent", async () => {
  let release!: () => void;
  const held = new Promise<void>((resolve) => { release = resolve; });
  http.defaults.adapter = async (config) => {
    requests.push(config);
    await held;
    return { status: 200, data: "<html></html>", statusText: "OK", headers: {}, config };
  };
  let waiting!: Promise<boolean>;
  await act(async () => {
    const pressed = hook.record("check_out", { attendance_type: "regular", remarks: "" });
    while (!requests.length) await new Promise((resolve) => setTimeout(resolve, 1));
    waiting = sendPendingPunch("5");
    release();
    await pressed;
  });
  await expect(waiting).resolves.toBe(true);
  expect(requests).toHaveLength(1);
});

it("keeps an earlier unsent one beside it", async () => {
  replies(200, "<html></html>");
  await press();
  const [first] = await stored();
  await new Promise((resolve) => setTimeout(resolve, 5));
  await act(() => { create(createElement(Probe)); });
  await press();
  const both = await stored();
  expect(both).toHaveLength(2);
  expect(both[0]).toEqual(first);
});

it("is a new request for the next shift", async () => {
  await press();
  await new Promise((resolve) => setTimeout(resolve, 5));
  await act(() => { create(createElement(Probe)); });
  await press();
  expect(records.size).toBe(2);
  expect(nameOf(requests[1])).not.toBe(nameOf(requests[0]));
});

it("leaves Punch In as it was: sent once, unnamed, never kept", async () => {
  replies(200, { success: true, data: { message: "Checked in.", time: "09:00 AM", date: "21 Dec 2026" } });
  await press("check_in");
  expect(nameOf(requests[0])).toBeUndefined();
  expect(await stored()).toEqual([]);
  expect(notify).toHaveBeenCalledWith("Punched in.", "21 Dec 2026 09:00 AM");
});

it("still goes through when the selfie cannot be copied", async () => {
  const { copyAsync } = require("expo-file-system/legacy") as { copyAsync: jest.Mock };
  copyAsync.mockRejectedValueOnce(new Error("disk full"));
  replies(200, "<html></html>");
  await punchOutNow({
    user: "5", occurred_at: new Date().toISOString(), latitude: "26.4", longitude: "82.5",
    attendance_type: "regular", remarks: "", photo: "file:///cache/me.jpg",
  });
  const [kept] = await stored() as { photo?: string }[];
  expect(kept.photo).toBe("file:///cache/me.jpg");
  expect(requests).toHaveLength(1);
});

it("is kept on a 400 that does not name the request", async () => {
  replies(400, { success: false, data: null, error: { code: "validation_error", message: "No.", fields: {} } });
  await press();
  expect(await stored()).toHaveLength(1);
  expect(notRecorded()).toEqual([]);
});

it("cannot get round the punch place rule when the refusal is lost on the way back", async () => {
  replies(500, "");
  const refusing = refuses("You are too far from the office.", { place_refused: true });
  let answered: Parameters<typeof refusing>[0] | null = null;
  http.defaults.adapter = async (config) => {
    requests.push(config);
    answered = config;
    throw new AxiosError("Network Error", "ERR_NETWORK", config, {});
  };
  await press();
  expect(answered).not.toBeNull();
  // The server repeats its refusal to the same name.
  http.defaults.adapter = refusing;
  await expect(sendPendingPunch("5")).resolves.toBe(false);
  expect(nameOf(requests[requests.length - 1])).toBe(nameOf(requests[0]));
  const [held] = useRefusedPunches.getState().refused;
  expect(held.final).toBe(true);
  online();
  const sent = requests.length;
  await expect(retryRefused(held)).resolves.toMatchObject({ state: "refused" });
  expect(requests).toHaveLength(sent);
  expect(records.size).toBe(0);
});

it("asks about the battery after a Punch In, once and for anyone, but not after a Punch Out", async () => {
  const { offerBatteryUnrestricted } = jest.requireMock("@/tracking/routeRecording");
  await press("check_out");
  expect(offerBatteryUnrestricted).not.toHaveBeenCalled();
  await press("check_in");
  expect(offerBatteryUnrestricted).toHaveBeenCalledTimes(1);
});
