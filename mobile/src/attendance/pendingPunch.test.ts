import AsyncStorage from "@react-native-async-storage/async-storage";

import { MyAttendance, postPunch } from "@/api/myAttendance";
import { notify } from "@/ui/confirm";

import { savePunchOut, sendPendingPunch, usePendingPunch, withPendingPunch } from "./pendingPunch";
import { offlineLine } from "./useAttendance";
import { parseEvents } from "@/tracking/events";

jest.mock("@/api/myAttendance", () => ({ postPunch: jest.fn() }));
jest.mock("@/query/queryClient", () => ({ queryClient: { invalidateQueries: jest.fn() } }));
jest.mock("@/ui/confirm", () => ({ notify: jest.fn() }));
jest.mock("expo-file-system/legacy", () => ({
  documentDirectory: "file:///docs/", copyAsync: jest.fn(), deleteAsync: jest.fn(async () => {}),
}));

const send = postPunch as jest.Mock;
const saved = {
  user: "5", occurred_at: "2026-12-14T11:30:00.000Z", latitude: "26.4", longitude: "82.5",
  attendance_type: "regular", remarks: "", photo: "file:///cache/me.jpg",
};

beforeEach(async () => {
  await AsyncStorage.clear();
  usePendingPunch.setState({ pending: null });
  jest.clearAllMocks();
});

it("keeps the punch out, and the selfie somewhere Android leaves alone", async () => {
  await savePunchOut(saved);
  expect(usePendingPunch.getState().pending?.photo).toBe(`file:///docs/punch-out-selfie-${Date.parse(saved.occurred_at)}.jpg`);
});

it("sends it with the time it was made, then forgets it", async () => {
  await savePunchOut(saved);
  send.mockImplementation(async (_event, _fields, ref) => ({ status: 200, data: { success: true, data: {
    message: "Checked out.", time: "05:00 PM", date: "14 Dec 2026", user: "5", attendance_id: 8,
    check_out_at: "2026-12-14T17:00:00+05:30", punch_ref: ref,
  } } }));
  await expect(sendPendingPunch("5")).resolves.toBe(false);
  expect(send).toHaveBeenCalledWith("check_out", expect.objectContaining({ occurred_at: saved.occurred_at }),
    `punch-out-5-${Date.parse(saved.occurred_at)}`);
  expect(send.mock.calls[0][1].user).toBeUndefined();
  expect(usePendingPunch.getState().pending).toBeNull();
});

it.each([
  [{ message: "Network Error" }],
  [{ status: 401, code: "not_authenticated" }],
  [{ status: 502, code: "network_error" }],
])("keeps it after %j", async (error) => {
  await savePunchOut(saved);
  send.mockRejectedValue(error);
  await expect(sendPendingPunch("5")).resolves.toBe(true);
  expect(usePendingPunch.getState().pending).not.toBeNull();
});

it("sets it aside and says so when the server refuses it", async () => {
  await savePunchOut(saved);
  send.mockImplementation(async (_event, _fields, ref) => {
    throw {
      status: 400, code: "validation_error", message: "No shift was running.",
      body: { user: "5", punch_ref: ref },
    };
  });
  await expect(sendPendingPunch("5")).resolves.toBe(false);
  expect(notify).toHaveBeenCalledWith("Punch Out not accepted", expect.stringContaining("No shift"));
  expect(usePendingPunch.getState().pending).toBeNull();
});

it("is never sent under another login", async () => {
  await savePunchOut(saved);
  await expect(sendPendingPunch("6")).resolves.toBe(false);
  expect(send).not.toHaveBeenCalled();
});

it("shows the day as punched out until the server hears", () => {
  const data = {
    can_check_in: false, can_check_out: true, now: "2026-12-14T11:00:00.000Z",
    today: { worked_seconds: 100, check_out: "" },
  } as unknown as MyAttendance;
  const shown = withPendingPunch(data, saved, "5")!;
  expect([shown.can_check_out, shown.can_check_in]).toEqual([false, false]);
  expect(shown.today.check_out_at).toBe(saved.occurred_at);
  expect(shown.today.worked_seconds).toBe(100 + 30 * 60);
  expect(withPendingPunch(data, saved, "6")).toBe(data);
});

it("says what being offline means only during a shift", () => {
  expect(offlineLine(false, true, true)).toBe("Offline — will sync when you are online");
  expect(offlineLine(false, true, false)).toBe("Offline — Punch Out will be saved on this phone");
  expect(offlineLine(false, false, true)).toBe("");
  expect(offlineLine(true, true, true)).toBe("");
});

it("reads the events the service wrote, skipping what it cannot", () => {
  const text = '{"event":"gps_off","at":1765700000000,"airplane":true}\n{"event":"odd","at":1}\n{"event":"gps_on",';
  expect(parseEvents(text, "5")).toEqual([
    { user: "5", event: "gps_off", recorded_at: new Date(1765700000000).toISOString(), airplane: true },
  ]);
});
