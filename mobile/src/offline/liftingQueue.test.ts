import { isStepOfChallan } from "./liftingQueue";

const step = (path: string, payload: Record<string, unknown> = {}) => ({ path, payload });

describe("isStepOfChallan", () => {
  it("matches the challan's own steps", () => {
    expect(isStepOfChallan(step("/broiler/lifting-challans/7/sync-weighments/"), 7)).toBe(true);
    expect(isStepOfChallan(step("/broiler/lifting-challans/7/"), 7)).toBe(true);
    expect(isStepOfChallan(step("/broiler/lifting-challans/7/post/"), 7)).toBe(true);
  });

  it("does not match another challan, even one whose number starts the same", () => {
    expect(isStepOfChallan(step("/broiler/lifting-challans/70/post/"), 7)).toBe(false);
    expect(isStepOfChallan(step("/broiler/lifting-challans/8/post/"), 7)).toBe(false);
  });

  it("matches a photo filed against it, by its challan field", () => {
    expect(isStepOfChallan(step("/broiler/lifting-photos/", { challan: 7, kind: "vehicle" }), 7)).toBe(true);
    expect(isStepOfChallan(step("/broiler/lifting-photos/", { challan: "7", kind: "vehicle" }), 7)).toBe(true);
    expect(isStepOfChallan(step("/broiler/lifting-photos/", { challan: 8, kind: "vehicle" }), 7)).toBe(false);
    expect(isStepOfChallan(step("/broiler/lifting-photos/", {}), 7)).toBe(false);
  });

  it("ignores every other kind of queued entry", () => {
    expect(isStepOfChallan(step("/broiler/daily-entries/", { challan: 7 }), 7)).toBe(false);
  });
});
