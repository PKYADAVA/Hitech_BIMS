import { Row } from "@/api/types";
import { formatDate, formatNumber, isEmpty } from "@/utils/format";
import type { CardView } from "./catalog";
import { entryPictures } from "./dailyEntryCard";

const text = (value: unknown) => (isEmpty(value) ? "" : String(value));
const count = (value: unknown) => (isEmpty(value) ? "" : formatNumber(value));

/** One line on the Medicine & Vaccine list: the web register's columns, with the farm. */
export function medicineCard(r: Row): CardView {
  const fields: [label: string, value: string][] = [
    ["Farm", text(r.farm_label)],
    // The batch is labelled "FARM-2 (Farm name)"; the farm is already on the line.
    ["Batch", text(r.batch_label).replace(/\s*\(.*\)\s*$/, "")],
    ["Med / Vac", text(r.item_label)],
  ];

  const figures: [string, string][] = [
    ["Age", count(r.age_days)],
    ["Stock", count(r.stock)],
  ];

  return {
    title: text(r.entry_no) || `Entry #${r.id}`,
    subtitle: isEmpty(r.date) ? undefined : formatDate(r.date),
    trailing: isEmpty(r.qty) ? undefined : { value: formatNumber(r.qty), caption: "Quantity" },
    fields: fields
      .filter(([, value]) => value !== "")
      .map(([label, value]) => ({ label, value })),
    figures: figures.filter(([, value]) => value !== ""),
    pictures: entryPictures(r),
  };
}
