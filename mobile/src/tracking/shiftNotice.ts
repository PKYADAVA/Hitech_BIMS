/**
 * What the phone's shift notification says.
 *
 * Android makes a running location service keep a notification up. It is worded
 * as the attendance status it is: the shift is active, since what time, and how
 * to end it — nothing that reads as a feed of where someone is, and never a
 * coordinate, a distance or a route. The collection itself, the permission
 * prompts and the server's checks are untouched by this wording.
 */

export const SHIFT_TITLE = "HiTech Farms ERP";

/** "9:12 AM", in the phone's own time zone. */
export function clockText(at: number): string {
  const d = new Date(at);
  const h = d.getHours();
  const m = String(d.getMinutes()).padStart(2, "0");
  return `${h % 12 || 12}:${m} ${h < 12 ? "AM" : "PM"}`;
}

/** The one line shown while the shift is running. */
export function shiftActiveBody(since: number): string {
  return `SHIFT ACTIVE · Punched in ${clockText(since)} · Present`;
}

/** Shown once when the shift ends, as its own ordinary notification. */
export const SHIFT_COMPLETED = { title: SHIFT_TITLE, body: "SHIFT COMPLETED – Thank you." };
