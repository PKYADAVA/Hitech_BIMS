/**
 * The Add Payment page's lines: one date and location over any number of supplier payments,
 * each with its own mode, code, amount, bank charges and notes. The web drops a line that is
 * missing its supplier, code or amount, and asks for at least one that is not.
 */

export interface PaymentLine {
  supplier: string;
  mode: string;
  pay_account: string;
  amount: string;
  bank_charges: string;
  reference_no: string;
  remarks: string;
}

export const emptyLine = (mode = ""): PaymentLine => ({
  supplier: "", mode, pay_account: "", amount: "", bank_charges: "", reference_no: "", remarks: "",
});

const money = (value: number) => Math.round(value * 100) / 100;

export const paymentTotals = (lines: PaymentLine[]) => ({
  amount: money(lines.reduce((sum, l) => sum + (Number(l.amount) || 0), 0)),
  bankCharges: money(lines.reduce((sum, l) => sum + (Number(l.bank_charges) || 0), 0)),
});

const complete = (l: PaymentLine) => !!(l.supplier && l.pay_account && l.amount);

/** The line's `supplier` field holds whoever is paid; `party` names them for the person ("Supplier", "Employee"). */
export function paymentProblem(date: string, location: string, lines: PaymentLine[], party = "Supplier"): string {
  if (!date) return "Date is required.";
  if (!location) return "Select a Location.";
  if (!lines.some(complete)) return `Add at least one payment line with ${party}, Code and Amount filled.`;
  return "";
}

/** What the web sends: only the finished lines, a blank charge as nothing. */
export function paymentPayload(
  date: string, location: string, lines: PaymentLine[], partyKey = "supplier", narration?: string,
) {
  const out: Record<string, unknown> = {
    date, location: location || null,
    lines: lines.filter(complete).map(({ supplier, ...rest }) => ({
      ...rest, [partyKey]: supplier, bank_charges: rest.bank_charges || "0",
    })),
  };
  if (narration !== undefined) out.narration = narration;
  return out as { date: string; location: string | null; lines: Record<string, string>[]; narration?: string };
}
