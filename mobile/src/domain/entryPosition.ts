/**
 * What a position reading adds to an entry the company holds to a distance
 * from the farm (Users > GPS Restriction). One place, so every screen that
 * sends a position sends the same fields the server's check reads.
 */

/** The parts of a reading the entry carries. Matches `CapturedPoint` in capture.ts. */
export interface PositionReading {
  latitude: string;
  longitude: string;
  /** Metres, as the device reported it. */
  accuracy?: string;
  /** When the device took the fix (ISO), not when the entry is saved. */
  takenAt?: string;
  /** Android's own flag that a mock-location app supplied the fix. */
  mocked?: boolean;
}

/** The fields to send with an entry. Nothing at all when there is no reading,
 *  so the server decides what a missing position means under the rule. */
export function positionFields(point: PositionReading | null | undefined): Record<string, string> {
  if (!point) return {};
  return {
    entry_latitude: point.latitude,
    entry_longitude: point.longitude,
    entry_accuracy_m: point.accuracy ?? "",
    entry_position_at: point.takenAt ?? "",
    entry_mocked: point.mocked ? "true" : "",
  };
}

/** One transaction id per saved row, stable across retries of the same save. */
export function rowTransactionId(base: string, number: number): string {
  return `${base}-${number}`;
}

/** The server's "this farm has no position on file" notice, split into what is
 *  wrong (its first sentence) and what to do about it (the rest). */
export function splitNotice(text: string): { headline: string; steps: string } {
  const cut = text.indexOf(". ");
  if (cut <= 0) return { headline: text, steps: "" };
  return { headline: text.slice(0, cut + 1), steps: text.slice(cut + 2) };
}

export const NOTICE_TITLE = "Farm location not recorded";
