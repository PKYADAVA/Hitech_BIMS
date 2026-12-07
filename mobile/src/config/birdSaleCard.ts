import { Row } from "@/api/types";
import { formatDate, formatMoney, formatNumber, isEmpty } from "@/utils/format";
import type { CardView } from "./catalog";

/** A figure left at zero was not filled in. */
const figure = (value: unknown) =>
  isEmpty(value) || Number(value) === 0 ? "" : formatNumber(value);

const text = (value: unknown) => (isEmpty(value) ? "" : String(value));

const SALE_TYPES: Record<string, string> = { customer: "Customer Sale", farmer: "Farmer Sale" };

/**
 * One lifting on the Bird Sales list: every detail that was filled in, apart from Remarks and
 * who entered it and when, which are left to View.
 */
export function birdSaleCard(r: Row): CardView {
  const saleType = text(r.sale_type);
  const farm = text(r.farm_label);
  // The batch is labelled "FARM-2 (Farm name)"; the farm is already on the line.
  const batch = text(r.batch_label).replace(/\s*\(.*\)\s*$/, "");
  const supervisor = text(r.lifting_supervisor_label) || text(r.lifting_supervisor_other);
  const roundOff = figure(r.round_off);
  const place = text(r.lift_place)
    || (!isEmpty(r.lift_latitude) && !isEmpty(r.lift_longitude)
      ? `${r.lift_latitude}, ${r.lift_longitude}`
      : "");

  // The web register's column names, in the order a lifting is read.
  const fields: [label: string, value: string][] = [
    [text(r.customer_label) || !text(r.farmer_label) ? "Customer" : "Farmer",
      text(r.customer_label) || text(r.farmer_label)],
    ["Farm", farm],
    ["Batch", batch],
    ["Doc No.", text(r.doc_no)],
    ["Vehicle", text(r.vehicle)],
    ["Driver", text(r.driver)],
    ["Lifting Supervisor", supervisor],
    ["Round Off", roundOff],
    ["Lifting Place", place],
  ];

  const figures: [string, string][] = [
    ["Birds", figure(r.birds)],
    ["Net Wt. (kg)", figure(r.net_weight)],
    ["Avg Wt. (kg)", figure(r.avg_weight)],
    ["Rate / kg", figure(r.rate)],
  ];

  const files = (Array.isArray(r.files) ? r.files : []) as { url?: string; label?: string }[];

  return {
    title: text(r.sale_no) || `Sale #${r.id}`,
    subtitle: isEmpty(r.date) ? undefined : formatDate(r.date),
    trailing: isEmpty(r.amount) ? undefined : { value: formatMoney(r.amount), caption: "Amount" },
    badge: saleType ? { label: SALE_TYPES[saleType] ?? saleType, tone: "info" } : undefined,
    fields: fields
      .filter(([, value]) => value !== "")
      .map(([label, value]) => ({ label, value })),
    figures: figures.filter(([, value]) => value !== ""),
    pictures: files.filter((f) => f.url).map((f) => ({ url: String(f.url), label: f.label || "Photo" })),
  };
}
