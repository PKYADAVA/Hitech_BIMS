/** Small rules for Route History and Route & Visit Reports, kept apart so they can be tested. */
import type { BadgeTone } from "@/components/ui";

/** The badge colour the web table gives a round's status. */
export function statusTone(status: string): BadgeTone {
  if (status === "completed") return "success";
  if (status === "started") return "info";
  if (status === "cancelled") return "neutral";
  return "brand";
}

/** "12.5 km", with "(est.)" when it is a straight-line figure rather than a road distance. */
export function distanceText(km: number, estimated: boolean): string {
  return `${Number(km).toFixed(1)} km${estimated ? " (est.)" : ""}`;
}

/** How many filters are set, for the Filters button. */
export function setFilters(values: object, ignore: string[] = []): number {
  return Object.entries(values).filter(([key, value]) => !ignore.includes(key) && value !== "").length;
}

/** The supervisors a branch choice leaves in the list; every one when no branch is chosen. */
export function supervisorsOf<T extends { branch_id: number | null }>(all: T[], branch: string): T[] {
  return branch ? all.filter((s) => String(s.branch_id) === branch) : all;
}

/** A report row as label / value pairs, for a card on a narrow screen. */
export function rowPairs(
  columns: string[], row: (string | null)[],
): { label: string; value: string }[] {
  return columns.map((label, i) => ({
    label, value: row[i] === null || row[i] === undefined || row[i] === "" ? "—" : String(row[i]),
  }));
}

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

/** The week as seven bars, Sunday first, with 0 for a day nobody visited; the server numbers Sunday 1. */
export function weekdayBars(counts: Record<string, number>): { label: string; value: number }[] {
  return WEEKDAYS.map((label, i) => ({ label, value: counts[String(i + 1)] ?? 0 }));
}

/** The latest `limit` days as bars labelled dd/mm, oldest first (the server sends them oldest first). */
export function dailyBars(
  days: { date: string; count: number }[], limit = 14,
): { label: string; value: number }[] {
  return days.slice(-limit).map((d) => ({ label: `${d.date.slice(8, 10)}/${d.date.slice(5, 7)}`, value: d.count }));
}

/** The duration buckets in their natural order, as bars. */
export function bucketBars(buckets: Record<string, number>): { label: string; value: number }[] {
  return Object.entries(buckets).map(([label, value]) => ({ label, value }));
}

/** A list with the item at `index` moved one place up (-1) or down (1); the same list at either end. */
export function moveItem<T>(list: T[], index: number, step: -1 | 1): T[] {
  const to = index + step;
  if (index < 0 || index >= list.length || to < 0 || to >= list.length) return list;
  const next = list.slice();
  [next[index], next[to]] = [next[to], next[index]];
  return next;
}

/** A list without the item at `index`. */
export function dropItem<T>(list: T[], index: number): T[] {
  return list.filter((_, i) => i !== index);
}

/** Why an edited round cannot be saved yet, or "" when it can: it needs a name and at least one farm. */
export function editProblem(name: string, farmCount: number): string {
  if (!name.trim()) return "Give the route a name.";
  if (name.trim().length > 150) return "The name is too long.";
  if (farmCount < 1) return "A route needs at least one farm.";
  return "";
}
