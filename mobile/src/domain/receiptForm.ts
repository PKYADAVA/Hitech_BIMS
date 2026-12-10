/**
 * The Add Receipt page's rows (Sales Receipt and Chick Receipt share it): one date and location
 * over any number of customer payments, each with its own mode, code, amount and notes.
 */

export interface ReceiptEntry {
  customer: string;
  /** Typed over by the user; the suggestion stops once it is. */
  remarks: string;
  remarksTyped?: boolean;
  mode: string;
  receipt_account: string;
  amount: string;
  reference_no: string;
}

export const emptyEntry = (mode = ""): ReceiptEntry => ({
  customer: "", remarks: "", mode, receipt_account: "", amount: "", reference_no: "",
});

/** The remark the web page suggests for a new row: who paid, how much and how. */
export function suggestedRemarks(who: string, amount: string, mode: string): string {
  const paid = Number(amount) || 0;
  if (!who && !paid) return "";
  const figure = paid ? paid.toLocaleString("en-IN") : "";
  return `Receipt from ${who} ${figure} via ${mode}`.replace(/\s+/g, " ").trim();
}

/** The codes a mode allows: the mapped ones, or every code when the mode has no mapping. */
export function codesForMode<T extends { id: number }>(
  accounts: T[], modeCodes: Record<string, number[]>, mode: string,
): T[] {
  const mapped = modeCodes[mode] ?? [];
  return mapped.length ? accounts.filter((a) => mapped.includes(a.id)) : accounts;
}

/** What is still missing, in the page's order; "" when nothing is. */
export function receiptProblem(
  date: string, location: string, locationRequired: boolean, entries: ReceiptEntry[],
): string {
  if (!date) return "Date is required.";
  if (locationRequired && !location) return "Select a Location.";
  const missingCustomer = entries.findIndex((e) => !e.customer);
  if (missingCustomer >= 0) return `Select a Customer for row ${missingCustomer + 1}.`;
  const missingCode = entries.findIndex((e) => !e.receipt_account);
  if (missingCode >= 0) return `Select a Code (account) for row ${missingCode + 1}.`;
  return "";
}

export const receiptRows = (date: string, location: string, entries: ReceiptEntry[]) =>
  entries.map(({ remarksTyped, ...e }) => ({
    ...e, date, location, amount: e.amount || "0",
  }));
