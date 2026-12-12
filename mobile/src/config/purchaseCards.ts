import { Row } from "@/api/types";
import { formatDate, formatMoney, formatNumber, isEmpty } from "@/utils/format";
import type { CardView } from "./catalog";

/**
 * The purchase registers: each card carries the web list's columns that were
 * filled in, under the web's headings. Remarks are left to View.
 */

const text = (value: unknown) => (isEmpty(value) ? "" : String(value));
const count = (value: unknown) => (isEmpty(value) || Number(value) === 0 ? "" : formatNumber(value));
const money = (value: unknown) => (isEmpty(value) ? "" : formatMoney(value));

function card(
  r: Row,
  title: string,
  amount: unknown,
  fields: [label: string, value: string][],
): CardView {
  const files = (Array.isArray(r.files) ? r.files : []) as { url?: string; label?: string }[];
  return {
    title,
    subtitle: isEmpty(r.date) ? undefined : formatDate(r.date),
    trailing: isEmpty(amount) ? undefined : { value: formatMoney(amount), caption: "Amount" },
    fields: fields.filter(([, value]) => value !== "").map(([label, value]) => ({ label, value })),
    pictures: files.filter((f) => f.url).map((f) => ({ url: String(f.url), label: f.label || "Attachment" })),
  };
}

export const generalPurchaseCard = (r: Row) =>
  card(r, text(r.purchase_no) || `Purchase #${r.id}`, r.net_amount, [
    ["Invoice", text(r.bill_no)],
    ["Supplier", text(r.supplier_name)],
    ["Item", text(r.item_names)],
    ["Quantity", count(r.quantity)],
    ["Bags", count(r.no_of_bags)],
    ["Price", money(r.avg_rate)],
    ["Farm/Warehouse", text(r.farm_warehouse_names)],
    ["Flock/Batch", text(r.batch_no)],
    ["Vehicle", text(r.vehicle_no)],
    ["Driver", text(r.driver_name)],
  ]);

export const chicksPurchaseCard = (r: Row) =>
  card(r, text(r.purchase_no) || `Purchase #${r.id}`, r.net_amount, [
    ["Invoice", text(r.bill_no)],
    ["Supplier", text(r.supplier_name)],
    ["Item", text(r.item_name)],
    ["Quantity", count(r.quantity)],
    ["Price", money(r.avg_rate)],
    ["Farm/Warehouse", text(r.farm_warehouse_names)],
  ]);

export const supplierPaymentCard = (r: Row) =>
  card(r, text(r.payment_no) || `Payment #${r.id}`, r.amount, [
    ["Supplier", text(r.supplier_name)],
    ["Mode", text(r.mode)],
    ["Method", text(r.method)],
  ]);

export const supplierNoteCard = (r: Row) =>
  card(r, text(r.note_no) || `Note #${r.id}`, r.amount, [
    ["Supplier", text(r.supplier_name)],
    ["Against Bill / DC No.", text(r.against_bill)],
    ["Account", text(r.account_name)],
    ["Sector", text(r.sector_name)],
  ]);

/** The web Supplier list's columns. */
export const supplierCard = (r: Row): CardView => ({
  title: text(r.name) || text(r.code) || `Supplier #${r.id}`,
  subtitle: text(r.code) || undefined,
  fields: ([
    ["SMS/WhatsApp No", text(r.mobile)],
    ["Party Type", text(r.contact_type)],
    ["Party Category", text(r.party_category)],
    ["Credit Limit", isEmpty(r.credit_limit) ? "" : formatMoney(r.credit_limit)],
    ["State of Supply", text(r.state)],
  ] as [string, string][]).filter(([, value]) => value !== "").map(([label, value]) => ({ label, value })),
});
