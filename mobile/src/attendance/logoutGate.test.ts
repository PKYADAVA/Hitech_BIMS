import { fetchMyAttendance, MyAttendance } from "@/api/myAttendance";

import { askToPunchOut, stillPunchedIn } from "./logoutGate";

jest.mock("@/api/myAttendance", () => ({ fetchMyAttendance: jest.fn() }));
jest.mock("@/api/permissions", () => ({ RESOURCE_TABS: {} }));
jest.mock("@/store/authStore", () => ({}));
jest.mock("@/store/permissionsStore", () => ({}));
jest.mock("@/ui/confirm", () => ({ confirm: jest.fn() }));

const server = fetchMyAttendance as jest.Mock;
const day = (date: string, can_check_out: boolean) =>
  ({ date, can_check_out, no_employee: false }) as MyAttendance;
const IN = day("2026-12-14", true);
const OUT = day("2026-12-14", false);

beforeEach(() => {
  jest.useFakeTimers({ now: new Date(2026, 11, 14, 11, 0) });
  server.mockReset();
});
afterEach(() => jest.useRealTimers());

it("goes by the server when it answers", async () => {
  server.mockResolvedValueOnce(IN);
  await expect(stillPunchedIn(OUT)).resolves.toBe(true);
  server.mockResolvedValueOnce(OUT);
  await expect(stillPunchedIn(IN)).resolves.toBe(false);
});

it("goes by the saved answer with no signal", async () => {
  server.mockRejectedValue(new Error("offline"));
  await expect(stillPunchedIn(IN)).resolves.toBe(true);
  await expect(stillPunchedIn(OUT)).resolves.toBe(false);
  await expect(stillPunchedIn(undefined)).resolves.toBe(false);
});

it("does not wait long on a slow server", async () => {
  server.mockReturnValue(new Promise(() => {}));
  const answer = stillPunchedIn(IN);
  await jest.advanceTimersByTimeAsync(4000);
  await expect(answer).resolves.toBe(true);
});

it("does not count yesterday's open shift", async () => {
  server.mockRejectedValue(new Error("offline"));
  await expect(stillPunchedIn(day("2026-12-13", true))).resolves.toBe(false);
});

it("opens My Attendance only when the person chooses to", async () => {
  const { confirm } = jest.requireMock("@/ui/confirm");
  const open = jest.fn();
  confirm.mockResolvedValueOnce(false);
  await askToPunchOut(open);
  expect(open).not.toHaveBeenCalled();
  confirm.mockResolvedValueOnce(true);
  await askToPunchOut(open);
  expect(open).toHaveBeenCalledTimes(1);
});
