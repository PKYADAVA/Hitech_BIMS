import { LOCATION_COPY, locationNeed } from "./locationGate";

const perm = (over: Partial<{
  granted: boolean; status: string; canAskAgain: boolean; android: { accuracy?: string };
}> = {}) => ({
  granted: false, status: "undetermined", canAskAgain: true, ...over,
});

describe("what blocks the app when location is required", () => {
  it("lets a user through only when it is allowed and switched on", () => {
    expect(locationNeed(perm({ granted: true, status: "granted" }), true)).toBe("ok");
  });

  it("asks when the OS has not been asked yet, or will still ask", () => {
    expect(locationNeed(perm(), true)).toBe("ask");
    expect(locationNeed(perm({ status: "denied", canAskAgain: true }), true)).toBe("ask");
  });

  it("sends the user to the app's settings once the OS will not ask again", () => {
    expect(locationNeed(perm({ status: "denied", canAskAgain: false }), true)).toBe("settings");
  });

  it("asks for Precise when only Approximate was allowed", () => {
    const coarse = perm({ granted: true, status: "granted", android: { accuracy: "coarse" } });
    expect(locationNeed(coarse, true)).toBe("precise");
    expect(locationNeed(perm({ granted: true, status: "granted", android: { accuracy: "fine" } }), true)).toBe("ok");
  });

  it("says the phone's switch is off even when the app is allowed", () => {
    expect(locationNeed(perm({ granted: true, status: "granted" }), false)).toBe("services");
  });

  it("puts the permission first when both are wrong", () => {
    expect(locationNeed(perm({ status: "denied", canAskAgain: false }), false)).toBe("settings");
  });

  it("has words and a button for every way of being blocked", () => {
    for (const need of ["ask", "settings", "precise", "services"] as const) {
      expect(LOCATION_COPY[need].body.length).toBeGreaterThan(20);
      expect(LOCATION_COPY[need].button.length).toBeGreaterThan(3);
    }
  });
});
