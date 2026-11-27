/** What a position reading means to a Layer entry - no phone API here, so it can be tested on its own. */

export interface EntryPoint {
  latitude: number;
  longitude: number;
  accuracy: number | null;
  /** When the phone read it (ISO), kept even if the entry is sent hours later. */
  at: string;
}

/** The extra values a new entry carries. */
export function pointFields(point: EntryPoint | null): Record<string, string> {
  if (!point) return {};
  const out: Record<string, string> = {
    entry_latitude: String(point.latitude),
    entry_longitude: String(point.longitude),
    entry_located_at: point.at,
  };
  if (point.accuracy !== null) out.entry_accuracy = String(Math.round(point.accuracy * 10) / 10);
  return out;
}

export function pointText(point: EntryPoint): string {
  const near = point.accuracy === null ? "" : ` (within ${Math.round(point.accuracy)} m)`;
  return `${point.latitude.toFixed(5)}, ${point.longitude.toFixed(5)}${near}`;
}

/** A farm's or unit's own coordinates, to the precision the ERP keeps. */
export const coordinate = (value: number): string => value.toFixed(6);

/** Wait for a reading still being taken, but never hold up a save for long. */
export function soon<T>(pending: Promise<T | null> | null, ms: number): Promise<T | null> {
  if (!pending) return Promise.resolve(null);
  return new Promise((resolve) => {
    const timer = setTimeout(() => resolve(null), ms);
    pending.then(
      (value) => { clearTimeout(timer); resolve(value); },
      () => { clearTimeout(timer); resolve(null); });
  });
}
