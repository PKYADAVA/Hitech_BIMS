import { INJECT_REPORT_COMPACT_CSS, REPORT_COMPACT_CSS } from "./reportCompactCss";

describe("report compact stylesheet", () => {
  it("hides the desktop navigation chrome", () => {
    for (const sel of [".ds-breadcrumb", "footer", ".module-subnav", "#mainNavbar", ".bims-modulebar", ".ra-tabs"]) {
      expect(REPORT_COMPACT_CSS).toContain(sel);
    }
  });

  it("overrides the design-system type scale, which is what sizes the tables", () => {
    expect(REPORT_COMPACT_CSS).toContain("--ds-grid-data: 10px !important");
    expect(REPORT_COMPACT_CSS).toContain("--ds-control-h: 26px !important");
  });

  it("names table cells, not only the table (the page sets th/td sizes itself)", () => {
    expect(REPORT_COMPACT_CSS).toMatch(/table th, table td[^{]*\{[^}]*font-size: 10px !important/);
  });

  it("leaves no declaration without !important", () => {
    const decls = REPORT_COMPACT_CSS.match(/[a-z-]+:\s*[^;{}]+;/g) ?? [];
    const bare = decls.filter((d) => !d.includes("!important") && !/^--bs-gutter/.test(d));
    expect(bare).toEqual([]);
  });

  it("injects as valid script that returns true (WebView requires it)", () => {
    expect(() => new Function(INJECT_REPORT_COMPACT_CSS)).not.toThrow();
    expect(INJECT_REPORT_COMPACT_CSS.trim().endsWith("true;")).toBe(true);
    expect(REPORT_COMPACT_CSS).not.toContain("`");
  });
});
