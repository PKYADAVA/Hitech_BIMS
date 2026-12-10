/**
 * The Delivery Challan's arithmetic and payload, the same as the web form and
 * hatchery.DeliveryChallanItem work them out.
 */

export interface ChallanLine {
  item: string;
  packing_size: string;
  units: string;
  quantity: string;
  /** True once the quantity is typed over; it then stops following size × units. */
  quantityTyped?: boolean;
  unit: string;
  price: string;
  discount_percent: string;
  discount_amount: string;
  /** Whether the rupee discount is for the whole line or for each unit. */
  discount_basis: "line" | "unit";
  tax_percent: string;
}

export const emptyLine = (): ChallanLine => ({
  item: "", packing_size: "1", units: "1", quantity: "1", unit: "", price: "",
  discount_percent: "", discount_amount: "", discount_basis: "line", tax_percent: "",
});

const num = (value: string | undefined) => Number(value) || 0;
const trim = (value: number) => String(Math.round(value * 100) / 100);

/** A line after one of its boxes changed. */
export function changeLine(
  line: ChallanLine, key: keyof ChallanLine, value: string,
): ChallanLine {
  const next = { ...line, [key]: value } as ChallanLine;
  if (key === "quantity") next.quantityTyped = true;
  else if ((key === "packing_size" || key === "units") && !next.quantityTyped) {
    next.quantity = trim(num(next.packing_size) * num(next.units));
  }
  return next;
}

const money = (value: number) => Math.round(value * 100) / 100;

/** What a line works out to: quantity × price less both discounts, never below
 *  nothing, then tax. */
export function lineFigures(line: ChallanLine) {
  const quantity = num(line.quantity);
  const gross = quantity * num(line.price);
  const discount = gross * num(line.discount_percent) / 100;
  const flat = num(line.discount_amount) * (line.discount_basis === "unit" ? quantity : 1);
  const taxable = Math.max(gross - discount - flat, 0);
  return {
    /** The discounts and tax in money, shown under their boxes. */
    discount: money(discount),
    flat: money(flat),
    tax: money(taxable * num(line.tax_percent) / 100),
    amount: money(taxable * (1 + num(line.tax_percent) / 100)),
    /** Flagged, as on the web. */
    overDiscount: gross > 0 && discount + flat > gross,
  };
}

export const lineAmount = (line: ChallanLine): number => lineFigures(line).amount;

export function challanTotals(lines: ChallanLine[], overallDiscount: string) {
  const units = lines.reduce((sum, line) => sum + num(line.units), 0);
  const quantity = lines.reduce((sum, line) => sum + num(line.quantity), 0);
  const amount = lines.reduce((sum, line) => sum + lineAmount(line), 0);
  return { units, quantity, amount, grand: amount - num(overallDiscount) };
}

/** A shipping address as the web writes one from its separate boxes. */
export const composeAddress = (
  street: string, city: string, state: string, pincode: string,
) => [street, city, state, pincode].map((part) => part.trim()).filter(Boolean).join(", ");

export function parseAddress(composed: string) {
  const parts = composed.split(",").map((part) => part.trim()).filter(Boolean);
  return parts.length === 4
    ? { street: parts[0], city: parts[1], state: parts[2], pincode: parts[3] }
    : { street: composed, city: "", state: "", pincode: "" };
}

export type ChallanHead = Record<
  "date" | "warehouse" | "place_of_supply" | "customer" | "shipping_address"
  | "transport_mode" | "vehicle_no" | "driver_name" | "driver_mobile" | "transporter_name"
  | "transport_document_no" | "transport_document_date" | "eway_bill_no" | "eway_bill_date"
  | "overall_discount" | "terms", string>;

export const emptyHead = (date: string): ChallanHead => ({
  date, warehouse: "", place_of_supply: "", customer: "", shipping_address: "",
  transport_mode: "Road", vehicle_no: "", driver_name: "", driver_mobile: "",
  transporter_name: "", transport_document_no: "", transport_document_date: "",
  eway_bill_no: "", eway_bill_date: "", overall_discount: "", terms: "",
});

/** What is still missing, in the order the form asks for it; "" when nothing is. */
export function challanProblem(head: ChallanHead, lines: ChallanLine[]): string {
  if (!head.date) return "Challan Date is required.";
  if (!head.customer) return "Customer is required.";
  if (!lines.length) return "Add at least one item.";
  const bare = lines.findIndex((line) => !line.item);
  if (bare >= 0) return `Choose the item on line ${bare + 1}.`;
  const none = lines.findIndex((line) => num(line.quantity) <= 0);
  if (none >= 0) return `Enter the quantity on line ${none + 1}.`;
  return "";
}

export const challanPayload = (
  head: ChallanHead, lines: ChallanLine[], printPrices: boolean,
) => ({
  ...head,
  overall_discount: head.overall_discount || "0",
  print_price_details: printPrices,
  items: lines.map(({ quantityTyped, ...line }) => ({
    ...line,
    packing_size: line.packing_size || "1",
    units: line.units || "1",
    quantity: line.quantity || "0",
    price: line.price || "0",
    discount_percent: line.discount_percent || "0",
    discount_amount: line.discount_amount || "0",
    tax_percent: line.tax_percent || "0",
  })),
});
