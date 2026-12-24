import { removeDraft } from "./liftingDraft";
import { discardStepsOfChallan, forgetGoneLifting, isStepOfChallan } from "./liftingQueue";
import { deleteEntry, listEntries } from "./queue";

jest.mock("./liftingDraft", () => ({ removeDraft: jest.fn(async () => undefined) }));
jest.mock("./queue", () => ({ listEntries: jest.fn(), deleteEntry: jest.fn(async () => undefined) }));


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

describe("clearing what the phone holds for a deleted lifting", () => {
  const entry = (local_id: string, path: string, sync_status = "pending", payload = {}) =>
    ({ local_id, path, sync_status, payload });

  beforeEach(() => {
    jest.clearAllMocks();
    (listEntries as jest.Mock).mockResolvedValue([
      entry("a", "/broiler/lifting-challans/7/sync-weighments/"),
      entry("b", "/broiler/lifting-challans/7/post/", "failed"),
      entry("c", "/broiler/lifting-photos/", "pending", { challan: 7 }),
      entry("d", "/broiler/lifting-challans/8/post/"),
      entry("e", "/broiler/lifting-challans/7/post/", "synced"),
    ]);
  });

  it("drops only this challan's unsynced steps", async () => {
    expect(await discardStepsOfChallan(7)).toBe(3);
    expect((deleteEntry as jest.Mock).mock.calls.map((c) => c[0]).sort()).toEqual(["a", "b", "c"]);
  });

  it("removes the saved copy as well", async () => {
    await forgetGoneLifting(7, "u-1");
    expect(removeDraft).toHaveBeenCalledWith("u-1");
    expect(deleteEntry).toHaveBeenCalledTimes(3);
  });

  it("copes with a row that only ever came from the server list", async () => {
    await forgetGoneLifting(7, null);
    expect(removeDraft).not.toHaveBeenCalled();
    await forgetGoneLifting(null, "u-2");
    expect(removeDraft).toHaveBeenCalledWith("u-2");
  });
});
