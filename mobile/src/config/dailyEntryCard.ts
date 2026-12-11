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
