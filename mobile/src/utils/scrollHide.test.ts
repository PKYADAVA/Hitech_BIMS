import { afterDrag, nothingToScroll } from "./scrollHide";

const long = (y: number) => ({ y, content: 3000, viewport: 600 });

describe("afterDrag", () => {
  it("hides on a swipe up the list and returns on a swipe back", () => {
    expect(afterDrag(false, 0, long(200))).toBe(true);
    expect(afterDrag(true, 900, long(700))).toBe(false);
  });

  it("leaves things as they are when the finger barely moved", () => {
    expect(afterDrag(true, 500, long(505))).toBe(true);
    expect(afterDrag(false, 500, long(495))).toBe(false);
  });

  it("shows everything at the top", () => {
    expect(afterDrag(true, 0, long(0))).toBe(false);
  });

  it("does not hide over a list with little to scroll", () => {
    expect(afterDrag(false, 0, { y: 100, content: 700, viewport: 600 })).toBe(false);
  });
});

describe("nothingToScroll", () => {
  it("is true only once both are measured and the content fits", () => {
    expect(nothingToScroll(400, 600)).toBe(true);
    expect(nothingToScroll(900, 600)).toBe(false);
    expect(nothingToScroll(0, 600)).toBe(false);
  });
});
