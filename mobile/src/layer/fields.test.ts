jest.mock("@expo/vector-icons", () => ({ MaterialCommunityIcons: { glyphMap: {} } }));

import { narrowOptions, withInitial } from "./fields";
import { LayerField, LayerOption } from "./types";

const shedField: LayerField = {
  name: "shed", label: "Shed", type: "select", required: true,
  narrow: { field: "flock", match: "farm", from: "refs", list: "farms" },
};
const sheds: LayerOption[] = [
  { value: 1, label: "A", refs: { farm: 10 } },
  { value: 2, label: "B", refs: { farm: 20 } },
  { value: 3, label: "C", refs: { farm: 30 } },
];
const pick = (flock: LayerOption["refs"], field = shedField) =>
  narrowOptions(field, sheds, { flock: "7" }, { flock: [{ value: 7, label: "F", refs: flock }] }).map((o) => o.label);

describe("narrowing a Layer picker by the chosen flock", () => {
  it("offers the sheds of every farm the flock is on", () => {
    expect(pick({ farm: 10, farms: [10, 20] })).toEqual(["A", "B"]);
  });

  it("follows the flock off its starting farm", () => {
    expect(pick({ farm: 10, farms: [30] })).toEqual(["C"]);
  });

  it("uses the one farm when the server names no list", () => {
    expect(pick({ farm: 20 })).toEqual(["B"]);
    expect(pick({ farm: 20, farms: [10] }, { ...shedField, narrow: { field: "flock", match: "farm", from: "refs" } }))
      .toEqual(["B"]);
  });

  it("offers everything when nothing is known", () => {
    expect(pick(undefined)).toEqual(["A", "B", "C"]);
    expect(pick({ farm: 10, farms: [] })).toEqual(["A", "B", "C"]);
    expect(narrowOptions(shedField, sheds, {}, {})).toHaveLength(3);
  });

  it("still narrows by a farm chosen on the form itself", () => {
    const byFarm: LayerField = { ...shedField, narrow: { field: "farm", match: "farm", from: "value" } };
    expect(narrowOptions(byFarm, sheds, { farm: "30" }, {}).map((o) => o.label)).toEqual(["C"]);
  });

  it("starts a new entry on the flock it was opened from, and nothing the form does not have", () => {
    expect(withInitial({ flock: "", shed: "" }, { flock: 7, other: 1 })).toEqual({ flock: "7", shed: "" });
  });

  it("keeps a saved record's own shed while its flock is unchanged, though the flock has since left it", () => {
    const now = { flock: [{ value: 7, label: "F", refs: { farm: 10, farms: [20] } }] };
    const saved = { flock: "7", shed: "3" };
    const labels = (flock: string) => narrowOptions(shedField, sheds, { flock }, now, saved).map((o) => o.label);
    expect(labels("7")).toEqual(["B", "C"]);
    expect(narrowOptions(shedField, sheds, { flock: "8" },
      { flock: [{ value: 8, label: "G", refs: { farm: 10, farms: [10] } }] }, saved).map((o) => o.label)).toEqual(["A"]);
  });
});
