/**
 * Farm Distance Finder: the rules the phone screen applies to what the server answers.
 *
 * Every distance and travel time comes from the server (the website Finder's own code); nothing here
 * measures a road. This file only reads the answers (which farm may be called nearest, which position
 * needs checking), reads a typed position, words a GPS failure, and keeps a late answer from landing
 * on a screen that has since been cleared.
 */

export interface FinderPoint { latitude: number; longitude: number }

/** The pickup point: where the measuring starts. */
export interface Pickup extends FinderPoint {
  label: string;
  source: "gps" | "office" | "saved" | "address" | "typed" | "map";
  /** Metres, from the device; only a GPS fix has one. */
  accuracy?: number | null;
  address?: string;
}

export interface FinderFarm {
  id: number; code: string; name: string; branch: string; branch_id: number | null;
  address: string; active: boolean; latitude: number; longitude: number;
}

export type SnapStatus = "ok" | "warning" | "review" | "rejected" | "invalid" | "unknown";

export interface CompareRow extends FinderFarm {
  distance_km: number | null;
  straight_km: number | null;
  minutes: number | null;
  snap_m: number | null;
  snap_status: SnapStatus;
  snap_note: string;
  needs_correction: boolean;
}

export interface CompareAnswer {
  rows: CompareRow[];
  summary: { count: number; nearest: number; farthest: number; average_km: number; average_minutes: number | null } | null;
  basis: "road" | "straight" | string;
  provider: string;
  calculated_at: string;
  estimate_reason: string;
  pickup_snap: { note?: string } | null;
  needs_correction: number;
}

export interface CalculateAnswer {
  distance_km: number | null;
  straight_km: number;
  minutes: number | null;
  geometry: unknown;
  summary: string;
  provider: string;
  basis: "road" | "straight" | string;
  calculated_at: string;
  estimate_reason: string;
  snap: { status?: string; warnings?: string[] } | null;
  farm: FinderFarm;
}

// ---- positions ----------------------------------------------------------------------------------

/** A position the router could be asked about: on the globe, and not the (0, 0) of "no fix yet". */
export function validPoint(latitude: number, longitude: number): boolean {
  return Number.isFinite(latitude) && Number.isFinite(longitude)
    && Math.abs(latitude) <= 90 && Math.abs(longitude) <= 180
    && !(latitude === 0 && longitude === 0);
}

const round6 = (n: number) => Number(n.toFixed(6));

/**
 * A position typed or pasted by a person: "26.4358, 82.5246", a Google Maps link, or degrees-minutes-
 * seconds such as 26°26'09"N 82°31'29"E. Latitude comes first unless the hemisphere letters say
 * otherwise. Returns null when it cannot be read or is not a usable position.
 */
export function parseCoordinates(input: string): FinderPoint | null {
  const text = String(input ?? "").trim();
  if (!text) return null;
  let found: [number, number] | null = null;

  const link = text.match(/[@=](-?\d{1,2}\.\d+),\s*(-?\d{1,3}\.\d+)/) || text.match(/!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)/);
  if (link) found = [Number(link[1]), Number(link[2])];

  if (!found) {
    const plain = text.match(/^(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)$/);
    if (plain) found = [Number(plain[1]), Number(plain[2])];
  }

  if (!found) {
    const part = /(\d+(?:\.\d+)?)\s*°\s*(?:(\d+(?:\.\d+)?)\s*['′]\s*)?(?:(\d+(?:\.\d+)?)\s*(?:"|″|'')\s*)?([NSEW])/gi;
    const parts: { value: number; lat: boolean }[] = [];
    let m: RegExpExecArray | null;
    while ((m = part.exec(text))) {
      const value = Number(m[1]) + Number(m[2] || 0) / 60 + Number(m[3] || 0) / 3600;
      const side = m[4].toUpperCase();
      parts.push({ value: side === "S" || side === "W" ? -value : value, lat: side === "N" || side === "S" });
    }
    if (parts.length === 2 && parts[0].lat !== parts[1].lat) {
      found = parts[0].lat ? [parts[0].value, parts[1].value] : [parts[1].value, parts[0].value];
    }
  }

  if (!found || !validPoint(found[0], found[1])) return null;
  return { latitude: round6(found[0]), longitude: round6(found[1]) };
}

/** A latitude and a longitude typed into two boxes. */
export function parseLatLng(latitude: string, longitude: string): FinderPoint | null {
  const lat = Number(String(latitude).trim()), lng = Number(String(longitude).trim());
  if (!String(latitude).trim() || !String(longitude).trim() || !validPoint(lat, lng)) return null;
  return { latitude: round6(lat), longitude: round6(lng) };
}

// ---- GPS ------------------------------------------------------------------------------------------

export type GpsProblem =
  | "denied" | "blocked" | "services_off" | "timeout" | "stale" | "impossible" | "unavailable" | "cancelled";

/** Where the phone's own settings can fix it: this app's page, or the phone-wide Location switch. */
export type GpsFix = "app" | "location";

export interface GpsFailure {
  problem: GpsProblem; message: string;
  /** The phone's own settings can fix it. */ settings: boolean;
  /** Which settings page to open (null when none helps). */ action: GpsFix | null;
}

/** A fix older than this is somebody else's location, not where the phone is now. */
export const FIX_MAX_AGE_MS = 2 * 60 * 1000;

export function fixIsFresh(timestamp: number | null | undefined, now = Date.now()): boolean {
  return typeof timestamp === "number" && now - timestamp <= FIX_MAX_AGE_MS && timestamp <= now + 60_000;
}

/** What to say when the phone could not give a location, and whether Settings can fix it. */
export function gpsFailure(problem: GpsProblem): GpsFailure {
  switch (problem) {
    case "denied":
      return { problem, settings: false, action: null,
        message: "Location permission was not given. Allow it when asked, or choose the pickup point another way." };
    case "blocked":
      return { problem, settings: true, action: "app",
        message: "Location is blocked for this app. Open Settings, allow Location for HiTech BIMS, or choose "
          + "the pickup point another way." };
    case "services_off":
      return { problem, settings: true, action: "location",
        message: "Location is switched off on this phone. Turn it on in the phone's settings, or choose the "
          + "pickup point another way." };
    case "timeout":
      return { problem, settings: false, action: null,
        message: "Getting your location took too long. Move to open sky and try again, or choose the pickup "
          + "point another way." };
    case "stale":
      return { problem, settings: false, action: null,
        message: "The phone offered an old location, so it was not used. Try again, or choose the pickup point "
          + "another way." };
    case "impossible":
      return { problem, settings: false, action: null,
        message: "The phone gave a location that cannot be right. Try again, or choose the pickup point another way." };
    default:
      return { problem: "unavailable", settings: false, action: null,
        message: "This phone could not get a location. Check that Location is on, or choose the pickup point "
          + "another way." };
  }
}

/** The failure to report from what Android said about permission and the Location switch. */
export function permissionProblem(
  permission: { status: string; canAskAgain: boolean }, servicesOn: boolean,
): GpsProblem | null {
  if (permission.status !== "granted") return permission.canAskAgain ? "denied" : "blocked";
  return servicesOn ? null : "services_off";
}

// ---- reading the server's answers -------------------------------------------------------------------

/** A farm whose recorded position the router moved a long way, or refused. The figure beside it is unverified. */
export const needsCheck = (row: { snap_status?: string } | null | undefined) =>
  row?.snap_status === "review" || row?.snap_status === "rejected" || row?.snap_status === "invalid";

export interface Nearest { id: number; verified: boolean; closerUnverified: number[] }

/**
 * The farm to call nearest: the shortest road distance among farms whose position checked out. When none
 * did, the shortest of the rest, marked unverified. A farm no road reaches is never nearest.
 */
export function nearestRow(rows: CompareRow[]): Nearest | null {
  const reached = rows.filter((r) => r.distance_km !== null && r.distance_km !== undefined);
  const shortest = (list: CompareRow[]) =>
    [...list].sort((a, b) => (a.distance_km as number) - (b.distance_km as number))[0] ?? null;
  const sure = shortest(reached.filter((r) => !needsCheck(r)));
  if (sure) {
    return { id: sure.id, verified: true,
             closerUnverified: reached.filter((r) => needsCheck(r)
               && (r.distance_km as number) < (sure.distance_km as number)).map((r) => r.id) };
  }
  const any = shortest(reached);
  return any ? { id: any.id, verified: false, closerUnverified: [] } : null;
}

/** Said under the figures, so an estimate is never read as a road distance. */
export function basisLine(answer: { basis: string; provider: string; estimate_reason?: string }): string {
  if (answer.basis === "road") return `Road distance${answer.provider ? ` (${answer.provider})` : ""}, no live traffic.`;
  return `Straight-line estimate, not a road distance. ${answer.estimate_reason || "The routing service was not reached."}`;
}

export const isEstimate = (answer: { basis: string } | null | undefined) => !!answer && answer.basis !== "road";

/**
 * " · 1 h 5 min" for a road answer, nothing at all when the server sent no time. A straight-line
 * estimate has a distance but no travel time (the server leaves it out), so the screen shows the
 * distance alone rather than "0 min" or a made-up figure.
 */
export const timePart = (minutes: number | null | undefined, format: (m: number) => string): string =>
  minutes === null || minutes === undefined ? "" : ` · ${format(minutes)}`;

/** The rows a person asked to see, nearest road first. */
export function visibleRows(rows: CompareRow[], withinKm: number | null): CompareRow[] {
  return rows.filter((r) => withinKm === null || (r.distance_km !== null && r.distance_km <= withinKm));
}

/** "Within 25 km" box: blank means any distance; anything that is not a positive number is refused. */
export function parseWithin(text: string): { ok: true; value: number | null } | { ok: false } {
  const t = text.trim();
  if (!t) return { ok: true, value: null };
  const n = Number(t);
  return Number.isFinite(n) && n > 0 ? { ok: true, value: n } : { ok: false };
}

/** Farms filtered by the search box, on name or code. */
export function searchFarms<T extends { name: string; code: string }>(farms: T[], term: string): T[] {
  const t = term.trim().toLowerCase();
  return t ? farms.filter((f) => `${f.name} ${f.code}`.toLowerCase().includes(t)) : farms;
}

// ---- keeping late answers out ---------------------------------------------------------------------------

/**
 * A counter that goes up whenever the screen is cleared or the pickup point changes. A request notes the
 * number when it starts and hands it back when it finishes; if the number has moved on, the answer is for
 * a screen that is gone and is dropped.
 */
export function makeEpoch() {
  let now = 0;
  return {
    current: () => now,
    bump: () => { now += 1; return now; },
    isCurrent: (ticket: number) => ticket === now,
  };
}

/** What the screen holds that Clear would take away. Used to switch the button off when there is nothing. */
export interface FinderWork {
  pickup: unknown; chosen: number; term: string; branch: string; within: string; coords: string;
  address: string; single: unknown; compared: unknown; notice: unknown; pickedFarm: unknown;
}
export function hasWork(w: FinderWork): boolean {
  return !!(w.pickup || w.chosen || w.term.trim() || w.branch || w.within.trim() || w.coords.trim()
    || w.address.trim() || w.single || w.compared || w.notice || w.pickedFarm);
}

/** Ten or more hand-ticked farms, or coordinates typed but not applied, are worth a question before Clear. */
export const CONFIRM_FARMS = 10;
export function lossWorthAsking(chosen: number, typedNotApplied: boolean): string[] {
  const lost: string[] = [];
  if (typedNotApplied) lost.push("the coordinates you typed have not been applied");
  if (chosen >= CONFIRM_FARMS) lost.push(`${chosen} ticked farms will be unticked`);
  return lost;
}

/** Runs a request and says whether its answer is still wanted when it lands. */
export type Guarded<T> =
  | { stale: true }
  | { stale: false; ok: true; value: T }
  | { stale: false; ok: false; error: unknown };

export async function guarded<T>(
  epoch: { current(): number; isCurrent(ticket: number): boolean }, task: () => Promise<T>,
): Promise<Guarded<T>> {
  const ticket = epoch.current();
  try {
    const value = await task();
    return epoch.isCurrent(ticket) ? { stale: false, ok: true, value } : { stale: true };
  } catch (error) {
    return epoch.isCurrent(ticket) ? { stale: false, ok: false, error } : { stale: true };
  }
}

/** What went wrong with a call to the server, in words for the person holding the phone. */
export interface Failure { kind: "offline" | "limit" | "refused" | "no_access" | "server" | "unknown"; message: string }

export function describeFailure(error: unknown, doing = "That"): Failure {
  const e = (error ?? {}) as { code?: string; status?: number; message?: string };
  const said = (e.message || "").trim();
  if (e.code === "network_error" || e.code === "timeout" || e.status === undefined && !said) {
    return { kind: "offline",
             message: `${doing} needs the server and the phone could not reach it. Check the connection and try `
               + "again; nothing was saved or queued." };
  }
  if (e.status === 429) {
    return { kind: "limit",
             message: "Too many distance requests just now. Wait a minute, then try again." };
  }
  if (e.status === 403 || e.status === 401) {
    return { kind: "no_access", message: said || "You do not have access to this." };
  }
  if (e.status === 400 || e.status === 422) {
    return { kind: "refused", message: said || `${doing} could not be worked out for those inputs.` };
  }
  if (e.status !== undefined && e.status >= 500) {
    return { kind: "server",
             message: said || "The server had a problem working that out. Try again in a moment." };
  }
  return { kind: "unknown", message: said || `${doing} did not work. Try again.` };
}

// ---- one honest fix from the phone --------------------------------------------------------------------

export interface LocateDeps {
  getPermission(): Promise<{ status: string; canAskAgain: boolean }>;
  requestPermission(): Promise<{ status: string; canAskAgain: boolean }>;
  servicesEnabled(): Promise<boolean>;
  /** A fresh reading, never the last one the phone remembers. */
  currentPosition(): Promise<{ latitude: number; longitude: number; accuracy: number | null; timestamp: number }>;
  now(): number;
  timeoutMs: number;
  /**
   * Said in plain words before the phone's own permission dialog is shown; false means "not now", and
   * then nothing is asked and nothing is read.
   */
  explain?(): Promise<boolean>;
}

export type Located =
  | { ok: true; point: FinderPoint; accuracy: number | null }
  | { ok: false; problem: GpsProblem };

/**
 * Asks for permission only here (the person chose My Location), tells denied, blocked and Location-off
 * apart, and refuses an old or impossible reading rather than quietly using it.
 */
export async function locateOnce(d: LocateDeps): Promise<Located> {
  try {
    let permission = await d.getPermission();
    if (permission.status !== "granted" && permission.canAskAgain) {
      if (d.explain && !(await d.explain())) return { ok: false, problem: "cancelled" };
      permission = await d.requestPermission();
    }
    const problem = permissionProblem(permission, permission.status === "granted" ? await d.servicesEnabled() : true);
    if (problem) return { ok: false, problem };

    let timer: ReturnType<typeof setTimeout> | undefined;
    const slow = new Promise<"slow">((resolve) => { timer = setTimeout(() => resolve("slow"), d.timeoutMs); });
    const fix = await Promise.race([d.currentPosition(), slow]).finally(() => timer && clearTimeout(timer));
    if (fix === "slow") return { ok: false, problem: "timeout" };
    if (!fixIsFresh(fix.timestamp, d.now())) return { ok: false, problem: "stale" };
    if (!validPoint(fix.latitude, fix.longitude)) return { ok: false, problem: "impossible" };
    return { ok: true, point: { latitude: round6(fix.latitude), longitude: round6(fix.longitude) },
             accuracy: fix.accuracy ?? null };
  } catch {
    return { ok: false, problem: "unavailable" };
  }
}

/** Metres, said plainly: "about 8 m" or "about 1.2 km". */
export function accuracyLabel(metres: number | null | undefined): string {
  if (metres === null || metres === undefined || !Number.isFinite(metres)) return "";
  return metres >= 1000 ? `about ${(metres / 1000).toFixed(1)} km` : `about ${Math.round(metres)} m`;
}

/** Poor enough that the pickup should be checked on the map before it is trusted. */
export const POOR_ACCURACY_M = 100;

/** [south, west, north, east]: true when the point lies outside where the road service has data. */
export function outsideCoverage(point: FinderPoint, box: number[] | null | undefined): boolean {
  if (!box || box.length !== 4) return false;
  const [s, w, n, e] = box;
  return point.latitude < s || point.latitude > n || point.longitude < w || point.longitude > e;
}

export function directionsLink(from: FinderPoint, to: FinderPoint): string {
  return "https://www.google.com/maps/dir/?api=1&travelmode=driving"
    + `&origin=${from.latitude},${from.longitude}&destination=${to.latitude},${to.longitude}`;
}
