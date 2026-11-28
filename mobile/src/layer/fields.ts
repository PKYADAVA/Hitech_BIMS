import { MaterialCommunityIcons } from "@expo/vector-icons";

import { IconName } from "@/components/AppIcon";
import { FormField } from "@/config/forms";

import { LayerField, LayerFills, LayerOption } from "./types";

/** A server value as the text a form control holds. */
export function asText(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "boolean") return value ? "true" : "false";
  return String(value);
}

/** Starting values: the document's own when editing, else what the server says a new one holds. */
export function startingValues(fields: LayerField[], values?: Record<string, unknown>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const f of fields) {
    out[f.name] = asText(values ? values[f.name] : f.initial);
  }
  return out;
}

/** A new entry opened from a page starts with what that page was about (its flock). Only fields the
 *  form really has are taken, and nothing the server did not name. */
export function withInitial(values: Record<string, string>, initial?: Record<string, unknown>): Record<string, string> {
  const out = { ...values };
  for (const [name, value] of Object.entries(initial ?? {})) {
    if (name in out) out[name] = asText(value);
  }
  return out;
}

/**
 * The values after ``changed`` was set to ``value``, with whatever the server says that choice fills
 * in - a scheduled vaccination brings its product, route and egg withdrawal days. Only fields the
 * form really has are touched, and an empty fill leaves what is there.
 */
export function applyFills(
  fills: LayerFills | undefined,
  changed: string,
  value: string,
  values: Record<string, string>,
): Record<string, string> {
  const out = { ...values, [changed]: value };
  for (const [name, filled] of Object.entries(fills?.[changed]?.[value] ?? {})) {
    const text = asText(filled);
    if (name in out && text !== "") out[name] = text;
  }
  return out;
}

/** Fields this app can draw. A type it does not know is skipped rather than shown broken. */
export function drawable(fields: LayerField[]): LayerField[] {
  return fields.filter((f) => f.type !== "file" && f.type !== "photo");
}

/**
 * Limit a picker to the rows linked to the chosen value of another field - sheds of the chosen
 * flock's farm. The server decides which pairs narrow; the server also re-checks on save, so
 * this only keeps the lists short.
 */
export function narrowOptions(
  field: LayerField,
  options: LayerOption[],
  values: Record<string, string>,
  byField: Record<string, LayerOption[] | undefined>,
  /** A saved record's own values when editing: what it already names is never narrowed away, so long as
   *  the choice it hangs on is unchanged. */
  saved?: Record<string, string>,
): LayerOption[] {
  const n = field.narrow;
  if (!n) return options;
  const chosen = values[n.field];
  if (!chosen) return options;
  let targets: number[] = [];
  if (n.from === "value") {
    targets = [Number(chosen)];
  } else {
    const refs = byField[n.field]?.find((o) => String(o.value) === chosen)?.refs;
    const several = n.list ? refs?.[n.list] : undefined;
    const one = refs?.[n.match];
    targets = Array.isArray(several) ? several : typeof one === "number" ? [one] : [];
  }
  targets = targets.filter((t) => !Number.isNaN(t));
  if (!targets.length) return options;
  const own = saved && saved[n.field] === chosen ? saved[field.name] : undefined;
  return options.filter((o) => targets.includes(o.refs?.[n.match] as number) || String(o.value) === own);
}

/** The control the shared form component draws for one server-described field. */
export function toFormField(field: LayerField, options: LayerOption[] | undefined): FormField {
  const base: FormField = {
    name: field.name,
    label: field.label,
    type: field.type === "file" ? "text" : (field.type as FormField["type"]),
    required: field.required,
  };
  if (field.type === "select") {
    const list = field.options ?? (options ?? []).map((o) => ({ value: String(o.value), label: o.label }));
    base.options = list.map((o) => ({ value: String(o.value), label: o.label }));
    base.placeholder = `Select ${field.label.toLowerCase()}`;
  }
  return base;
}

/** What goes to the server: every drawn field as text; the server's form does the parsing. */
export function payloadOf(fields: LayerField[], values: Record<string, string>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const f of fields) {
    if (f.name in values) out[f.name] = values[f.name];
  }
  return out;
}

export const WORKFLOW_LABELS: Record<string, string> = {
  submit: "Submit", verify: "Verify", approve: "Approve", post: "Post", reject: "Return to draft", cancel: "Cancel",
};

/** Actions that ask why before they run. */
export const NEEDS_REASON = new Set(["reject", "cancel"]);

export function statusTone(status: string): "neutral" | "success" | "danger" | "warning" | "info" | "brand" {
  switch (status) {
    case "posted": return "success";
    case "cancelled": return "danger";
    case "draft": return "neutral";
    case "submitted": return "warning";
    default: return "info";
  }
}

/** A server-sent icon name, or a neutral one if this build of the icon set lacks it. */
export function safeIcon(name: string | undefined, fallback: IconName = "file-document-outline"): IconName {
  return (name && name in MaterialCommunityIcons.glyphMap ? name : fallback) as IconName;
}
