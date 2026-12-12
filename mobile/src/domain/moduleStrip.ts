/**
 * Widths for the sideways module row. A row whose items happen to end at the screen's edge looks
 * complete, so when there are more, the width is chosen to leave the next one half showing.
 */
export const STRIP_ITEM_W = 68;
/** The narrowest step (item and the space after it) before fewer are shown. */
const MIN_STEP = 64;

export function stripLayout(screen: number, count: number, pad: number, gap: number) {
  const full = STRIP_ITEM_W + gap;
  // Everything fits: nothing to hint at.
  if (pad * 2 + count * full - gap <= screen) return { item: STRIP_ITEM_W, step: full, whole: count };
  const whole = Math.max(1, Math.floor((screen - pad) / MIN_STEP));
  const step = (screen - pad) / (whole + 0.5);
  return { item: step - gap, step, whole };
}

/**
 * How far to scroll so that the item at `at` is in view. It stays put while the item is among those
 * first shown; after that the item is brought near the middle, with one half showing on the left.
 */
export function stripOffset(at: number, layout: { step: number; whole: number }, pad: number) {
  if (at < layout.whole) return 0;
  return pad + (at - Math.floor(layout.whole / 2) - 0.5) * layout.step;
}
