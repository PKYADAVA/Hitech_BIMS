import { stripLayout, stripOffset, STRIP_ITEM_W } from "./moduleStrip";

const PAD = 16;
const GAP = 4;

describe("module row widths", () => {
  it("leaves the next module half showing on phones of every width", () => {
    for (const screen of [320, 360, 384, 393, 412, 480]) {
      const { item, step, whole } = stripLayout(screen, 11, PAD, GAP);
      const next = screen - (PAD + whole * step);
      expect(next).toBeCloseTo(step / 2);
      expect(item).toBeGreaterThanOrEqual(56);
      expect(item).toBeLessThanOrEqual(STRIP_ITEM_W);
    }
  });

  it("keeps the usual width when every module fits", () => {
    expect(stripLayout(360, 3, PAD, GAP)).toEqual({ item: STRIP_ITEM_W, step: 72, whole: 3 });
  });

  it("scrolls only once the open module is past those first shown", () => {
    const layout = stripLayout(360, 11, PAD, GAP);
    expect(stripOffset(layout.whole - 1, layout, PAD)).toBe(0);
    const x = stripOffset(layout.whole, layout, PAD);
    const left = PAD + layout.whole * layout.step - x;
    expect(left).toBeGreaterThan(0);
    expect(left + layout.item).toBeLessThan(360);
  });
});
