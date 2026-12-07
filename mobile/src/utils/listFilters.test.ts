import { changeFilters } from "./listFilters";

const start = { from: "2026-12-01", to: "2026-12-07", month: "", year: "", branch: "" };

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

  it("changes only the branch when the branch is picked", () => {
    expect(changeFilters(start, { branch: "3" })).toEqual({ ...start, branch: "3" });
  });
});
