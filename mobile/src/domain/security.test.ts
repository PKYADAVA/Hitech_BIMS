import { RuleRow } from "@/api/security";

import { deviceActions, ruleProblem, ruleSummary } from "./security";

const ALL = ["devices.approve", "devices.block", "devices.trust", "devices.revoke"];
const names = (...args: Parameters<typeof deviceActions>) => deviceActions(...args).map((a) => a.action);

describe("what is offered on a device", () => {
  it("follows the status", () => {
    expect(names("pending", false, ALL)).toEqual(["approve", "reject"]);
    expect(names("approved", false, ALL)).toEqual(["trust", "block", "revoke"]);
    expect(names("approved", true, ALL)).toEqual(["untrust", "block", "revoke"]);
    expect(names("blocked", false, ALL)).toEqual(["approve", "revoke"]);
    expect(names("revoked", false, ALL)).toEqual(["approve", "block"]);
  });

  it("does not offer to shut out the phone in your hand", () => {
    expect(deviceActions("approved", false, ALL, true).map((a) => a.action)).toEqual(["trust"]);
  });

  it("offers only what the person holds", () => {
    expect(names("approved", false, [])).toEqual([]);
    expect(names("approved", false, ["devices.block"])).toEqual(["block"]);
    expect(names("", false, ALL)).toEqual([]);
  });
});

describe("a sign-in rule", () => {
  const rule: RuleRow = {
    user_id: 1, username: "asha", employee: "", has_rule: true, lock_to_one_phone: false,
    locked_device_id: null, locked_device: "", app_only: false, web_only: false, max_devices: null,
    default_max_devices: 0, require_approval: false, is_enabled: true, phones: [], protected: false,
  };

  it("reads as one line", () => {
    expect(ruleSummary(rule)).toBe("No limits");
    expect(ruleSummary({ ...rule, lock_to_one_phone: true, app_only: true, max_devices: 1 }))
      .toBe("Locked to the next phone to sign in · App only · Up to 1 phone");
    expect(ruleSummary({ ...rule, default_max_devices: 2 })).toBe("Up to 2 phones");
    expect(ruleSummary({ ...rule, default_max_devices: 2, max_devices: 0 })).toBe("No limits");
  });

  it("is checked before it is sent", () => {
    expect(ruleProblem(true, true, "")).toContain("not both");
    expect(ruleProblem(true, false, "abc")).toContain("0 to 50");
    expect(ruleProblem(false, false, "51")).toContain("0 to 50");
    expect(ruleProblem(false, true, "2")).toBe("");
    expect(ruleProblem(false, false, "")).toBe("");
  });
});
