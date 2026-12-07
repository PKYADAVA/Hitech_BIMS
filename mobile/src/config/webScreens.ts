/**
 * Web pages the phone opens in its in-app browser.
 *
 * The server decides the list (`/auth/permissions` -> `web_screens`) and has already narrowed it to
 * what this user may open, so a page added on the server shows up in the module hubs with no app
 * rebuild — the way Layer's screens do. The app only has to place the tiles.
 */
export interface WebScreen {
  /** Web registry tab code — the permission this page answers to. */
  tab: string;
  /** Django URL name; the in-app browser asks the server for a login link to it. */
  url_name: string;
  title: string;
  /** The registry section the web files it under ("Master", "Reports", "Trip And Route", …). */
  section: string;
  /** Phone module whose hub shows it. */
  module: string;
  /** A MaterialCommunityIcons name; an unknown one falls back to a neutral glyph in AppIcon. */
  icon: string;
}

/** The pages for one module, in the order the server sent them. */
export function webScreensFor(all: WebScreen[] | undefined, moduleKey: string): WebScreen[] {
  return (all ?? []).filter((w) => w.module === moduleKey);
}

const same = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();

/**
 * Put web-page tiles into a hub's sections.
 *
 * A page joins the existing section of the same name, so Reports sit with the other reports; one
 * the hub has no section for gets a section of its own, appended in the order first met. A page
 * whose title a tile in that section already carries is skipped — the phone's own screen wins over
 * a second copy of the same register. Returns the sections it created, so the caller can place
 * them (the hub puts them ahead of Tools).
 */
export function mergeWebScreens<T extends { key: string; title: string }, S extends { label: string; tiles: T[] }>(
  sections: S[],
  screens: WebScreen[],
  tile: (w: WebScreen) => T,
  makeSection: (w: WebScreen, tiles: T[]) => S,
): S[] {
  const added: S[] = [];
  for (const w of screens) {
    const home = sections.find((s) => same(s.label, w.section)) ?? added.find((s) => same(s.label, w.section));
    if (home) {
      if (!home.tiles.some((t) => same(t.title, w.title))) home.tiles.push(tile(w));
    } else {
      added.push(makeSection(w, [tile(w)]));
    }
  }
  return added;
}
