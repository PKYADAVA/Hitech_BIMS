/**
 * The Add Customer Debit / Credit Note page's rows: every row is its own note, with its own
 * date, customer, bill reference, account, amount, sector and remark, all saved together.
 */

export interface NoteEntry {
  date: string;
  /** The customer or supplier, whichever the page is for. */
  party: string;
  against_bill: string;
  account: string;
  amount: string;
  sector: string;
  remarks: string;
}

export const emptyNote = (date: string): NoteEntry => ({
  date, party: "", against_bill: "", account: "", amount: "", sector: "", remarks: "",
});

export const noteTotal = (entries: NoteEntry[]) =>
  Math.round(entries.reduce((sum, e) => sum + (Number(e.amount) || 0), 0) * 100) / 100;

/** What the web grid refuses, in its order, naming the row; "" when nothing is wrong. */
export function noteProblem(entries: NoteEntry[], noun = "customer"): string {
  for (let i = 0; i < entries.length; i += 1) {
    const e = entries[i];
    if (!e.date) return `Enter the date on row ${i + 1}.`;
    if (!e.party) return `Select a ${noun} on row ${i + 1}.`;
    if (!(Number(e.amount) > 0)) return `Enter an amount greater than zero on row ${i + 1}.`;
  }
  return "";
}

/** The rows as the server reads them: the party under the page's own key. */
export const noteRows = (entries: NoteEntry[], key: "customer" | "supplier") =>
  entries.map(({ party, ...e }) => ({ ...e, [key]: party, amount: e.amount || "0" }));
