import { dailyEntryCard } from "./dailyEntryCard";
import { medicineCard } from "./medicineCard";

describe("the Daily Entries card", () => {
  const row = {
    id: 1, entry_no: "DE-1", date: "2026-12-01", age_days: 12, mortality: 0, culls: 2,
    feed_1: 5, feed_1_label: "Starter", feed_1_qty: "40.00", feed_2: null, feed_2_label: "",
    feed_2_qty: "0.00", avg_weight_gms: "310.00", remarks: "ok", entry_by_label: "asha",
    files: [{ url: "/media/a.jpg", label: "Mortality" }],
  };

  it("shows the web columns and leaves out the empty second feed", () => {
    const card = dailyEntryCard(row);
    expect(card.figures).toEqual([["Age", "12"], ["Mortality", "0"], ["Culls", "2"]]);
    expect(card.fields?.map((f) => f.label)).toEqual(["Feed 1", "Qty 1 (kg)"]);
    expect(card.pictures).toEqual([{ url: "/media/a.jpg", label: "Mortality" }]);
  });

  it("shows the diseases and their remarks only on a day that has them", () => {
    const sick = dailyEntryCard({ ...row, diseases: "Newcastle, IBD", disease_remarks: "isolated one shed" });
    expect(sick.fields).toEqual([
      { label: "Feed 1", value: "Starter" }, { label: "Qty 1 (kg)", value: "40" },
      { label: "Disease", value: "Newcastle, IBD" },
      { label: "Disease Remarks", value: "isolated one shed" },
    ]);
    expect(dailyEntryCard({ ...row, diseases: "", disease_remarks: null }).fields?.map((f) => f.label))
      .toEqual(["Feed 1", "Qty 1 (kg)"]);
  });

  it("says how far from the farm an entry was made, and when it was away", () => {
    const from = (extra: object) =>
      dailyEntryCard({ ...row, ...extra }).fields?.find((f) => f.label === "From Farm")?.value;
    expect(from({})).toBeUndefined();
    expect(from({ distance_from_farm_m: 320, away_from_farm: false })).toBe("320 m");
    expect(from({ distance_from_farm_m: 2200, away_from_farm: true })).toBe("2.2 km (Away)");
    expect(from({ distance_from_farm_m: null, away_from_farm: true })).toBe("Away (no position)");
    expect(from({ distance_from_farm_m: 320, away_from_farm: true, gps_reason: "poor_accuracy" }))
      .toBe("320 m (poor GPS accuracy)");
    expect(from({ gps_reason: "farm_no_position" })).toBe("Farm position not on file");
    expect(from({ distance_from_farm_m: 2200, away_from_farm: true, gps_reason: "outside_radius" }))
      .toBe("2.2 km (Away)");
  });

  it("keeps remarks and who entered it off the card", () => {
    expect(JSON.stringify(dailyEntryCard(row))).not.toMatch(/asha|"ok"/);
  });
});

describe("the Medicine & Vaccine card", () => {
  it("shows the farm, batch, medicine and stock, with an empty picture box", () => {
    const card = medicineCard({
      id: 2, entry_no: "MV-1", date: "2026-12-01", farm_label: "Farm A", batch_label: "B-1 (Farm A)",
      item_label: "Vitamin", qty: "3.00", stock: "7.00", age_days: 9, files: [],
    });
    expect(card.fields?.map((f) => f.value)).toEqual(["Farm A", "B-1", "Vitamin"]);
    expect(card.figures?.map(([label]) => label)).toEqual(["Age", "Stock"]);
    expect(card.pictures).toEqual([]);
  });
});
