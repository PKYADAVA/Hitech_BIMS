import type { FormField } from "@/config/forms";

/** One field's pick-list answer from the server (`/picklists/field-config`). */
export interface PicklistField {
  mode: "PICKLIST" | "FREE_TEXT";
  required: boolean;
  options: { value: string; label: string }[];
}

export type PicklistConfig = Record<string, PicklistField>;

/**
 * Turn the form's fields that the web binds to a pick list into what the web shows.
 *
 * A field carrying `binding` ("sales.Customer.party_category") becomes a drop-down of the admin's
 * choices when the server says it is bound, and stays a text box when it is not. The binding's own
 * "required" setting is added to the field's, never taken away. With no answer yet (first launch
 * offline) every field is left as it was, so a form is never blocked on this lookup.
 */
export function applyPicklists(fields: FormField[], config: PicklistConfig | undefined): FormField[] {
  if (!config) return fields;
  return fields.map((f) => {
    const cfg = f.binding ? config[f.binding] : undefined;
    if (!cfg) return f;
    const required = f.required || cfg.required;
    if (cfg.mode !== "PICKLIST") return required === f.required ? f : { ...f, required };
    return { ...f, type: "select" as const, required, options: cfg.options };
  });
}
