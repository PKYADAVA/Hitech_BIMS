import { Row } from "@/api/types";
import { formatDate, formatMoney, isEmpty } from "@/utils/format";
import type { CardView } from "./catalog";

const text = (value: unknown) => (isEmpty(value) ? "" : String(value));
const date = (value: unknown) => (isEmpty(value) ? "" : formatDate(value));

const filled = (fields: [label: string, value: string][]) =>
  fields.filter(([, value]) => value !== "").map(([label, value]) => ({ label, value }));

const pictures = (r: Row, fallback: string) =>
  ((Array.isArray(r.files) ? r.files : []) as { url?: string; label?: string }[])
    .filter((f) => f.url)
    .map((f) => ({ url: String(f.url), label: f.label || fallback }));

/**
 * One settlement on the Farmer Rearing Charges list: the web register's
 * columns that were filled in.
 */
export function gcSettlementCard(r: Row): CardView {
  return {
    title: text(r.settlement_code) || `Settlement #${r.id}`,
    subtitle: date(r.gc_date) || undefined,
    trailing: isEmpty(r.farmer_payable)
      ? undefined
      : { value: formatMoney(r.farmer_payable), caption: "GC Amount" },
    fields: filled([
      ["Farm", text(r.farm_label)],
      ["Batch", text(r.batch_label)],
      ["Start Date", date(r.start_date)],
      ["Liquidation Date", date(r.liquidation_date)],
      ["GC Closed Date", date(r.closed_date)],
      ["Grade", text(r.grade)],
    ]),
    pictures: pictures(r, "Attachment"),
  };
}

/**
 * One voucher on the GC Payment list. A voucher may pay several farmers, so
 * each column reads "Multiple" where its lines differ, as on the website.
 */
export function gcPaymentCard(r: Row): CardView {
  return {
    title: text(r.payment_no) || `Payment #${r.id}`,
    subtitle: date(r.date) || undefined,
    trailing: isEmpty(r.total_amount)
      ? undefined
      : { value: formatMoney(r.total_amount), caption: "Amount" },
    fields: filled([
      ["Farm", text(r.farm_summary)],
      ["Pay Type", text(r.pay_type_summary)],
      ["Mode", text(r.mode_summary)],
      ["Method", text(r.method_summary)],
      ["Reference", text(r.reference_summary)],
    ]),
    pictures: pictures(r, "Payment proof"),
  };
}
