import { MyAttendance } from "@/api/myAttendance";

import { askToPunchIn, needsPunchIn } from "./tripGate";

jest.mock("@/api/myAttendance", () => ({}));
jest.mock("@/api/permissions", () => ({ RESOURCE_TABS: {} }));
jest.mock("@/store/authStore", () => ({}));
jest.mock("@/store/permissionsStore", () => ({}));
jest.mock("@/ui/confirm", () => ({ confirm: jest.fn() }));

const NOW = new Date(2026, 11, 14, 9, 30);
const day = (date: string, can_check_out: boolean, no_employee = false) =>
  ({ date, can_check_out, no_employee }) as MyAttendance;

it("opens My Attendance only when the person chooses to", async () => {
  const { confirm } = jest.requireMock("@/ui/confirm");
  const open = jest.fn();
  confirm.mockResolvedValueOnce(false);
  await askToPunchIn(open);
  expect(open).not.toHaveBeenCalled();
  confirm.mockResolvedValueOnce(true);
  await askToPunchIn(open);
  expect(open).toHaveBeenCalledTimes(1);
});

it("asks for a punch in until a shift is open today", () => {
  expect(needsPunchIn(day("2026-12-14", false), NOW)).toBe(true);
  expect(needsPunchIn(day("2026-12-14", true), NOW)).toBe(false);
});

it("does not count yesterday's open shift", () => {
  expect(needsPunchIn(day("2026-12-13", true), NOW)).toBe(true);
});

it("counts a night shift still running after midnight", () => {
  const night = { ...day("2026-12-13", true), today: { check_in_at: new Date(2026, 11, 13, 22, 30).toISOString() } };
  expect(needsPunchIn(night as MyAttendance, NOW)).toBe(false);
  expect(needsPunchIn(night as MyAttendance, new Date(2026, 11, 14, 15, 0))).toBe(true); // past 16 hours
});

it("leaves it to the server when nothing is known", () => {
  expect(needsPunchIn(undefined, NOW)).toBe(false);
  expect(needsPunchIn(day("2026-12-14", false, true), NOW)).toBe(false);
});
