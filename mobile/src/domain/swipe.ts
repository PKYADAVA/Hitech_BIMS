/**
 * Swiping a row away. Kept apart from the component so the two judgements —
 * is this a sideways drag, and was it far enough — can be tested.
 */

/** Sideways clearly more than up or down, so scrolling the list still scrolls. */
export function isSwipe(dx: number, dy: number): boolean {
  return Math.abs(dx) > 12 && Math.abs(dx) > Math.abs(dy) * 2;
}

/** Dragged past a third of the row, or flicked: either way, not by accident. */
export function swipedAway(dx: number, vx: number, width: number): boolean {
  const flicked = Math.abs(dx) > 48 && Math.abs(vx) > 0.8 && Math.sign(dx) === Math.sign(vx);
  return flicked || (width > 0 && Math.abs(dx) > width * 0.35);
}
