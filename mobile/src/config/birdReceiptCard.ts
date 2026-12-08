import { Row } from "@/api/types";
import { formatDate, formatMoney, isEmpty } from "@/utils/format";
import type { CardView } from "./catalog";

const text = (value: unknown) => (isEmpty(value) ? "" : String(value));

/**
 * One receipt on the Bird Receipt list: the web register's columns that were
 * filled in. Remarks and who entered it and when are left to View, as on the
 * Bird Sales list.
 */
export function birdReceiptCard(r: Row): CardView {
  const farmer = r.sale_type === "farmer";

  const fields: [label: string, value: string][] = [
    [farmer ? "Farmer" : "Customer", text(farmer ? r.farmer_label : r.customer_label)],
    ["Balance", text(r.balance)],
    ["Location", text(r.location_label)],
    ["Mode", text(r.mode)],
    ["Method", text(r.receipt_account_label)],
    ["Reference", text(r.reference_no)],
  ];

  const files = (Array.isArray(r.files) ? r.files : []) as { url?: string; label?: string }[];

  return {
    title: text(r.receipt_no) || `Receipt #${r.id}`,
    subtitle: isEmpty(r.date) ? undefined : formatDate(r.date),
    trailing: isEmpty(r.amount) ? undefined : { value: formatMoney(r.amount), caption: "Amount" },
    fields: fields
      .filter(([, value]) => value !== "")
      .map(([label, value]) => ({ label, value })),
    pictures: files.filter((f) => f.url).map((f) => ({ url: String(f.url), label: f.label || "Payment proof" })),
  };
}
