import { MyAttendance } from "@/api/myAttendance";

import { formatDuration, workedSeconds } from "./duration";

const day = (check_in_at: string | null, check_out_at: string | null, now: string | null) =>
  ({ now, today: { check_in_at, check_out_at } }) as unknown as MyAttendance;

const IN = "2026-12-13T10:14:23.000000+00:00";

it("counts an open shift on the server's clock, whatever the phone's says", () => {
  const data = day(IN, null, "2026-12-13T18:09:35+00:00");
  const phoneClock = 5_000; // nowhere near the real time
  expect(workedSeconds(data, phoneClock, phoneClock)).toBe(7 * 3600 + 55 * 60 + 12);
  expect(workedSeconds(data, phoneClock, phoneClock + 3_000)).toBe(7 * 3600 + 55 * 60 + 15);
});

it("stops at punch out", () => {
  const data = day(IN, "2026-12-13T11:15:24+00:00", "2026-12-13T18:00:00+00:00");
  expect(workedSeconds(data, 0, 999_999)).toBe(3600 + 61);
});

it("leaves breaks out, by the server's total", () => {
  const open = day(IN, null, "2026-12-13T18:00:00+00:00");
  open.today.worked_seconds = 600;
  expect(workedSeconds(open, 1_000, 6_000)).toBe(605);

  const shut = day(IN, "2026-12-13T17:00:00+00:00", "2026-12-13T18:00:00+00:00");
  shut.today.worked_seconds = 600;
  expect(workedSeconds(shut, 1_000, 6_000)).toBe(600);
});

it("leaves an older server's hours alone", () => {
  expect(workedSeconds(day(null, null, "2026-12-13T18:00:00+00:00"), 0, 0)).toBeNull();
  expect(workedSeconds(day(IN, null, null), 0, 0)).toBeNull();
});

it("writes hours, minutes and seconds", () => {
  expect(formatDuration(0)).toBe("00h 00m 00s");
  expect(formatDuration(7 * 3600 + 55 * 60 + 9)).toBe("07h 55m 09s");
});
