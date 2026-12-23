/**
 * Home card while a Punch Out is saved on the phone and the server has not confirmed it.
 * Online it must not tell the person to find a connection they already have; offline it keeps
 * saying so; and the waiting time is written the way the server writes a confirmed one.
 */
import { createElement } from "react";

import { clockTime, withPendingPunch } from "@/attendance/pendingPunch";
import { useAttendance, useOnline, waitingLine } from "@/attendance/useAttendance";

import { AttendanceCard } from "./AttendanceCard";

jest.mock("@/api/myAttendance", () => ({ postPunch: jest.fn() }));
jest.mock("@/query/queryClient", () => ({ queryClient: { invalidateQueries: jest.fn() } }));
jest.mock("@/ui/confirm", () => ({ notify: jest.fn(), confirm: jest.fn() }));
jest.mock("expo-file-system/legacy", () => ({
  documentDirectory: "file:///docs/", copyAsync: jest.fn(), deleteAsync: jest.fn(async () => {}),
}));
jest.mock("@react-navigation/native", () => ({ useFocusEffect: jest.fn() }));
jest.mock("@/store/authStore", () => ({
  useAuthStore: (pick: (s: object) => unknown) => pick({ user: { id: 5 } }),
}));
jest.mock("@/attendance/useAttendance", () => ({
  ...jest.requireActual("@/attendance/useAttendance"),
  useAttendance: jest.fn(),
  useOnline: jest.fn(),
}));
jest.mock("@/attendance/usePunch", () => ({
  PUNCH_IN_COLOUR: "#1abc9c",
  PUNCH_NAMES: { check_in: "Punch In", check_out: "Punch Out" },
  punchWords: (text: string) => text,
  usePunch: () => ({ busy: "", record: jest.fn() }),
}));
jest.mock("@/attendance/WorkedTime", () => ({ WorkedTime: () => null }));
jest.mock("@/components/StillWorkingNotice", () => ({ StillWorkingNotice: () => null }));
jest.mock("@/tracking/routeRecording", () => ({
  useRouteStore: (pick: (s: object) => unknown) => pick({ state: "off" }),
}));

const { act, create } = require("react-test-renderer") as {
  act: (work: () => unknown) => Promise<void>;
  create: (element: unknown) => { toJSON: () => unknown; unmount: () => void };
};

const ONLINE_WAITING = "Waiting for the server to confirm. Open My Attendance and pull down to try again.";
const OFFLINE_WAITING = "Waiting to send: connect to the internet";

/** A day with the Punch Out already applied, as the screen gets it from withPendingPunch. */
const day = (checkOut: string) => ({
  no_employee: false, date: "2026-12-22", blocked: "", shift: "",
  can_check_in: false, can_check_out: false,
  today: { check_in: "12:15 PM", check_out: checkOut, status: "present", late: false, pending: false },
});

let card: ReturnType<typeof create>;
const draw = async (options: { online: boolean; waiting: boolean; checkOut: string }) => {
  (useOnline as jest.Mock).mockReturnValue(options.online);
  (useAttendance as jest.Mock).mockReturnValue({
    query: { refetch: jest.fn(), dataUpdatedAt: 0 }, data: day(options.checkOut), waiting: options.waiting,
  });
  await act(() => { card = create(createElement(AttendanceCard, { onOpen: jest.fn() })); });
  return JSON.stringify(card.toJSON());
};

afterEach(() => act(() => card.unmount()));

describe("Home card", () => {
  it("online with a Punch Out waiting: says the server has not confirmed it, not to connect", async () => {
    const text = await draw({ online: true, waiting: true, checkOut: "08:40 PM" });
    expect(text).toContain(ONLINE_WAITING);
    expect(text).not.toContain("connect to the internet");
  });

  it("offline with a Punch Out waiting: keeps the existing guidance", async () => {
    const text = await draw({ online: false, waiting: true, checkOut: "08:40 PM" });
    expect(text).toContain(OFFLINE_WAITING);
    expect(text).not.toContain("pull down to try again");
  });

  it("a confirmed Punch Out says it is done, with neither waiting line", async () => {
    const text = await draw({ online: true, waiting: false, checkOut: "08:40 PM" });
    expect(text).toContain("Punched out at 08:40 PM");
    expect(text).not.toContain(ONLINE_WAITING);
    expect(text).not.toContain(OFFLINE_WAITING);
  });

  it("a waiting Punch Out is never worded as already punched out", async () => {
    for (const online of [true, false]) {
      const text = await draw({ online, waiting: true, checkOut: "08:40 PM" });
      expect(text).not.toContain("Punched out at");
      await act(() => card.unmount());
    }
  });
});

describe("waiting line", () => {
  it("is chosen by whether the phone is online", () => {
    expect(waitingLine(true)).toBe(ONLINE_WAITING);
    expect(waitingLine(false)).toBe(OFFLINE_WAITING);
  });
});

describe("waiting Punch Out time", () => {
  const at = (hour: number, minute: number) => new Date(2026, 11, 22, hour, minute).toISOString();

  it("is written in 12 hours with AM or PM, as the server writes it", () => {
    expect(clockTime(at(20, 40))).toBe("08:40 PM");
    expect(clockTime(at(9, 5))).toBe("09:05 AM");
    expect(clockTime(at(12, 0))).toBe("12:00 PM");
    expect(clockTime(at(0, 7))).toBe("12:07 AM");
    expect(clockTime(at(23, 59))).toBe("11:59 PM");
  });

  it("is what the day shows for a Punch Out the server has not heard", () => {
    const data = {
      can_check_in: false, can_check_out: true, now: at(20, 0),
      today: { worked_seconds: 100, check_out: "" },
    } as never;
    const shown = withPendingPunch(data, {
      user: "5", occurred_at: at(20, 40), latitude: "1", longitude: "2", attendance_type: "regular", remarks: "",
    }, "5")!;
    expect(shown.today.check_out).toBe("08:40 PM");
  });
});
