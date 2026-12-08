import { changeFilters, serverParams } from "./listFilters";

const start = { from: "2026-12-01", to: "2026-12-07", month: "", year: "", places: {} };

describe("register filters", () => {
  it("fills the dates from the month and year", () => {
    expect(changeFilters(start, { year: "2025" }, 2026)).toMatchObject({ from: "2025-01-01", to: "2025-12-31" });
    expect(changeFilters(start, { month: "2" }, 2028)).toMatchObject({ from: "2028-02-01", to: "2028-02-29" });
    const june = changeFilters(changeFilters(start, { year: "2026" }), { month: "6" });
    expect(june).toMatchObject({ from: "2026-06-01", to: "2026-06-30" });
  });

  it("leaves the dates alone when both go back to All", () => {
    const picked = changeFilters(start, { month: "6" }, 2026);
    expect(changeFilters(picked, { month: "" })).toMatchObject({ from: "2026-06-01", to: "2026-06-30" });
  });

  it("puts month and year back to All when a date is typed", () => {
    const picked = changeFilters(start, { month: "6" }, 2026);
    expect(changeFilters(picked, { from: "2026-06-10" })).toMatchObject({ month: "", year: "", from: "2026-06-10" });
  });

  it("asks for the range on the register's own date column", () => {
    expect(serverParams({ dateField: "hatch_date" }, start, "abc"))
      .toEqual({ hatch_date__gte: "2026-12-01", hatch_date__lte: "2026-12-07" });
    expect(serverParams({}, start, "abc")).toEqual({});
  });

  it("hands branch and search to a register with the web's filter bar", () => {
    const register = { dateField: "date", filterOptionsPath: "/x", placeFilters: [{ param: "branch" }] };
    expect(serverParams(register, { ...start, places: { branch: "3" } }, "6037"))
      .toEqual({ from_date: "2026-12-01", to_date: "2026-12-07", branch: "3", search: "6037" });
    const two = { ...register, placeFilters: [{ param: "farm" }, { param: "warehouse" }] };
    expect(serverParams(two, { ...start, places: { farm: "4", warehouse: "9" } }, ""))
      .toEqual({ from_date: "2026-12-01", to_date: "2026-12-07", farm: "4", warehouse: "9" });
  });

  it("changes only the branch when the branch is picked", () => {
    expect(changeFilters(start, { places: { branch: "3" } })).toEqual({ ...start, places: { branch: "3" } });
  });
});
