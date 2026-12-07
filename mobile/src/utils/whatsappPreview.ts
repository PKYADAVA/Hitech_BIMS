/** The message a WhatsApp template would send, worked out as the web dialog does. */

export interface TemplateParam {
  name: string;
  value: string;
}

export interface WhatsappTemplateChoice {
  id: number;
  name: string;
  template_name: string;
  /** The approved wording, when someone has pasted it into the template record. */
  body_preview: string;
  params: TemplateParam[];
}

/** Fields the document leaves blank; WhatsApp usually refuses such a message. */
export function emptyFields(template: WhatsappTemplateChoice): string[] {
  return [...new Set(template.params.filter((p) => !p.value).map((p) => p.name))];
}

/**
 * The wording with each {{n}} replaced by the nth value, a blank one shown as
 * [FieldName]. Empty when the wording is not on file.
 */
export function previewText(template: WhatsappTemplateChoice): string {
  return (template.body_preview || "")
    .replace(/\{\{\s*(\d+)\s*\}\}/g, (whole, n) => {
      const param = template.params[Number(n) - 1];
      if (!param) return whole;
      return param.value || `[${param.name}]`;
    })
    // WhatsApp's bold marks are not drawn here.
    .replace(/\*([^*\n]+)\*/g, "$1");
}
