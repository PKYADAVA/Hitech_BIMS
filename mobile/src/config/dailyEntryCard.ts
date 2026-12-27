import { Row } from "@/api/types";
import { formatDate, formatNumber, isEmpty } from "@/utils/format";
import type { CardView } from "./catalog";

const text = (value: unknown) => (isEmpty(value) ? "" : String(value));
const count = (value: unknown) => (isEmpty(value) ? "" : formatNumber(value));

/**
 * How far from the farm the entry was made, once the company has the Daily
 * Entry geofence on. "Away" marks one saved from beyond the allowed distance.
 */
export function fromFarm(r: Row): string {
  if (r.gps_reason === "farm_no_position") return "Farm position not on file";
  const metres = r.distance_from_farm_m;
  const away = r.away_from_farm === true;
  const far = isEmpty(metres)
    ? ""
    : Number(metres) >= 1000
      ? `${(Number(metres) / 1000).toFixed(1)} km`
      : `${Number(metres)} m`;
  const why =
    r.gps_reason === "poor_accuracy" ? "poor GPS accuracy"
    : r.gps_reason === "no_gps" ? "no position"
    : "Away";
  if (!far) return away ? `Away (${why === "Away" ? "no position" : why})` : "";
  return away ? `${far} (${why})` : far;
}

export function entryPictures(r: Row): NonNullable<CardView["pictures"]> {
  const files = (Array.isArray(r.files) ? r.files : []) as { url?: string; label?: string }[];
  return files.filter((f) => f.url).map((f) => ({ url: String(f.url), label: f.label || "Attachment" }));
}

/**
 * One day on the Daily Entries list, under its farm and batch heading: the web
 * register's columns. Remarks and who entered it are left to View.
 */
export function dailyEntryCard(r: Row): CardView {
  const fields: [label: string, value: string][] = [];
  for (const slot of [1, 2]) {
    const feed = text(r[`feed_${slot}_label`]);
    if (!feed && !Number(r[`feed_${slot}_qty`])) continue;
    fields.push([`Feed ${slot}`, feed], [`Qty ${slot} (kg)`, count(r[`feed_${slot}_qty`])]);
  }

  // The day's diseases, when any were noted — the web register's two columns.
  fields.push(["Disease", text(r.diseases)], ["Disease Remarks", text(r.disease_remarks)]);
  fields.push(["From Farm", fromFarm(r)]);

  const figures: [string, string][] = [
    ["Age", count(r.age_days)],
    ["Mortality", count(r.mortality)],
    ["Culls", count(r.culls)],
  ];

  return {
    title: text(r.entry_no) || `Entry #${r.id}`,
    subtitle: isEmpty(r.date) ? undefined : formatDate(r.date),
    trailing: Number(r.avg_weight_gms)
      ? { value: formatNumber(r.avg_weight_gms), caption: "Avg Wt (g)" }
      : undefined,
    fields: fields
      .filter(([, value]) => value !== "")
      .map(([label, value]) => ({ label, value })),
    figures: figures.filter(([, value]) => value !== ""),
    pictures: entryPictures(r),
  };
}

/**
 * A flock's heading on the Daily Entries list. The farm is the title, so a
 * long farm name wraps instead of hiding the batch behind a cut-off; the batch
 * leads the line under it.
 */
export function dailyEntryGroupTitle(r: Row): string {
  return text(r.farm_label) || text(r.batch_label) || `Entry #${r.id}`;
}

/** The batch label ends with its farm in brackets, which the heading above
 *  already says; drop it when it only repeats that farm. */
function withoutFarm(batch: string, farm: string): string {
  const m = batch.match(/^(.*?)\s*\(([^)]*)\)\s*$/);
  if (!m || !farm.toLowerCase().includes(m[2].trim().toLowerCase())) return batch;
  return m[1].trim();
}

/** Batch, how many days are listed, the last day, and the totals worth a glance. */
export function dailyEntryGroupSubtitle(rows: Row[]): string {
  const last = rows[rows.length - 1];
  const sum = (f: (r: Row) => number) => rows.reduce((t, r) => t + (f(r) || 0), 0);
  const mortality = sum((r) => Number(r.mortality));
  const feed = sum((r) => Number(r.feed_1_qty) + Number(r.feed_2_qty));
  const batch = withoutFarm(text(last.batch_label), text(last.farm_label)) || "No Active Batch";
  return [
    batch,
    `${rows.length} ${rows.length === 1 ? "day" : "days"}`,
    `to ${formatDate(last.date)}`,
    mortality ? `${formatNumber(mortality)} mort` : "",
    feed ? `${formatNumber(Math.round(feed))} kg feed` : "",
  ].filter(Boolean).join(" · ");
}
