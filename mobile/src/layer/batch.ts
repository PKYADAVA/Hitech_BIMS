/** "Several at once", the parts that need no screen, so they can be tested on their own. */
import { LayerField, LayerMultiRules } from "./types";

export interface BatchRow {
  /** Stays with the row however others are added or removed. */
  key: number;
  values: Record<string, string>;
}

/** The server's fields in the order it lists them, split as its rules say. */
export function batchFields(fields: LayerField[], rules: LayerMultiRules) {
  const pick = (names: string[]) => fields.filter((f) => names.includes(f.name));
  return { common: pick(rules.common), row: pick(rules.rows) };
}

/** A row left as offered is ignored, as on the web. */
export function touched(row: BatchRow, start: Record<string, string>): boolean {
  return Object.keys(row.values).some((name) => (row.values[name] ?? "") !== (start[name] ?? ""));
}

/** Required fields left empty on the shared part and on each row that was filled in. */
export function missingIn(
  fields: LayerField[], values: Record<string, string>,
): Record<string, string> {
  const out: Record<string, string> = {};
  for (const f of fields) {
    if (f.required && !(values[f.name] ?? "").trim()) out[f.name] = "This field is required.";
  }
  return out;
}

/** What is sent: each filled row with the shared values repeated on it. */
export function batchBodies(
  filled: BatchRow[], common: Record<string, string>, extra: Record<string, string> = {},
): Record<string, string>[] {
  return filled.map((row) => ({ ...row.values, ...common, ...extra }));
}

/**
 * The server names a bad row by its place among those sent ("row_2"). Blank rows are not sent, so
 * that is turned back into the row the person sees.
 */
export function errorsByRow(fields: Record<string, string[]>, sent: BatchRow[]): Record<number, string[]> {
  const out: Record<number, string[]> = {};
  sent.forEach((row, i) => {
    const texts = fields[`row_${i + 1}`];
    if (texts?.length) out[row.key] = texts;
  });
  return out;
}
