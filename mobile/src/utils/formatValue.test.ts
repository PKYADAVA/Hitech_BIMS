import { formatValue } from "./format";

describe("formatValue timestamps", () => {
  it("words a hub's last_seen and a sensor's last_update, not the raw ISO string", () => {
    for (const key of ["last_seen", "last_update", "last_alarm_at"]) {
      const out = formatValue(key, "2026-07-14T17:48:34.003401+05:30");
      expect(out).toContain("Jul");
      expect(out).not.toContain("T17:48");
    }
  });

  it("leaves an empty value as a dash", () => {
    expect(formatValue("last_seen", null)).toBe("—");
  });
});
