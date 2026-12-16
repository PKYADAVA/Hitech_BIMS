import { punchGateOn } from "./punchGate";

describe("punchGateOn", () => {
  it("holds the app until Punch In", () => {
    expect(punchGateOn({ punch_required: true }, true)).toBe(true);
  });

  it("leaves it open without signal, where nobody can punch in", () => {
    expect(punchGateOn({ punch_required: true }, false)).toBe(false);
  });

  it("leaves it open once punched in, or with an older server or no answer", () => {
    expect(punchGateOn({ punch_required: false }, true)).toBe(false);
    expect(punchGateOn({}, true)).toBe(false);
    expect(punchGateOn(undefined, true)).toBe(false);
  });
});
