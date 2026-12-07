/**
 * The edits made on the Mark Attendance screen, kept apart from the rows the server sent so
 * that only what was changed goes back. Sending the whole grid would overwrite a self
 * check-in made while the screen was open.
 */

export interface AttendanceRow {
  employee_id: number;
  name: string;
  code: string;
  designation: string;
  shift_id: number | null;
  status: string;
  check_in: string;
  check_out: string;
  remarks: string;
}

export type Marks = Partial<Pick<AttendanceRow, "status" | "check_in" | "check_out" | "remarks">>;

export type Changes = Record<number, Marks>;

/** Nobody is at work on these, so they carry no times (the server drops them too). */
export const isWorking = (status: string) => status !== "" && status !== "Absent" && status !== "On Leave";

export const withChanges = (row: AttendanceRow, changes: Changes): AttendanceRow => ({
  ...row,
  ...changes[row.employee_id],
});

/** The changes after editing one row; a value put back to what it was no longer counts. */
export function edit(changes: Changes, row: AttendanceRow, patch: Marks): Changes {
  const merged: Marks = { ...changes[row.employee_id], ...patch };
  if (patch.status !== undefined && !isWorking(patch.status)) {
    merged.check_in = "";
    merged.check_out = "";
  }
  const kept = Object.fromEntries(
    Object.entries(merged).filter(([key, value]) => value !== row[key as keyof Marks]),
  ) as Marks;
  const next = { ...changes };
  if (Object.keys(kept).length) next[row.employee_id] = kept;
  else delete next[row.employee_id];
  return next;
}

export const markAll = (changes: Changes, rows: AttendanceRow[], status: string): Changes =>
  rows.reduce((all, row) => edit(all, row, { status }), changes);

/** The changed rows as the save address takes them. */
export function savePayload(rows: AttendanceRow[], changes: Changes) {
  return rows
    .filter((row) => changes[row.employee_id])
    .map((row) => withChanges(row, changes))
    .filter((row) => row.status !== "")
    .map((row) => ({
      employee_id: row.employee_id,
      shift_id: row.shift_id,
      status: row.status,
      check_in: row.check_in,
      check_out: row.check_out,
      remarks: row.remarks,
    }));
}
