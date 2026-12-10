/**
 * The Add Employee Advance page: one advance — date, employee, location, amount, how it was
 * paid and from which code. The web refuses a missing field and an amount of zero or less.
 */

export interface AdvanceForm {
  date: string;
  employee: string;
  location: string;
  amount: string;
  mode: string;
  pay_account: string;
  reference_no: string;
  remarks: string;
}

export const emptyAdvance = (date: string, mode = ""): AdvanceForm => ({
  date, employee: "", location: "", amount: "", mode, pay_account: "", reference_no: "", remarks: "",
});

export function advanceProblem(a: AdvanceForm): string {
  if (!a.date) return "Date is required.";
  if (!a.employee) return "Select an Employee.";
  if (!a.location) return "Select a Location.";
  if (!(Number(a.amount) > 0)) return "Amount must be more than zero.";
  if (!a.mode) return "Select a Mode.";
  if (!a.pay_account) return "Select the code it is paid from.";
  return "";
}

/** A new advance goes in as one row, an edit as the flat record — as the server reads them. */
export const advancePayload = (a: AdvanceForm, editing: boolean) =>
  editing ? { ...a } : { rows: [{ ...a }] };
