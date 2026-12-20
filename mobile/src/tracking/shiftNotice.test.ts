import { SHIFT_COMPLETED, SHIFT_TITLE, clockText, shiftActiveBody } from "./shiftNotice";

const at = (h: number, m: number) => new Date(2026, 11, 19, h, m).getTime();

describe("shift notification wording", () => {
  it("reads the time the way a person says it", () => {
    expect(clockText(at(9, 5))).toBe("9:05 AM");
    expect(clockText(at(0, 0))).toBe("12:00 AM");
    expect(clockText(at(12, 30))).toBe("12:30 PM");
    expect(clockText(at(17, 45))).toBe("5:45 PM");
  });

  it("states the attendance, with no feed of where anyone is", () => {
    const text = [SHIFT_TITLE, shiftActiveBody(at(9, 12)), SHIFT_COMPLETED.body].join(" ");
    expect(shiftActiveBody(at(9, 12))).toBe("SHIFT ACTIVE · Punched in 9:12 AM · Present");
    expect(text).not.toMatch(/track|gps|location|monitor|movement|route|coordinate|distance/i);
  });
});
