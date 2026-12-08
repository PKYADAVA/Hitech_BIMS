import { buildSections, sectionFor } from "./hubSections";

const all = () => true;

describe("sectionFor", () => {
  const broiler = buildSections("broiler", all, []);

  it("finds the other tabs of an open register's section", () => {
    const found = sectionFor(broiler, "List", { resourceKey: "broiler-sale-receipts" });
    expect(found?.section.label).toBe("Transactions");
    expect(found?.tile.title).toBe("Bird Receipt");
    expect(found?.section.tiles.map((t) => t.title)).toContain("Bird Sales");
  });

  it("tells reports apart by their address, and own screens by name", () => {
    const hr = buildSections("hr", all, []);
    expect(sectionFor(hr, "Report", { path: "/reports/leave-register" })?.tile.title).toBe("Leave Register");
    expect(sectionFor(hr, "MyAttendance", undefined)?.section.label).toBe("Attendance");
  });

  it("offers nothing for a screen that is no tile, and hides what the user cannot see", () => {
    expect(sectionFor(broiler, "Detail", {})).toBeUndefined();
    const none = buildSections("broiler", (tab) => tab !== "bird_sale_list", []);
    const found = sectionFor(none, "List", { resourceKey: "broiler-sale-receipts" });
    expect(found?.section.tiles.map((t) => t.title)).not.toContain("Bird Sales");
  });
});
