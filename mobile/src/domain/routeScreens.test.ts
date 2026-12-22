import {
  bucketBars, dailyBars, distanceText, dropItem, editProblem, moveItem, rowPairs, setFilters, statusTone,
  supervisorsOf, weekdayBars,
} from "./routeScreens";

describe("Route History and Route & Visit Reports rules", () => {
  it("colours a status the way the web table does", () => {
    expect(statusTone("completed")).toBe("success");
    expect(statusTone("started")).toBe("info");
    expect(statusTone("cancelled")).toBe("neutral");
    expect(statusTone("planned")).toBe("brand");
  });

  it("marks a straight-line distance as an estimate", () => {
    expect(distanceText(12.5, false)).toBe("12.5 km");
    expect(distanceText(12.5, true)).toBe("12.5 km (est.)");
  });

  it("counts the filters that are set", () => {
    expect(setFilters({ branch: "", status: "planned", from_date: "2026-12-01" })).toBe(2);
    expect(setFilters({ report: "farm_distance", branch: "3" }, ["report"])).toBe(1);
  });

  it("narrows supervisors to the chosen branch", () => {
    const all = [{ id: 1, branch_id: 5 }, { id: 2, branch_id: 6 }, { id: 3, branch_id: null }];
    expect(supervisorsOf(all, "")).toHaveLength(3);
    expect(supervisorsOf(all, "5").map((s) => s.id)).toEqual([1]);
  });

  it("turns a report row into labelled values, with a dash for a blank", () => {
    expect(rowPairs(["Farm", "Km"], ["Mine Farm", null])).toEqual([
      { label: "Farm", value: "Mine Farm" }, { label: "Km", value: "—" },
    ]);
  });

  it("draws the week Sunday first, with zero for a quiet day", () => {
    const bars = weekdayBars({ "2": 4, "7": 1 });
    expect(bars.map((b) => b.label)).toEqual(["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]);
    expect(bars.map((b) => b.value)).toEqual([0, 4, 0, 0, 0, 0, 1]);
  });

  it("draws the latest days as dd/mm bars", () => {
    const days = Array.from({ length: 20 }, (_, i) => ({ date: `2026-12-${String(i + 1).padStart(2, "0")}`, count: i }));
    const bars = dailyBars(days);
    expect(bars).toHaveLength(14);
    expect(bars[0]).toEqual({ label: "07/12", value: 6 });
    expect(bars[13]).toEqual({ label: "20/12", value: 19 });
  });

  it("keeps the duration buckets in the server's order", () => {
    expect(bucketBars({ "0-10": 2, "10-20": 0 })).toEqual([
      { label: "0-10", value: 2 }, { label: "10-20", value: 0 },
    ]);
  });

  it("moves a farm one place and stops at either end", () => {
    expect(moveItem(["a", "b", "c"], 1, -1)).toEqual(["b", "a", "c"]);
    expect(moveItem(["a", "b", "c"], 1, 1)).toEqual(["a", "c", "b"]);
    const list = ["a", "b"];
    expect(moveItem(list, 0, -1)).toBe(list);
    expect(moveItem(list, 1, 1)).toBe(list);
    expect(moveItem(list, 5, 1)).toBe(list);
  });

  it("removes a farm without touching the original list", () => {
    const list = ["a", "b", "c"];
    expect(dropItem(list, 1)).toEqual(["a", "c"]);
    expect(list).toEqual(["a", "b", "c"]);
  });

  it("will not save a route without a name or without farms", () => {
    expect(editProblem("Monday round", 2)).toBe("");
    expect(editProblem("  ", 2)).toMatch(/name/i);
    expect(editProblem("Monday round", 0)).toMatch(/farm/i);
    expect(editProblem("x".repeat(151), 1)).toMatch(/long/i);
  });
});
