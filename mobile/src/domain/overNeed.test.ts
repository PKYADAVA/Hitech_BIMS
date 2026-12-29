import vectors from "./overNeedVectors.json";
import { farmNeedOf, judgeOverNeed, overNeedNote } from "./overNeed";

describe("judgeOverNeed — the shared vectors", () => {
  for (const c of vectors.cases) {
    it(`need ${c.in.need}, sends ${c.in.quantity}, bag ${c.in.bag}`, () => {
      const v = judgeOverNeed(c.in.need, c.in.quantity, c.in.margin, c.in.bag);
      expect(v.aboveNeed).toBe(c.out.above_need);
      expect(v.beyondMargin).toBe(c.out.beyond_margin);
      expect(v.room).toBeCloseTo(c.out.room, 6);
      expect(v.over).toBeCloseTo(c.out.over, 6);
    });
  }
});

const FINISHER = { name: "Finisher Feed", farm_to_feed: "1018.44", balance: "40", bag_kg: "50" };

describe("overNeedNote", () => {
  it("works the need out as the plan's need less the store", () => {
    expect(farmNeedOf(FINISHER)).toBeCloseTo(978.44, 6);
    expect(farmNeedOf({ ...FINISHER, balance: "5000" })).toBe(0);
  });

  it("says nothing until there is a quantity and a feed the farm is on a programme for", () => {
    expect(overNeedNote(FINISHER, 5, 0)).toBe("");
    expect(overNeedNote(undefined, 5, 600)).toBe("");
  });

  it("ticks a load that fits", () => {
    expect(overNeedNote(FINISHER, 5, 600)).toBe("✔ Fits — the farm needs 978.44 kg more of Finisher Feed");
  });

  it("allows a little over, and says so", () => {
    expect(overNeedNote(FINISHER, 5, 990)).toBe(
      "ℹ 11.56 kg (1.2%) more than the farm needs of Finisher Feed (978.44 kg) — within the room allowed");
  });

  it("crosses a load past the room allowed and warns of the alert", () => {
    const note = overNeedNote(FINISHER, 5, 1200);
    expect(note.startsWith("✖ ")).toBe(true);
    expect(note).toContain("an alert will be raised when it is saved");
  });

  it("says plainly when the farm needs nothing more", () => {
    const covered = { ...FINISHER, balance: "2000" };
    expect(overNeedNote(covered, 5, 300)).toBe(
      "✖ the farm needs no more Finisher Feed; this sends 300.00 kg extra — an alert will be raised when it is saved");
  });
});
