import { Row } from "@/api/types";
import { formatDate, formatMoney, formatNumber, isEmpty } from "@/utils/format";
import type { CardView } from "./catalog";

/**
 * The sales registers: each card carries the web list's columns that were
 * filled in, under the web's headings. Remarks are left to View.
 */

const text = (value: unknown) => (isEmpty(value) ? "" : String(value));
const count = (value: unknown) => (isEmpty(value) || Number(value) === 0 ? "" : formatNumber(value));

function card(
  r: Row,
  title: string,
  amount: unknown,
  caption: string,
  fields: [label: string, value: string][],
): CardView {
  const files = (Array.isArray(r.files) ? r.files : []) as { url?: string; label?: string }[];
  return {
    title,
    subtitle: isEmpty(r.date) ? undefined : formatDate(r.date),
    trailing: isEmpty(amount) ? undefined : { value: formatMoney(amount), caption },
    fields: fields.filter(([, value]) => value !== "").map(([label, value]) => ({ label, value })),
    pictures: files.filter((f) => f.url).map((f) => ({ url: String(f.url), label: f.label || "Attachment" })),
  };
}

export const salesInvoiceCard = (r: Row): CardView => ({
  ...card(r, text(r.invoice_no) || `Invoice #${r.id}`, r.net_amount, "Grand Total", [
    ["Type", text(r.transaction_type)],
    ["Customer", text(r.customer_name)],
    ["Reference No.", text(r.reference_no)],
    ["Items", count(r.total_items)],
  ]),
  badge: r.is_active === false ? { label: "Inactive", tone: "neutral" } : undefined,
});

export const salesReceiptCard = (r: Row) =>
  card(r, text(r.receipt_no) || `Receipt #${r.id}`, r.amount, "Amount", [
    ["Customer", text(r.customer_name)],
    ["Mode", text(r.mode)],
    ["Method", text(r.receipt_account_name)],
  ]);

export const customerNoteCard = (r: Row) =>
  card(r, text(r.note_no) || `Note #${r.id}`, r.amount, "Amount", [
    ["Customer", text(r.customer_name)],
    ["Against Bill / DC No.", text(r.against_bill)],
    ["Account", text(r.account_name)],
    ["Sector", text(r.sector_name)],
  ]);

/** The web Customer list's columns, with the ledger balance as the card's figure. */
export const customerCard = (r: Row): CardView => {
  // An older server sends no balance, and then none is shown rather than a false zero.
  const owed = Number(r.ledger_credit) ? `${formatMoney(r.ledger_credit)} Cr`
    : isEmpty(r.ledger_debit) ? "" : `${formatMoney(r.ledger_debit)} Dr`;
  return {
    title: text(r.name) || text(r.code) || `Customer #${r.id}`,
    subtitle: text(r.code) || undefined,
    trailing: owed ? { value: owed, caption: "Ledger Balance" } : undefined,
    fields: ([
      ["SMS/WhatsApp No", text(r.mobile)],
      ["Party Type", text(r.contact_type)],
      ["Party Category", text(r.party_category)],
      ["Customer Group", text(r.customer_group_label)],
      ["Credit Limit", isEmpty(r.credit_limit) ? "" : formatMoney(r.credit_limit)],
      ["State of Supply", text(r.state)],
    ] as [string, string][]).filter(([, value]) => value !== "").map(([label, value]) => ({ label, value })),
  };
};
