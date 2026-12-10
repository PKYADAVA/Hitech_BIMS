/**
 * The Transfer Charge line's "Basis", as the website's form works it
 * (inventory/templates/transfer_charge_form.html).
 *
 * Only the basis and the resulting amount are saved: the rate and count are a
 * calculator for arriving at that amount.
 */
const BY_TYPE: Record<string, string[]> = {
  Transport: ["Fixed Amount", "Per Trip", "Per KM", "Per Quantity", "By Distance"],
  Loading: ["Fixed Amount", "Per Trip", "Per Quantity", "Per Bag"],
  Unloading: ["Fixed Amount", "Per Farm", "Per Quantity", "Per Bag"],
  Toll: ["Fixed Amount", "Per Trip"],
  Handling: ["Fixed Amount", "Per Quantity", "Per Bag", "Per Farm"],
  Weighment: ["Fixed Amount", "Per Trip", "Per Quantity"],
  "Vehicle Hire": ["Fixed Amount", "Per Trip", "Per KM"],
  Labour: ["Fixed Amount", "Per Farm", "Per Quantity", "Per Bag"],
  Parking: ["Fixed Amount", "Per Trip", "Per Day"],
  Other: ["Fixed Amount", "Per Quantity", "Percentage"],
};

export const basisOptions = (chargeType: string): string[] =>
  BY_TYPE[chargeType] ?? ["Fixed Amount", "Per Trip", "Per Quantity"];

/**
 * Suggested wording per charge type — the web form's own list. A starting point, not a master: the
 * description stays free text so a farm-specific wording still fits.
 */
const DESCRIPTIONS: Record<string, string[]> = {
  Transport: ["Primary Freight", "Secondary Freight", "Vehicle Freight", "Farm Delivery Freight", "Inter-Branch Transport"],
  Loading: ["Loading Labour", "Loading Charges", "Warehouse Loading"],
  Unloading: ["Farm Unloading", "Unloading Labour", "Farm Handling"],
  Toll: ["Toll Plaza", "Road Toll", "Entry Fee"],
};

export const descriptionSuggestions = (chargeType: string): string[] => DESCRIPTIONS[chargeType] ?? [];

/** Payee suggestions: ledger names containing what has been typed (all of them, capped, when nothing is). */
export function payeeSuggestions(ledgers: string[], typed: string, limit = 6): string[] {
  const q = typed.trim().toLowerCase();
  const hits = q ? ledgers.filter((l) => l.toLowerCase().includes(q)) : ledgers;
  // A name typed out in full needs no suggesting.
  return hits.filter((l) => l.toLowerCase() !== q).slice(0, limit);
}

const RATE_LABEL: Record<string, string> = {
  "Per KM": "Rate / KM", "By Distance": "Rate / KM", "Per Quantity": "Rate / Qty",
  "Per Bag": "Rate / Bag", "Per Bird": "Rate / Bird", "Per Farm": "Rate / Farm",
};
const COUNT_LABEL: Record<string, string> = {
  "Per KM": "Distance (KM)", "By Distance": "Distance (KM)", "Per Quantity": "Transfer Quantity",
  "Per Bag": "Number of Bags", "Per Bird": "Bird Quantity", "Per Farm": "Number of Destination Farms",
};

/** Whether the amount is worked out from other figures rather than typed. */
export const isWorkedOut = (basis: string) => basis === "Percentage" || basis in RATE_LABEL;
export const rateLabel = (basis: string) => RATE_LABEL[basis] ?? "Rate";
export const countLabel = (basis: string) => COUNT_LABEL[basis] ?? "";
/** Distance, bags and birds are typed; quantity and farms come from the trips. */
export const countIsTyped = (basis: string) =>
  ["Per KM", "By Distance", "Per Bag", "Per Bird"].includes(basis);

export interface BasisFigures {
  rate?: string;
  manual_qty?: string;
  base_amount?: string;
  percentage?: string;
}

const n = (v: string | undefined) => Number(v) || 0;

export const countFor = (basis: string, f: BasisFigures, farms: { quantity: number }[]) => {
  if (basis === "Per Quantity") return farms.reduce((sum, farm) => sum + (Number(farm.quantity) || 0), 0);
  if (basis === "Per Farm") return farms.length;
  return n(f.manual_qty);
};

export const workedOutAmount = (basis: string, f: BasisFigures, farms: { quantity: number }[]) =>
  (basis === "Percentage"
    ? (n(f.base_amount) * n(f.percentage)) / 100
    : n(f.rate) * countFor(basis, f, farms)
  ).toFixed(2);
