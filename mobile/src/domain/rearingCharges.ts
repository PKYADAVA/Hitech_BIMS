/**
 * Farmer Rearing Charges: the same boxes, names, order and arithmetic as the
 * website's "Add Rearing Charges" form (gc_settlement_form.html). The figures
 * come from the server; only the running totals are worked out here, exactly
 * as the web page works them out, and the server works them out again on save.
 */

export type Figures = Record<string, string | number | null | undefined>;
export type Edits = Record<string, string>;

/** The boxes a person types into, in the web form's order. */
export const EDIT_FIELDS = [
  "mortality_incentives", "fcr_incentives", "summer_incentives", "other_incentives",
  "ifft_charges", "birds_shortage_rate", "fcr_deduction", "mortality_deduction",
  "farmer_sales_deduction", "feed_transfer_charges", "vaccinator_charges",
  "transportation_charges", "other_deductions", "equipment_charges", "advance_deductions",
] as const;

export const FEED_ROWS: [label: string, field: string][] = [
  ["Feed In", "feed_in"], ["Feed Consumption", "feed_consumption"],
  ["Feed Out", "feed_out"], ["Feed Balance", "feed_balance"],
];

const num = (v: unknown) => {
  const n = parseFloat(String(v ?? ""));
  return Number.isFinite(n) ? n : 0;
};

export const money = (v: number) => (Math.round((v + Number.EPSILON) * 100) / 100).toFixed(2);

/** What the server suggests for each box a person may type over. */
export function editsFrom(figures: Figures): Edits {
  const out: Edits = {};
  for (const name of EDIT_FIELDS) out[name] = String(figures[name] ?? "0");
  return out;
}

/** A box that holds something other than a number, or "". */
export function badEdit(edits: Edits): string {
  return EDIT_FIELDS.find((name) => {
    const text = (edits[name] ?? "").trim();
    return text !== "" && !Number.isFinite(Number(text));
  }) ?? "";
}

export function totals(figures: Figures, edits: Edits): Record<string, string> {
  const shortageAmount = num(money(num(edits.birds_shortage_rate) * num(figures.shortage)));
  const incentives = num(figures.sales_incentives) + num(edits.mortality_incentives)
    + num(edits.fcr_incentives) + num(edits.summer_incentives) + num(edits.other_incentives)
    + num(edits.ifft_charges);
  const deduction = shortageAmount + num(edits.fcr_deduction) + num(edits.mortality_deduction);
  const payable = num(figures.actual_growing_charges) + incentives - deduction;
  const totalPayable = payable - num(edits.farmer_sales_deduction) - num(edits.feed_transfer_charges)
    - num(edits.vaccinator_charges) - num(edits.other_deductions) + num(edits.transportation_charges);
  const tds = totalPayable * 0.01;
  const farmerPayable = totalPayable - tds - num(edits.equipment_charges)
    - num(edits.advance_deductions);
  const soldBirds = num(figures.sold_birds);
  return {
    birds_shortage_amount: money(shortageAmount),
    total_incentives: money(incentives),
    total_deduction: money(deduction),
    amount_payable: money(payable),
    total_amount_payable: money(totalPayable),
    tds: money(tds),
    farmer_payable: money(farmerPayable),
    per_bird_cost: money(soldBirds ? farmerPayable / soldBirds : 0),
  };
}

export function bags(figures: Figures, field: string): string {
  const perBag = num(figures.kg_per_bag) || 50;
  return money(num(figures[field]) / perBag);
}

/**
 * What Submit sends. The shortage amount goes with the rate so that the figure
 * saved is the one on the screen when the rate has been changed.
 */
export function savePayload(
  header: { batch: string; scheme: string; gcDate: string; remarks: string },
  figures: Figures, edits: Edits,
) {
  const out: Record<string, string | number> = {
    batch: header.batch, scheme: header.scheme, gc_date: header.gcDate, remarks: header.remarks,
    birds_shortage_amount: num(totals(figures, edits).birds_shortage_amount),
  };
  for (const name of EDIT_FIELDS) out[name] = num(edits[name]);
  return out;
}
