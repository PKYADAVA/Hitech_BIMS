/**
 * The rules of the web's SMS screens, kept in step with their own page scripts
 * (notification/templates): what a message counts as, which template fits which
 * document, what has already gone out, and the order a batch is sent in.
 */

/** A document type, as far as choosing a template for it goes. */
export interface SmsScope {
  module: string;
  transaction: string;
}

export interface SmsTemplateChoice extends SmsScope {
  id: number;
  name: string;
  body: string;
}

/** What picking a template for a row needs, on either channel. */
export interface TemplateChoice extends SmsScope {
  id: number;
  name: string;
}

export function smsMetrics(text: string) {
  const unicode = /[^\x00-\x7F]/.test(text);
  const length = text.length;
  const single = unicode ? 70 : 160;
  const multi = unicode ? 67 : 153;
  const parts = length === 0 ? 1 : length <= single ? 1 : Math.ceil(length / multi);
  const limit = parts === 1 ? single : multi * parts;
  return { length, parts, unicode, remaining: limit - length };
}

/** "24 chars | 1 part | GSM" */
export function metricsLine(text: string): string {
  const m = smsMetrics(text);
  return `${m.length} chars | ${m.parts} part${m.parts > 1 ? "s" : ""} | ${m.unicode ? "Unicode" : "GSM"}`;
}

/** Every placeholder a template body names, once each. */
export function placeholderNames(body: string): string[] {
  const found = new Set<string>();
  const pattern = /\{\s*([\w.]+?)\s*\}/g;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(body || "")) !== null) found.add(match[1].split(".")[0]);
  return [...found];
}

export interface Segment {
  text: string;
  /** A placeholder this document has no value for. */
  missing?: boolean;
}

/** The message for one document, in pieces so the gaps can be marked. */
export function messageSegments(body: string, context: Record<string, string>): Segment[] {
  return body.split(/(\{\w+\})/).filter(Boolean).map((piece) => {
    const name = /^\{(\w+)\}$/.exec(piece)?.[1];
    if (!name) return { text: piece };
    const value = context[name];
    return value ? { text: value } : { text: "✕", missing: true };
  });
}

export function missingNames(body: string, context: Record<string, string>): string[] {
  return placeholderNames(body).filter((name) => !context[name]);
}

/** Would this template be offered for that document type? A blank side matches anything. */
export function templateFits(template: SmsScope, scope: SmsScope | undefined): boolean {
  if (!scope) return true;
  return (!scope.module || !template.module || template.module === scope.module)
    && (!scope.transaction || !template.transaction || template.transaction === scope.transaction);
}

/**
 * The template a row is previewed with: the chosen one, else the only one that
 * fits it — a template for the exact transaction winning over a general one.
 */
export function templateForRow<T extends TemplateChoice>(
  templates: T[], scope: SmsScope | undefined, chosen: T | undefined,
): T | undefined {
  if (chosen) return chosen;
  const fitting = templates.filter((t) => templateFits(t, scope));
  if (fitting.length === 1) return fitting[0];
  const exact = fitting.filter((t) => t.transaction);
  return exact.length === 1 ? exact[0] : undefined;
}

export interface SentEntry {
  template_id: number;
  sent_at: string;
}

/** The Sent Via column: this channel's status, then WhatsApp's if the user may see it. */
export function sentViaLines(
  own: SentEntry[], other: SentEntry[], templateId: string, otherVisible: boolean,
  channel: Channel = "sms",
): string[] {
  const label = channel === "sms" ? "SMS" : "WhatsApp";
  const otherLabel = channel === "sms" ? "WhatsApp" : "SMS";
  const mine = templateId ? own.filter((h) => String(h.template_id) === templateId) : [];
  let line: string;
  if (mine.length) line = `${label} sent ${mine[0].sent_at}`;
  else if (own.length) line = templateId ? `${label}: sent (other template)` : `${label} sent ${own[0].sent_at}`;
  else line = other.length ? `${label}: not sent` : otherVisible ? `${label} not sent` : "Not sent";
  if (own.length > 1) line += ` ×${own.length}`;
  const lines = [line];
  if (other.length) {
    lines.push(`${otherLabel} sent ${other[0].sent_at}${other.length > 1 ? ` ×${other.length}` : ""}`);
  } else if (otherVisible) {
    lines.push(`${otherLabel} not sent`);
  }
  return lines;
}

export type Channel = "sms" | "whatsapp";

export interface ParameterValue {
  name: string;
  value: string;
}

/** A WhatsApp template's numbered fields with what this document puts in each. */
export function parameterValues(
  parameterMap: string[], context: Record<string, string>,
): ParameterValue[] {
  return parameterMap.map((name) => ({ name, value: context[name] ?? "" }));
}

/** The names a document leaves blank, once each. */
export function missingParameters(values: ParameterValue[]): string[] {
  return [...new Set(values.filter((v) => !v.value).map((v) => v.name))];
}

/** INV-9 before INV-10. */
function naturalCompare(a: string, b: string): number {
  const x = a.toLowerCase().match(/\d+|\D+/g) ?? [];
  const y = b.toLowerCase().match(/\d+|\D+/g) ?? [];
  for (let i = 0; i < Math.min(x.length, y.length); i++) {
    if (x[i] === y[i]) continue;
    const bothNumbers = /^\d/.test(x[i]) && /^\d/.test(y[i]);
    if (bothNumbers && Number(x[i]) !== Number(y[i])) return Number(x[i]) - Number(y[i]);
    return x[i] < y[i] ? -1 : 1;
  }
  return x.length - y.length;
}

/**
 * The order messages go out in: oldest document first, then by number within a
 * day. The list shows the newest first, so it is read from the bottom up.
 */
export function inSendOrder<T extends { date: string; doc_no: string }>(listed: T[]): T[] {
  return [...listed].reverse().sort((a, b) =>
    a.date !== b.date ? (a.date < b.date ? -1 : 1) : naturalCompare(a.doc_no || "", b.doc_no || ""));
}

export type QuickRange = "today" | "7" | "30" | "month";

export const QUICK_RANGES: { key: QuickRange; label: string }[] = [
  { key: "today", label: "Today" },
  { key: "7", label: "7 Days" },
  { key: "30", label: "30 Days" },
  { key: "month", label: "This Month" },
];

const day = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

export function quickRange(range: QuickRange, now: Date = new Date()): { from: string; to: string } {
  const back = (days: number) => new Date(now.getFullYear(), now.getMonth(), now.getDate() - days);
  const from = range === "today" ? now
    : range === "7" ? back(6)
    : range === "30" ? back(29)
    : new Date(now.getFullYear(), now.getMonth(), 1);
  return { from: day(from), to: day(now) };
}
