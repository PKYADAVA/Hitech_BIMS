import { isSwipe, swipedAway } from "./swipe";

describe("swiping a row away", () => {
  it("leaves scrolling and taps alone", () => {
    expect(isSwipe(5, 0)).toBe(false);
    expect(isSwipe(20, 40)).toBe(false);
    expect(isSwipe(30, 20)).toBe(false);
  });

  it("takes a sideways drag either way", () => {
    expect(isSwipe(30, 4)).toBe(true);
    expect(isSwipe(-30, 4)).toBe(true);
  });

  it("clears past a third of the row, either way", () => {
    expect(swipedAway(130, 0, 360)).toBe(true);
    expect(swipedAway(-130, 0, 360)).toBe(true);
    expect(swipedAway(100, 0, 360)).toBe(false);
  });

  it("clears on a flick, but not one that is being taken back", () => {
    expect(swipedAway(60, 1.2, 360)).toBe(true);
    expect(swipedAway(-60, -1.2, 360)).toBe(true);
    expect(swipedAway(60, -1.2, 360)).toBe(false);
    expect(swipedAway(30, 2, 360)).toBe(false);
  });

  it("does nothing before the row has a width", () => {
    expect(swipedAway(200, 0, 0)).toBe(false);
  });
});
