import { notificationNeed } from "./notificationGate";

const perm = (over: Partial<{ granted: boolean; status: string; canAskAgain: boolean }> = {}) => ({
  granted: false, status: "undetermined", canAskAgain: true, ...over,
});

describe("when the phone is told its alerts are off", () => {
  it("says nothing once notifications are allowed", () => {
    expect(notificationNeed(perm({ granted: true, status: "granted" }))).toBe("ok");
  });

  it("offers the OS dialog while it will still be shown", () => {
    expect(notificationNeed(perm())).toBe("ask");
    expect(notificationNeed(perm({ status: "denied", canAskAgain: true }))).toBe("ask");
  });

  it("sends the person to the app's settings once the OS will not ask again", () => {
    expect(notificationNeed(perm({ status: "denied", canAskAgain: false }))).toBe("settings");
  });
});
