import { matchPages, MODULE_ROUTE, RECORD_RESOURCE, SearchPage } from "./globalSearch";
import { MODULES, RESOURCES } from "@/config/catalog";

const page = (title: string, extra: Partial<SearchPage> = {}): SearchPage => ({
  key: title, title, moduleTitle: "Purchase", section: "Master", icon: "x",
  route: "PurchaseModule", target: { screen: "List" }, ...extra,
});

describe("matchPages", () => {
  it("needs every word, from any of module, section, name or tab code", () => {
    const pages = [page("Supplier"), page("Chart of Accounts", { moduleTitle: "Account", tab: "coa" })];
    expect(matchPages(pages, "purchase supplier").shown.map((p) => p.title)).toEqual(["Supplier"]);
    expect(matchPages(pages, "coa").shown.map((p) => p.title)).toEqual(["Chart of Accounts"]);
    expect(matchPages(pages, "supplier account").shown).toEqual([]);
  });

  it("puts the exact name first", () => {
    const pages = [page("Broiler Farm Supervisor"), page("Supplier Payment"), page("Supplier")];
    expect(matchPages(pages, "supplier").shown[0].title).toBe("Supplier");
  });

  it("ignores a single letter and counts what it leaves out", () => {
    const pages = Array.from({ length: 11 }, (_, i) => page(`Report ${i}`));
    expect(matchPages(pages, "r")).toEqual({ shown: [], more: 0 });
    const { shown, more } = matchPages(pages, "report");
    expect([shown.length, more]).toEqual([8, 3]);
  });
});

describe("record results", () => {
  it("each opens a register that exists, in a module with a route", () => {
    for (const key of Object.values(RECORD_RESOURCE)) {
      expect(RESOURCES[key]).toBeDefined();
      expect(MODULE_ROUTE[RESOURCES[key].module]).toBeDefined();
    }
  });

  it("every module has a route", () => {
    expect(Object.keys(MODULES).filter((k) => !MODULE_ROUTE[k])).toEqual([]);
  });
});
