import { mergeWebScreens, WebScreen, webScreensFor } from "./webScreens";

const web = (over: Partial<WebScreen>): WebScreen => ({
  tab: "t", url_name: "u", title: "Page", section: "Master", module: "hr", icon: "web", ...over,
});

interface Tile { key: string; title: string }
interface Sec { key: string; label: string; tiles: Tile[] }
const tile = (w: WebScreen): Tile => ({ key: w.tab, title: w.title });
const make = (w: WebScreen, tiles: Tile[]): Sec => ({ key: w.section, label: w.section, tiles });

describe("webScreensFor", () => {
  it("keeps only the module's pages, in the server's order", () => {
    const all = [web({ tab: "a", module: "hr" }), web({ tab: "b", module: "sales" }), web({ tab: "c", module: "hr" })];
    expect(webScreensFor(all, "hr").map((w) => w.tab)).toEqual(["a", "c"]);
  });

  it("is empty when an older server sent no list", () => {
    expect(webScreensFor(undefined, "hr")).toEqual([]);
  });
});

describe("mergeWebScreens", () => {
  it("adds a page to the section of the same name, ignoring case", () => {
    const sections: Sec[] = [{ key: "Reports", label: "Reports", tiles: [{ key: "x", title: "Existing" }] }];
    const added = mergeWebScreens(sections, [web({ tab: "r", title: "HR Report", section: "reports" })], tile, make);
    expect(added).toEqual([]);
    expect(sections[0].tiles.map((t) => t.key)).toEqual(["x", "r"]);
  });

  it("gives a page with no matching section a section of its own, grouped by name", () => {
    const sections: Sec[] = [];
    const added = mergeWebScreens(
      sections,
      [web({ tab: "a", title: "A", section: "Trip And Route" }), web({ tab: "b", title: "B", section: "Trip And Route" }), web({ tab: "c", title: "C", section: "Alerts" })],
      tile,
      make,
    );
    expect(added.map((s) => s.label)).toEqual(["Trip And Route", "Alerts"]);
    expect(added[0].tiles.map((t) => t.key)).toEqual(["a", "b"]);
    expect(sections).toEqual([]);
  });

  it("skips a page whose title the section already has", () => {
    const sections: Sec[] = [{ key: "Master", label: "Master", tiles: [{ key: "native", title: "Leave Type" }] }];
    mergeWebScreens(sections, [web({ tab: "dup", title: "leave type", section: "Master" })], tile, make);
    expect(sections[0].tiles.map((t) => t.key)).toEqual(["native"]);
  });
});
