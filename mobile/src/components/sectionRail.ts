/**
 * The measurements of a module's landing page, in one place so they can be
 * tested without rendering anything.
 *
 * This is the Layer module's layout: the module's sections run down a narrow
 * list on the left and the chosen section's tiles fill the rest, three across.
 * A module with a single section has nothing to choose between, so it drops the
 * list and gives the tiles the whole width, five across.
 */

/** Width of the section list. */
export const RAIL_W = 88;
/** Tiles to a row with the whole width to themselves. */
export const COLS_FULL = 5;
/** Tiles to a row beside the section list. */
export const COLS_BESIDE_RAIL = 3;

export interface RailLayout {
  /** True when the section list is shown beside the tiles. */
  sideBySide: boolean;
  cols: number;
  /** Width of one tile, whole pixels so a row never wraps early. */
  tileW: number;
}

/**
 * @param width    window width
 * @param sections how many sections have something to show
 * @param padding  horizontal screen padding (each side)
 * @param gap      space between tiles
 */
export function railLayout(width: number, sections: number, padding: number, gap: number,
                           fullCols: number = COLS_FULL): RailLayout {
  const sideBySide = sections > 1;
  const cols = sideBySide ? COLS_BESIDE_RAIL : fullCols;
  const pane = width - (sideBySide ? RAIL_W : 0) - padding * 2;
  const tileW = Math.floor((pane - gap * (cols - 1)) / cols);
  return { sideBySide, cols, tileW };
}

/**
 * Font size for a section's name in the list. The list is only 88px wide, and a
 * label allowed two lines will break a long word in the middle rather than
 * shrink it ("Employee M / anagement"). Sizing by the longest word keeps every
 * word whole; names made of short words still wrap between words at full size.
 */
export function railLabelSize(label: string): number {
  const longest = label.split(/\s+/).reduce((n, w) => Math.max(n, w.length), 0);
  if (longest >= 10) return 9;
  if (longest >= 8) return 10;
  return 11;
}

/** The section to show: the one picked, else the first. Never a section that is gone. */
export function pickSection<T extends { key: string }>(sections: T[], picked: string): T | undefined {
  return sections.find((s) => s.key === picked) ?? sections[0];
}
