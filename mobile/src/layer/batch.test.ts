jest.mock("@expo/vector-icons", () => ({ MaterialCommunityIcons: { glyphMap: {} } }));

import { batchBodies, batchFields, errorsByRow, missingIn, touched } from "./batch";
import { applyFills } from "./fields";
import { LayerField, LayerFills } from "./types";

const field = (name: string, required = false): LayerField => ({ name, label: name, type: "text", required });
const fields = [field("date", true), field("flock", true), field("shed", true), field("remarks")];
const rules = { path: "layer/docs/x/batch", common: ["date"], rows: ["flock", "shed", "remarks"], max_rows: 100 };

describe("several Layer entries at once", () => {
  it("splits the server's fields into the shared ones and the row's, in the server's order", () => {
    const parts = batchFields(fields, { ...rules, rows: ["remarks", "shed", "flock"] });
    expect(parts.common.map((f) => f.name)).toEqual(["date"]);
    expect(parts.row.map((f) => f.name)).toEqual(["flock", "shed", "remarks"]);
  });

  it("ignores a row left as offered", () => {
    const start = { flock: "", kind: "vaccination" };
    expect(touched({ key: 1, values: { ...start } }, start)).toBe(false);
    expect(touched({ key: 1, values: { ...start, flock: "3" } }, start)).toBe(true);
  });

  it("names the required fields left empty", () => {
    expect(Object.keys(missingIn(fields, { date: "2026-03-10", shed: " " }))).toEqual(["flock", "shed"]);
  });

  it("repeats the shared values and the extras on every row", () => {
    const rows = [{ key: 1, values: { flock: "1" } }, { key: 2, values: { flock: "2" } }];
    expect(batchBodies(rows, { date: "2026-03-10" }, { entry_latitude: "26.4" })).toEqual([
      { flock: "1", date: "2026-03-10", entry_latitude: "26.4" },
      { flock: "2", date: "2026-03-10", entry_latitude: "26.4" },
    ]);
  });

  it("puts a server error on the row the person sees, not the place it had among those sent", () => {
    // Row 2 on screen was blank and not sent, so the server's row_2 is the screen's third row.
    const sent = [{ key: 1, values: {} }, { key: 3, values: {} }];
    expect(errorsByRow({ row_2: ["shed: required"], non_field_errors: ["x"] }, sent)).toEqual({ 3: ["shed: required"] });
  });
});

describe("what a choice fills in", () => {
  const fills: LayerFills = {
    schedule: { "5": { kind: "vaccination", item: 12, route: "water", withdrawal_days: 7 }, "6": { item: "", withdrawal_days: 0 } },
  };
  const before = { schedule: "", kind: "medicine", item: "9", route: "", withdrawal_days: "0" };

  it("brings the scheduled vaccine's product, route and egg withdrawal days", () => {
    expect(applyFills(fills, "schedule", "5", before)).toEqual(
      { schedule: "5", kind: "vaccination", item: "12", route: "water", withdrawal_days: "7" });
  });

  it("leaves what is there when the server has nothing to put, but takes a real zero", () => {
    const after = applyFills(fills, "schedule", "6", { ...before, withdrawal_days: "4" });
    expect([after.item, after.withdrawal_days]).toEqual(["9", "0"]);
  });

  it("changes only the field itself for any other choice, and adds no field the form lacks", () => {
    expect(applyFills(fills, "item", "5", before)).toEqual({ ...before, item: "5" });
    expect(applyFills(undefined, "schedule", "5", before)).toEqual({ ...before, schedule: "5" });
    expect(applyFills(fills, "schedule", "5", { schedule: "" })).toEqual({ schedule: "5" });
  });
});
