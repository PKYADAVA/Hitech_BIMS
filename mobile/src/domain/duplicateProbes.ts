/**
 * What to ask the duplicate check for each document the phone can save.
 *
 * The website's check wants the few fields that say what an entry *is*. Here they are read off the
 * payload the screen is about to send, so the question is asked about exactly what would be saved,
 * not about a second copy of the form that could drift from it. Each mapper returns one probe per
 * line; a line that has not said enough (no date, no item) is left out, as the website leaves it out.
 */
import { Probe } from "@/api/duplicateCheck";

type Payload = Record<string, unknown>;
type Params = Probe["params"];

const text = (v: unknown): string => (v === undefined || v === null ? "" : String(v).trim());
const has = (v: unknown) => text(v) !== "";
const asList = (v: unknown): Payload[] => (Array.isArray(v) ? (v as Payload[]) : []);

/** A place as the check wants it: from_warehouse=3 or from_farm=7, whichever the type says. */
function place(prefix: string, type: unknown, id: unknown): Params {
  if (!has(id)) return {};
  return { [`${prefix}${text(type) === "farm" ? "farm" : "warehouse"}`]: text(id) };
}

/** Stock Transfer: one probe per row, or the row itself when a single transfer is being edited. */
function stockTransfer(payload: Payload, editId?: number | null): Probe[] {
  const rows = Array.isArray(payload.rows) ? asList(payload.rows) : [payload];
  return rows.filter((r) => has(r.item)).map((r) => ({
    key: "stock_transfer",
    exclude: editId,
    params: {
      date: text(r.date), item: text(r.item), quantity: text(r.quantity), dc_no: text(r.dc_no),
      ...place("from_", r.from_location_type, r.from_location_id),
      ...place("to_", r.to_location_type, r.to_location_id),
    },
  }));
}

/** Chicks Placement is a transfer onto a farm; its twin is found by farm, item and quantity. */
function chicksPlacement(payload: Payload, editId?: number | null): Probe[] {
  const rows = Array.isArray(payload.rows) ? asList(payload.rows) : [payload];
  return rows.filter((r) => has(r.item)).map((r) => ({
    key: "chicks_placement",
    exclude: editId,
    params: {
      date: text(r.date), to_farm: text(r.to_location_id), item: text(r.item),
      quantity: text(r.quantity), dc_no: text(r.dc_no),
    },
  }));
}

/** Medicine Transfer: a header between two places over item lines. */
function medicineTransfer(payload: Payload, editId?: number | null): Probe[] {
  return asList(payload.items).filter((it) => has(it.item)).map((it) => ({
    key: "medicine_transfer",
    exclude: editId,
    params: {
      date: text(payload.date), item: text(it.item), quantity: text(it.quantity), dc_no: text(payload.dc_no),
      ...place("from_", payload.from_location_type, payload.from_location_id),
      ...place("to_", payload.to_location_type, payload.to_location_id),
    },
  }));
}

/** Inventory Adjustment: one place on the header, Add/Deduct lines under it. */
function inventoryAdjustment(payload: Payload, editId?: number | null): Probe[] {
  return asList(payload.items).filter((it) => has(it.item)).map((it) => ({
    key: "inventory_adjustment",
    exclude: editId,
    params: {
      date: text(payload.date), item: text(it.item), quantity: text(it.quantity), bill_no: text(payload.bill_no),
      ...place("", payload.location_type, payload.location_id),
    },
  }));
}

/** Stock Issue and Stock Receive carry the place on each line. */
const locatedLines = (key: string) => (payload: Payload, editId?: number | null): Probe[] =>
  asList(payload.items).filter((it) => has(it.item)).map((it) => ({
    key,
    exclude: editId,
    params: {
      date: text(payload.date), item: text(it.item), quantity: text(it.quantity),
      ...place("", it.location_type, it.location_id),
    },
  }));

/**
 * Chicks Purchase: the amount is worked out on the server, so only the typed Bill No is compared
 * (with the supplier), which is the check the website makes first.
 */
function chicksPurchase(payload: Payload, editId?: number | null): Probe[] {
  if (!has(payload.bill_no)) return [];
  return [{
    key: "chicks_purchase",
    exclude: editId,
    params: { date: text(payload.date), supplier: text(payload.supplier), bill_no: text(payload.bill_no) },
  }];
}

/** Farmer GC Payment: one probe per payment line. */
function gcPayment(payload: Payload, editId?: number | null): Probe[] {
  return asList(payload.lines).filter((l) => has(l.farm)).map((l) => ({
    key: "gc_payment",
    exclude: editId,
    params: { date: text(payload.date), farm: text(l.farm), amount: text(l.amount), reference_no: text(l.reference_no) },
  }));
}

/** The documents the generic form saves, by resource key. */
export const DOCUMENT_PROBES: Record<string, { noun: string; probes: (p: Payload, editId?: number | null) => Probe[] }> = {
  "inventory-stock-transfers": { noun: "stock transfer", probes: stockTransfer },
  "broiler-chicks-placement": { noun: "chicks placement", probes: chicksPlacement },
  "inventory-medicine-transfers": { noun: "medicine transfer", probes: medicineTransfer },
  "inventory-adjustments": { noun: "inventory adjustment", probes: inventoryAdjustment },
  "inventory-stock-issues": { noun: "stock issue", probes: locatedLines("stock_issue") },
  "inventory-stock-receives": { noun: "stock receipt", probes: locatedLines("stock_receive") },
  "purchase-chicks-purchases": { noun: "chicks purchase", probes: chicksPurchase },
  "broiler-gc-payments": { noun: "GC payment", probes: gcPayment },
};

export function probesForDocument(resourceKey: string, payload: Payload, editId?: number | null): Probe[] {
  return DOCUMENT_PROBES[resourceKey]?.probes(payload, editId) ?? [];
}

/* --------------------------- the bespoke screens --------------------------- */

/**
 * Bird Sale: date, farm, party and weight (or bird count) all alike is the same lifting. A farmer's
 * sale carries no farmer on the phone — it is read off the farm on the server — so only the farm goes.
 */
export function birdSaleProbe(sale: Payload, editId?: number | null): Probe[] {
  const weight = Number(sale.net_weight) || 0;
  const birds = Number(sale.birds) || 0;
  return [{
    key: "bird_sale",
    exclude: editId,
    params: {
      date: text(sale.date), farm: text(sale.farm), batch: text(sale.batch),
      customer: sale.sale_type === "customer" ? text(sale.customer) : "",
      sale_type: text(sale.sale_type),
      net_weight: weight > 0 ? text(sale.net_weight) : "",
      birds: weight > 0 ? "" : (birds > 0 ? String(birds) : ""),
      doc_no: text(sale.doc_no),
    },
  }];
}

/** Bird Sale Receipt: date, amount and party alike. One probe per line the screen is saving. */
export function birdReceiptProbe(receipt: Payload, editId?: number | null): Probe[] {
  const amount = Number(receipt.amount) || 0;
  return [{
    key: "bird_receipt",
    exclude: editId,
    params: {
      date: text(receipt.date), customer: text(receipt.customer), farmer: text(receipt.farmer),
      amount: amount > 0 ? text(receipt.amount) : "", reference_no: text(receipt.reference_no),
    },
  }];
}

/* ------------------- money documents and typed numbers -------------------- */

const amountOf = (v: unknown) => (Number(v) > 0 ? text(v) : "");

/** Supplier Payment and Employee Payment: one probe per payment line (the party sits under its own key). */
export function paymentProbes(payload: Payload, partyKey: "supplier" | "employee", editId?: number | null): Probe[] {
  return asList(payload.lines).filter((l) => has(l[partyKey])).map((l) => ({
    key: partyKey === "employee" ? "employee_payment" : "supplier_payment",
    exclude: editId,
    params: {
      date: text(payload.date), [partyKey]: text(l[partyKey]), amount: amountOf(l.amount),
      reference_no: text(l.reference_no),
    },
  }));
}

/** Employee Advance: date, employee and amount alike, or the same Reference No. */
export function advanceProbe(a: Payload, editId?: number | null): Probe[] {
  if (!has(a.employee)) return [];
  return [{
    key: "employee_advance",
    exclude: editId,
    params: { date: text(a.date), employee: text(a.employee), amount: amountOf(a.amount), reference_no: text(a.reference_no) },
  }];
}

const RECEIPT_KEYS: Record<string, string> = {
  "sales-receipts": "sales_receipt",
  "hatchery-chick-sale-receipts": "chick_sale_receipt",
};

/** Sales Receipt and Chick Sale Receipt: one probe per receipt row. */
export function receiptProbes(resourceKey: string, rows: Payload[], editId?: number | null): Probe[] {
  const key = RECEIPT_KEYS[resourceKey];
  if (!key) return [];
  return rows.filter((r) => has(r.customer)).map((r) => ({
    key,
    exclude: editId,
    params: { date: text(r.date), customer: text(r.customer), amount: amountOf(r.amount), reference_no: text(r.reference_no) },
  }));
}

const NOTE_KEYS: Record<string, { key: string; party: "customer" | "supplier" }> = {
  "sales-customer-debit-notes": { key: "customer_debit_note", party: "customer" },
  "sales-customer-credit-notes": { key: "customer_credit_note", party: "customer" },
  "purchase-debit-notes": { key: "debit_note", party: "supplier" },
  "purchase-credit-notes": { key: "credit_note", party: "supplier" },
};

/** The four debit and credit notes: date, party and amount alike. */
export function noteProbes(resourceKey: string, rows: Payload[], editId?: number | null): Probe[] {
  const note = NOTE_KEYS[resourceKey];
  if (!note) return [];
  return rows.filter((r) => has(r[note.party])).map((r) => ({
    key: note.key,
    exclude: editId,
    params: { date: text(r.date), [note.party]: text(r[note.party]), amount: amountOf(r.amount) },
  }));
}

/** Sales Invoice: date, customer and net amount alike, or the same Reference No or E-way Bill No. */
export function salesInvoiceProbe(p: Payload, netAmount: number, editId?: number | null): Probe[] {
  return [{
    key: "sales_invoice",
    exclude: editId,
    params: {
      date: text(p.date), customer: text(p.customer), amount: netAmount > 0 ? String(netAmount) : "",
      reference_no: text(p.reference_no), eway_bill_no: text(p.eway_bill_no),
    },
  }];
}

/** Chick Sale: date, customer and final amount alike. */
export function chickSaleProbe(p: Payload, finalAmount: number, editId?: number | null): Probe[] {
  return [{
    key: "chick_sale",
    exclude: editId,
    params: { date: text(p.date), customer: text(p.customer), amount: finalAmount > 0 ? String(finalAmount) : "" },
  }];
}

/** Delivery Challan has no amount to compare: its Transport Document No and E-way Bill No are checked. */
export function deliveryChallanProbe(p: Payload, editId?: number | null): Probe[] {
  if (!has(p.transport_document_no) && !has(p.eway_bill_no)) return [];
  return [{
    key: "delivery_challan",
    exclude: editId,
    params: { date: text(p.date), transport_document_no: text(p.transport_document_no), eway_bill_no: text(p.eway_bill_no) },
  }];
}

/** Egg Purchase: the same DC No from the same supplier. */
export function eggPurchaseProbe(p: Payload, editId?: number | null): Probe[] {
  if (!has(p.dc_no)) return [];
  return [{ key: "egg_purchase", exclude: editId, params: { date: text(p.date), supplier: text(p.supplier), dc_no: text(p.dc_no) } }];
}

/** General Purchase: the same Bill No or DC No from the same supplier (the amount is worked out on the server). */
export function generalPurchaseProbe(p: Payload, editId?: number | null): Probe[] {
  if (!has(p.bill_no) && !has(p.dc_no)) return [];
  return [{
    key: "general_purchase",
    exclude: editId,
    params: { date: text(p.date), supplier: text(p.supplier), bill_no: text(p.bill_no), dc_no: text(p.dc_no) },
  }];
}

/** Medicine/Vaccine Entry: the same farm, batch, date and item on the books already. One probe per line. */
export function medicineEntryProbes(head: Payload, lines: Payload[]): Probe[] {
  return lines.filter((l) => has(l.item)).map((l) => ({
    key: "medicine_entry",
    params: { date: text(head.date), farm: text(head.farm), batch: text(head.batch), item: text(l.item) },
  }));
}
