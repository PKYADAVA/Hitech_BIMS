import { COLS_BESIDE_RAIL, COLS_FULL, RAIL_W, pickSection, railLabelSize, railLayout } from "./sectionRail";

describe("railLabelSize", () => {
  it("keeps short names at full size", () => {
    expect(railLabelSize("Master")).toBe(11);
    expect(railLabelSize("Reports")).toBe(11);
    expect(railLabelSize("Payroll")).toBe(11);
  });

  it("shrinks by the longest word, not the whole name, so a long word never breaks mid-word", () => {
    // "Employee Management" wrapped as "Employee M / anagement" at full size.
    expect(railLabelSize("Employee Management")).toBe(9);
    expect(railLabelSize("Transactions")).toBe(9);
    expect(railLabelSize("Attendance")).toBe(9);
    // Many short words stay large: they wrap between words.
    expect(railLabelSize("Employee Trip And Route")).toBe(10);
  });

  it("never goes below a readable size", () => {
    expect(railLabelSize("Internationalisation Administration")).toBeGreaterThanOrEqual(9);
    expect(railLabelSize("")).toBe(11);
  });
});

describe("railLayout", () => {
  it("shows the section list beside three-across tiles when there is more than one section", () => {
    const l = railLayout(412, 4, 16, 4);
    expect(l.sideBySide).toBe(true);
    expect(l.cols).toBe(COLS_BESIDE_RAIL);
    // 412 - 88 (list) - 32 (padding) = 292; three tiles and two 4px gaps.
    expect(l.tileW).toBe(Math.floor((292 - 8) / 3));
  });

  it("drops the list and goes five across when there is only one section", () => {
    const l = railLayout(412, 1, 16, 4);
    expect(l.sideBySide).toBe(false);
    expect(l.cols).toBe(COLS_FULL);
    expect(l.tileW).toBe(Math.floor((412 - 32 - 16) / 5));
  });

  it("never lets a row overflow the pane", () => {
    for (const width of [320, 360, 393, 412, 480, 600]) {
      for (const sections of [1, 2, 6]) {
        const l = railLayout(width, sections, 16, 4);
        const pane = width - (l.sideBySide ? RAIL_W : 0) - 32;
        expect(l.tileW * l.cols + 4 * (l.cols - 1)).toBeLessThanOrEqual(pane);
        expect(l.tileW).toBeGreaterThan(0);
      }
    }
  });
});

describe("pickSection", () => {
  const s = [{ key: "a" }, { key: "b" }, { key: "c" }];

  it("returns the picked section", () => {
    expect(pickSection(s, "b")).toBe(s[1]);
  });

  it("falls back to the first when nothing is picked", () => {
    expect(pickSection(s, "")).toBe(s[0]);
  });

  it("falls back to the first when the picked section has gone (permissions changed)", () => {
    expect(pickSection(s, "zzz")).toBe(s[0]);
  });

  it("returns nothing for no sections", () => {
    expect(pickSection([], "a")).toBeUndefined();
  });
});
