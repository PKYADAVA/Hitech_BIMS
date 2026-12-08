/**
 * Whether the tabs and filters above a list should be tucked away, decided by
 * which way the last drag went.
 */

/** Where a scroller stands: how far down, how tall its content, how tall itself. */
export interface ScrollPlace {
  y: number;
  content: number;
  viewport: number;
}

const TOP = 8;
/** A drag shorter than this is a finger resting, not a direction. */
const TRAVEL = 16;
/** About what hiding frees. A list with less than this to scroll stays as it is. */
const ROOM = 240;

export function afterDrag(hidden: boolean, startY: number, end: ScrollPlace): boolean {
  const moved = end.y - startY;
  if (moved < -TRAVEL || end.y <= TOP) return false;
  if (moved > TRAVEL && end.content - end.viewport > ROOM) return true;
  return hidden;
}

/**
 * Content that no longer fills the screen cannot be dragged, so what was hidden
 * has to come back by itself.
 */
export const nothingToScroll = (content: number, viewport: number) =>
  content > 0 && viewport > 0 && content <= viewport + TOP;
