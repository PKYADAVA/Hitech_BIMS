import { agreed, pendingQuestions } from "./confirms";
import { LayerConfirm } from "./types";

const mockConfirm = jest.fn();
jest.mock("@/ui/confirm", () => ({ confirm: (q: unknown) => mockConfirm(q) }));

const about = { "1": "F-01: White, 30 weeks old", "2": "F-02: Brown, 22 weeks old", "3": "F-03: White, 30 weeks old" };
const rules: LayerConfirm[] = [{
  when: "to_flock", unless_same_as: "flock", title: "Mix two flocks?", message: "Their cost goes with them.",
  describe: [{ label: "From", field: "flock", values: about }, { label: "Into", field: "to_flock", values: about }],
}];

describe("what is asked before a save", () => {
  it("asks nothing when the birds stay in their flock", () => {
    expect(pendingQuestions(rules, [{ flock: "1", to_flock: "" }, { flock: "1", to_flock: "1" }, { flock: "1" }]))
      .toEqual([]);
    expect(pendingQuestions(undefined, [{ flock: "1", to_flock: "2" }])).toEqual([]);
    expect(pendingQuestions([], [{ flock: "1", to_flock: "2" }])).toEqual([]);
  });

  it("says which flocks, then what will happen", () => {
    expect(pendingQuestions(rules, [{ flock: "1", to_flock: "2" }])).toEqual([{
      title: "Mix two flocks?",
      message: "From F-01: White, 30 weeks old\nInto F-02: Brown, 22 weeks old\n\nTheir cost goes with them.",
    }]);
  });

  it("asks once for several rows, naming each pair once", () => {
    const asked = pendingQuestions(rules, [
      { flock: "1", to_flock: "2" }, { flock: "1", to_flock: "" }, { flock: "3", to_flock: "2" },
      { flock: "1", to_flock: "2" },
    ]);
    expect(asked).toHaveLength(1);
    expect(asked[0].message.match(/From /g)).toHaveLength(2);
  });

  it("still asks about a flock it was told nothing about", () => {
    expect(pendingQuestions(rules, [{ flock: "9", to_flock: "8" }]))
      .toEqual([{ title: "Mix two flocks?", message: "Their cost goes with them." }]);
  });
});

describe("agreeing", () => {
  beforeEach(() => mockConfirm.mockReset());

  it("goes ahead without a question when there is none", async () => {
    await expect(agreed(rules, [{ flock: "1", to_flock: "" }])).resolves.toBe(true);
    expect(mockConfirm).not.toHaveBeenCalled();
  });

  it("goes ahead only on a yes", async () => {
    mockConfirm.mockResolvedValueOnce(false);
    await expect(agreed(rules, [{ flock: "1", to_flock: "2" }])).resolves.toBe(false);
    mockConfirm.mockResolvedValueOnce(true);
    await expect(agreed(rules, [{ flock: "1", to_flock: "2" }])).resolves.toBe(true);
    expect(mockConfirm).toHaveBeenLastCalledWith(expect.objectContaining({ confirmLabel: "Save" }));
  });
});
