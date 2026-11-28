import { confirm } from "@/ui/confirm";

import { LayerConfirm } from "./types";

export interface LayerQuestion {
  title: string;
  message: string;
}

/**
 * What the server wants asked before these entries are saved - one question per rule, however many
 * entries call for it, saying what was chosen on each. Which choices are worth asking about, and the
 * words, are the server's.
 */
export function pendingQuestions(
  rules: LayerConfirm[] | undefined,
  entries: Record<string, string>[],
): LayerQuestion[] {
  const out: LayerQuestion[] = [];
  for (const rule of rules ?? []) {
    const chosen: string[] = [];
    let asked = false;
    for (const values of entries) {
      const held = (values[rule.when] ?? "").trim();
      if (!held || (rule.unless_same_as && held === (values[rule.unless_same_as] ?? "").trim())) continue;
      asked = true;
      const lines: string[] = [];
      for (const d of rule.describe ?? []) {
        const text = d.values[values[d.field] ?? ""];
        if (text) lines.push(`${d.label} ${text}`);
      }
      const block = lines.join("\n");
      if (block && !chosen.includes(block)) chosen.push(block);
    }
    if (asked) out.push({ title: rule.title, message: [...chosen, rule.message].join("\n\n") });
  }
  return out;
}

/** Ask each pending question in turn; false as soon as one is not agreed to. */
export async function agreed(
  rules: LayerConfirm[] | undefined,
  entries: Record<string, string>[],
): Promise<boolean> {
  for (const q of pendingQuestions(rules, entries)) {
    if (!(await confirm({ ...q, confirmLabel: "Save" }))) return false;
  }
  return true;
}
