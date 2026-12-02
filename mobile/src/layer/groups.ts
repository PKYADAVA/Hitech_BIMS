import { LayerField } from "./types";

/**
 * Boxes the server groups ("Grade S" and its rate, tax) and boxes it says belong with another box (the
 * return and loss boxes of an Egg Sale only matter when a dispatch is billed). An older server sends neither
 * `group` nor `only_with`, and every box then shows, as before.
 */

/** Drops the boxes whose `only_with` box is still empty. */
export function relevant(fields: LayerField[], values: Record<string, string>): LayerField[] {
  return fields.filter((f) => !f.only_with || String(values[f.only_with] ?? "") !== "");
}

/** A group shows its boxes when it was opened, or already holds something typed (a saved entry opens fully). */
export function groupOpen(group: string, fields: LayerField[], values: Record<string, string>,
                          opened: Record<string, boolean>): boolean {
  if (group in opened) return opened[group];
  return fields.some((f) => f.group === group && String(values[f.name] ?? "") !== "");
}

/** What to draw: each box, and a header where a group starts. Boxes of a closed group are left out. */
export type FormItem = { kind: "header"; group: string; open: boolean; filled: number }
  | { kind: "field"; field: LayerField };

export function arrange(fields: LayerField[], values: Record<string, string>,
                        opened: Record<string, boolean>): FormItem[] {
  const shown = relevant(fields, values);
  const out: FormItem[] = [];
  let last: string | undefined;
  for (const f of shown) {
    if (f.group && f.group !== last) {
      const members = shown.filter((g) => g.group === f.group);
      out.push({ kind: "header", group: f.group, open: groupOpen(f.group, shown, values, opened),
        filled: members.filter((g) => String(values[g.name] ?? "") !== "").length });
    }
    last = f.group;
    if (!f.group || groupOpen(f.group, shown, values, opened)) out.push({ kind: "field", field: f });
  }
  return out;
}
