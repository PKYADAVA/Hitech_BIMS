/** The Trans No the Nth new row will be given, as the web's grid previews it. */
export function previewNo(next: string, offset: number): string {
  const cut = next.lastIndexOf("-");
  const seq = parseInt(next.slice(cut + 1), 10);
  if (!next || Number.isNaN(seq)) return "";
  return next.slice(0, cut + 1) + String(seq + offset).padStart(4, "0");
}

export interface PaymentChoices {
  modes: string[];
  mode_map: Record<string, number[]>;
  accounts: { id: number; label: string }[];
}

/** The accounts a mode may pay from: those mapped to it, or all when none are. */
export function accountsForMode(choices: PaymentChoices, mode: string) {
  const mapped = choices.mode_map[mode] ?? [];
  return choices.accounts
    .filter((a) => !mapped.length || mapped.includes(a.id))
    .map((a) => ({ value: String(a.id), label: a.label }));
}

/** The foot of a column, as the web totals Amount and Bank Charges. */
export function columnTotal(rows: Record<string, string>[], field: string): string {
  return rows.reduce((sum, r) => sum + (Number(r[field]) || 0), 0).toFixed(2);
}
