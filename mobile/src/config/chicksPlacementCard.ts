import { Row } from "@/api/types";
import { formatDate, formatMoney, formatNumber, isEmpty } from "@/utils/format";
import type { CardView } from "./catalog";

const text = (value: unknown) => (isEmpty(value) ? "" : String(value));
const count = (value: unknown) => (isEmpty(value) ? "" : formatNumber(value));

/**
 * One placement on the Chicks Placement list: the web register's columns that
 * were filled in, with the vehicle and driver. Remarks is left to View.
 */
export function chicksPlacementCard(r: Row): CardView {
  const quantity = Number(r.quantity) || 0;
  const rate = Number(r.rate) || 0;

  const fields: [label: string, value: string][] = [
    ["To Farm", text(r.to_farm_label)],
    // The batch is labelled "FARM-2 (Farm name)"; the farm is already on the line.
    ["Batch", text(r.to_batch_label).replace(/\s*\(.*\)\s*$/, "")],
    ["From Warehouse", text(r.from_warehouse_label)],
    ["Source Hatchery / Supplier", text(r.source_name)],
    ["Item", text(r.item_label)],
    ["DC No.", text(r.dc_no)],
    ["Vehicle", text(r.vehicle_no)],
    ["Driver", text(r.driver_name)],
    ["Rate", rate ? formatMoney(rate) : ""],
    ["Amount", quantity * rate ? formatMoney(quantity * rate) : ""],
  ];

  // The count that was ordered and where it went short on the way.
  const figures: [string, string][] = [
    ["Ordered", count(r.chicks_ordered)],
    ["Transit Mort.", count(r.transit_mortality)],
    ["Shortage", count(r.shortage)],
    ["Culls", count(r.culls)],
  ];

  const files = (Array.isArray(r.files) ? r.files : []) as { url?: string; label?: string }[];

  return {
    title: text(r.trnum) || `Placement #${r.id}`,
    subtitle: isEmpty(r.date) ? undefined : formatDate(r.date),
    trailing: isEmpty(r.quantity) ? undefined : { value: formatNumber(r.quantity), caption: "Placed" },
    fields: fields
      .filter(([, value]) => value !== "")
      .map(([label, value]) => ({ label, value })),
    figures: figures.filter(([, value]) => value !== ""),
    pictures: files.filter((f) => f.url).map((f) => ({ url: String(f.url), label: f.label || "Attachment" })),
  };
}
