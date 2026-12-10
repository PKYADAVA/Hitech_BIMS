/**
 * The Sales Invoice's arithmetic and payload, the same as the web New Sales
 * Invoice page works them out: each line is taxed on its own, the total is
 * rounded to the whole rupee, and the rounding is kept as the Round Off.
 */

export interface InvoiceLine {
  item: string;
  batch_no: string;
  hsn_sac: string;
  uom: string;
  quantity: string;
  free_qty: string;
  rate: string;
  discount_percent: string;
  gst_percent: string;
}

export const emptyLine = (): InvoiceLine => ({
  item: "", batch_no: "", hsn_sac: "", uom: "", quantity: "", free_qty: "", rate: "",
  discount_percent: "0", gst_percent: "0",
});

const num = (value: string | undefined) => Number(value) || 0;
const money = (value: number) => Math.round(value * 100) / 100;

/** A line's taxable value, tax and amount, each to the paisa as the web shows them. */
export function lineFigures(line: InvoiceLine) {
  const gross = num(line.quantity) * num(line.rate);
  const taxable = money(gross - (gross * num(line.discount_percent)) / 100);
  const gst = money((taxable * num(line.gst_percent)) / 100);
  return { taxable, gst, amount: money(taxable + gst) };
}

export function invoiceTotals(lines: InvoiceLine[], otherCharges: string) {
  const filled = lines.filter((line) => line.item);
  const quantity = filled.reduce((sum, line) => sum + num(line.quantity), 0);
  const free = filled.reduce((sum, line) => sum + num(line.free_qty), 0);
  const before = money(filled.reduce((sum, line) => sum + lineFigures(line).taxable, 0));
  const gst = money(filled.reduce((sum, line) => sum + lineFigures(line).gst, 0));
  const other = num(otherCharges);
  const raw = before + gst + other;
  const grand = Math.round(raw);
  return {
    items: filled.length, quantity, free, before, gst, other,
    /** Total before tax plus other charges, as the web's Taxable Amount. */
    taxable: money(before + other),
    amount: money(before + gst),
    roundOff: money(grand - raw),
    grand,
  };
}

export type InvoiceHead = Record<
  "transaction_type" | "date" | "customer" | "reference_no" | "reference_date" | "billing_address"
  | "shipping_address" | "gstin" | "transportation" | "vehicle_no" | "place_of_supply"
  | "eway_bill_no" | "branch" | "organization_centre" | "sales_person" | "payment_terms"
  | "due_date" | "remarks" | "terms_conditions" | "other_charges_amount", string>;

export const emptyHead = (date: string): InvoiceHead => ({
  transaction_type: "Sales Invoice", date, customer: "", reference_no: "", reference_date: "",
  billing_address: "", shipping_address: "", gstin: "", transportation: "", vehicle_no: "",
  place_of_supply: "", eway_bill_no: "", branch: "", organization_centre: "", sales_person: "",
  payment_terms: "", due_date: "", remarks: "", terms_conditions: "", other_charges_amount: "",
});

/** What is still missing, in the order the form asks for it; "" when nothing is. */
export function invoiceProblem(head: InvoiceHead, lines: InvoiceLine[]): string {
  if (!head.date) return "Invoice Date is required.";
  if (!head.customer) return "Customer is required.";
  const filled = lines.filter((line) => line.item);
  if (!filled.length) return "Add at least one item.";
  return "";
}

export const invoicePayload = (head: InvoiceHead, lines: InvoiceLine[], printBank: boolean) => {
  const totals = invoiceTotals(lines, head.other_charges_amount);
  return {
    ...head,
    reference_date: head.reference_date || null,
    due_date: head.due_date || null,
    branch: head.branch || null,
    organization_centre: head.organization_centre || null,
    terms_conditions: head.terms_conditions || null,
    other_charges_amount: head.other_charges_amount || "0",
    round_off: String(totals.roundOff),
    print_bank_details: printBank ? "on" : "",
    items: lines.filter((line) => line.item).map((line) => ({
      ...line,
      quantity: line.quantity || "0",
      free_qty: line.free_qty || "0",
      rate: line.rate || "0",
      discount_percent: line.discount_percent || "0",
      gst_percent: line.gst_percent || "0",
    })),
  };
};

const ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten",
  "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"];
const TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"];
const two = (n: number) => (n < 20 ? ONES[n] : TENS[Math.floor(n / 10)] + (n % 10 ? ` ${ONES[n % 10]}` : ""));
const three = (n: number) =>
  (n >= 100 ? `${ONES[Math.floor(n / 100)]} Hundred${n % 100 ? " " : ""}` : "") + (n % 100 ? two(n % 100) : "");

/** The whole-rupee amount in words, Indian grouping, as the web page writes it. */
export function amountInWords(amount: number): string {
  let n = Math.round(amount) || 0;
  if (n === 0) return "Zero Only";
  let out = "";
  const crore = Math.floor(n / 10000000); n %= 10000000;
  const lakh = Math.floor(n / 100000); n %= 100000;
  const thousand = Math.floor(n / 1000); n %= 1000;
  if (crore) out += `${three(crore)} Crore `;
  if (lakh) out += `${two(lakh)} Lakh `;
  if (thousand) out += `${two(thousand)} Thousand `;
  if (n) out += `${three(n)} `;
  return `${out.replace(/\s+/g, " ").trim()} Only`;
}
