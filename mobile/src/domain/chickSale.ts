/**
 * The Chick Sale's arithmetic and payload, the same as the web form and
 * hatchery.ChickSaleItem work them out.
 */

export interface ChickLine {
  item: string;
  /** Typed free, as on the web. */
  farm: string;
  total_qty: string;
  mortality: string;
  culls: string;
  discount_percent: string;
  discount_amount: string;
  /** Whether the rupee discount is for the whole line or for each unit. */
  discount_basis: "line" | "unit";
  free_qty: string;
  sale_rate: string;
  tax_percent: string;
}

export const emptyChickLine = (): ChickLine => ({
  item: "", farm: "", total_qty: "", mortality: "", culls: "", discount_percent: "",
  discount_amount: "", discount_basis: "line", free_qty: "", sale_rate: "", tax_percent: "",
});

const num = (value: string | undefined) => Number(value) || 0;
const money = (value: number) => Math.round(value * 100) / 100;

/** What a line works out to. */
export function chickLineFigures(line: ChickLine) {
  const left = Math.max(0, num(line.total_qty) - num(line.mortality) - num(line.culls));
  const sale = Math.round(left);
  const percent = num(line.discount_percent);
  // A discount % is given as free chicks on top of the ones billed.
  const billed = percent > 0
    ? Math.round(left / (1 + percent / 100))
    : Math.max(0, sale - num(line.free_qty));
  const free = percent > 0 ? sale - billed : num(line.free_qty);
  const flat = num(line.discount_amount) * (line.discount_basis === "unit" ? billed : 1);
  const gross = billed * num(line.sale_rate);
  const taxable = gross - flat;
  return {
    sale, free, billed,
    /** The rupee discount and GST in money, shown under their boxes. */
    flat: money(flat),
    tax: money(taxable * num(line.tax_percent) / 100),
    amount: money(taxable * (1 + num(line.tax_percent) / 100)),
    /** Flagged, not clamped — as on the web. */
    overDiscount: gross > 0 && flat > gross,
  };
}

/** A line after one of its boxes changed. */
export function changeChickLine(
  line: ChickLine, key: keyof ChickLine, value: string,
): ChickLine {
  const next = { ...line, [key]: value } as ChickLine;
  if (num(next.discount_percent) > 0) next.free_qty = String(chickLineFigures(next).free);
  return next;
}

export type ChickHead = Record<
  "date" | "customer" | "warehouse" | "delivery_challan" | "shipping_address" | "vehicle"
  | "driver" | "freight_type" | "payment_mode" | "pay_account" | "freight_account"
  | "freight_amount" | "terms" | "remarks", string>;

export const emptyChickHead = (date: string): ChickHead => ({
  date, customer: "", warehouse: "", delivery_challan: "", shipping_address: "", vehicle: "",
  driver: "", freight_type: "Paid by Customer", payment_mode: "pay_later", pay_account: "",
  freight_account: "", freight_amount: "", terms: "", remarks: "",
});

export function chickTotals(lines: ChickLine[], head: ChickHead) {
  const sum = lines.reduce((total, line) => {
    const figures = chickLineFigures(line);
    return {
      birds: total.birds + num(line.total_qty),
      sale: total.sale + figures.sale,
      free: total.free + figures.free,
      billed: total.billed + figures.billed,
      amount: total.amount + figures.amount,
    };
  }, { birds: 0, sale: 0, free: 0, billed: 0, amount: 0 });
  const final = money(
    sum.amount + (head.freight_type === "Include in Bill" ? num(head.freight_amount) : 0));
  return { ...sum, final, average: sum.billed ? money(final / sum.billed) : 0 };
}

/** A saved figure as it is typed: "1000.00" reads 1000, and nothing stays empty. */
const typed = (value: unknown) => (Number(value) ? String(Number(value)) : "");

export const savedChickLine = (row: Record<string, unknown>): ChickLine => ({
  item: String(row.item ?? ""),
  farm: String(row.farm ?? ""),
  total_qty: typed(row.total_qty),
  mortality: typed(row.mortality),
  culls: typed(row.culls),
  discount_percent: typed(row.discount_percent),
  discount_amount: typed(row.discount_amount),
  discount_basis: row.discount_basis === "unit" ? "unit" : "line",
  free_qty: typed(row.free_qty),
  sale_rate: typed(row.sale_rate),
  tax_percent: typed(row.tax_percent),
});

/** What is still missing, in the order the form asks for it; "" when nothing is. */
export function chickProblem(head: ChickHead, lines: ChickLine[]): string {
  if (!head.date) return "Date is required.";
  if (!head.warehouse) return "Stock Point is required.";
  if (!head.customer) return "Customer is required.";
  if (!lines.length) return "Add at least one item.";
  const bare = lines.findIndex((line) => !line.item);
  if (bare >= 0) return `Choose the item on line ${bare + 1}.`;
  const none = lines.findIndex((line) => num(line.total_qty) <= 0);
  if (none >= 0) return `Enter the Total Qty on line ${none + 1}.`;
  return "";
}

export const chickPayload = (head: ChickHead, lines: ChickLine[]) => ({
  ...head,
  freight_amount: head.freight_amount || "0",
  items: lines.map((line) => {
    const figures = chickLineFigures(line);
    return {
      item: line.item,
      farm: line.farm.trim(),
      total_qty: line.total_qty || "0",
      mortality: line.mortality || "0",
      culls: line.culls || "0",
      sale_qty: String(figures.sale),
      discount_percent: line.discount_percent || "0",
      discount_amount: line.discount_amount || "0",
      discount_basis: line.discount_basis,
      free_qty: String(figures.free),
      net_qty: String(figures.billed),
      sale_rate: line.sale_rate || "0",
      tax_percent: line.tax_percent || "0",
    };
  }),
});
