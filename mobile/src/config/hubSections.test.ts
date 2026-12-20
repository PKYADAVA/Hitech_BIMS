import { MODULES } from "./catalog";
import { buildSections, iconColour, sectionFor } from "./hubSections";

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

describe("iconColour", () => {
  it("gives neighbours different colours and starts over past the last", () => {
    const first = Array.from({ length: 10 }, (_, i) => iconColour(i));
    expect(new Set(first).size).toBe(10);
    expect(iconColour(10)).toBe(iconColour(0));
  });
});

describe("the ERP's order", () => {
  const titles = (module: "broiler" | "hr", label: string) =>
    buildSections(module, all, []).find((s) => s.label === label)?.tiles.map((t) => t.title);

  it("lists tabs as the ERP menu does, not by name", () => {
    expect(titles("broiler", "Transactions")).toEqual([
      "Daily Entries", "Medicine & Vaccine", "Bird Sales", "Ready Bird Lifting", "Bird Receipt", "Chicks Placement",
      "Farm Geo Positioning & Photos", "New Farm Setup Request",
    ]);
  });

  it("puts the sections in the menu's order too", () => {
    const labels = buildSections("hr", all, []).map((s) => s.label);
    expect(labels.indexOf("Reports")).toBeGreaterThan(labels.indexOf("Payroll"));
    expect(labels.indexOf("Employee Management")).toBe(0);
  });
});

describe("reports", () => {
  it("are all reached inside their own module, there being no page of them", () => {
    for (const mod of Object.values(MODULES)) {
      const keys = buildSections(mod.key, all, []).flatMap((s) => s.tiles.map((t) => t.key));
      for (const rep of mod.reports ?? []) expect(keys).toContain(rep.key);
    }
  });

  const tilesWithout = (tab: string) => buildSections("broiler", (t) => t !== tab, []).flatMap((s) => s.tiles.map((t) => t.key));

  it("hide a report whose tab the user may not view, such as the Production P&L", () => {
    expect(tilesWithout("production_pl_report")).not.toContain("production-pl");
    expect(tilesWithout("production_pl_report")).toContain("farm-detailed-daily-entry");
  });

  it("hide the route screens and Ready Bird Lifting the same way", () => {
    expect(tilesWithout("ready_bird_lifting_list")).not.toContain("ready-bird-lifting");
    expect(tilesWithout("route_history")).not.toContain("farm-route-history");
    expect(tilesWithout("farm_map_planner")).not.toContain("farm-map-planner");
    expect(tilesWithout("bird_sale_list")).toContain("ready-bird-lifting");
  });
});

describe("Messaging", () => {
  const web = (tab: string, title: string, section: string) =>
    ({ tab, url_name: tab, title, section, module: "sms", icon: "cog" });
  const served = [
    web("whatsapp_settings", "WhatsApp Settings", "Master"),
    web("notification_transaction", "Transaction Messaging", "Transactions"),
    web("whatsapp_conversations", "WhatsApp Conversations", "Transactions"),
  ];
  const listed = (sections: ReturnType<typeof buildSections>) =>
    Object.fromEntries(sections.map((s) => [s.label, s.tiles.map((t) => [t.title, t.target.screen])]));

  it("is the web's menu, every page a screen of the app's own", () => {
    expect(listed(buildSections("sms", all, served))).toEqual({
      Master: [
        ["SMS Templates", "List"], ["SMS Settings", "SmsSettings"],
        ["WhatsApp Templates", "List"], ["WhatsApp Settings", "WhatsappSettings"],
      ],
      Transactions: [
        ["Transaction Messaging", "SmsTransaction"], ["WhatsApp Conversations", "WhatsappConversations"],
      ],
      Reports: [["SMS History", "SmsHistory"], ["WhatsApp History", "WhatsappHistory"]],
    });
  });

  it("offers Transaction Messaging to someone with either channel only", () => {
    const titles = (can: (tab: string) => boolean) =>
      buildSections("sms", can, []).flatMap((s) => s.tiles.map((t) => t.title));
    expect(titles((tab) => tab === "whatsapp_transaction")).toContain("Transaction Messaging");
    expect(titles((tab) => tab === "sms_history")).not.toContain("Transaction Messaging");
  });
});
