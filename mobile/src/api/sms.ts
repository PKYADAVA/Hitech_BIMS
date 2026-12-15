import { http } from "./client";
import { Envelope } from "./types";

export interface SendResult {
  sent: boolean;
  status: string;
  log_id?: number;
  message_id?: string | null;
  error?: string | null;
}

/* --------------------------- SMS Transaction ----------------------------- */

export interface SmsOption {
  id: string | number;
  name: string;
}

/** A document type the transaction screen can pull (sales, chick_receipt, ...). */
export interface SmsDocSource {
  key: string;
  label: string;
  party_type: string;
  module: string;
  transaction: string;
  /** Its documents are filed against a branch or location. */
  has_location: boolean;
}

export interface SmsTransactionOptions {
  sources: SmsDocSource[];
  party_types: { key: string; label: string; options: SmsOption[] }[];
  locations: { label: string; options: SmsOption[] }[];
  templates: {
    id: number; name: string; body: string; module: string; module_display: string; transaction: string;
  }[];
  /** CompanyName, UserName and the like, which the server fills in at send time. */
  generics: Record<string, string>;
  may_send: boolean;
}

export async function fetchTransactionOptions(): Promise<SmsTransactionOptions> {
  return (await http.get<Envelope<SmsTransactionOptions>>("/sms/transaction/options")).data.data;
}

export interface SmsSentRecord {
  template_id: number;
  template_name: string;
  mobile: string;
  sent_at: string;
}

/** One document eligible for SMS — a row from a doc source. */
export interface SmsDocRow {
  doc_id: number | string;
  date: string;
  party_type: string;
  party_id: number;
  party_name: string;
  mobile: string;
  doc_no: string;
  amount: string;
  context: Record<string, string>;
  /** The DOC_SOURCES key this row came from (set even when browsing "All"). */
  module: string;
  sent_history: SmsSentRecord[];
  already_sent: boolean;
  /** WhatsApp sends of the same document; empty unless the user may see them. */
  other_history: SmsSentRecord[];
}

/** The web page's rows. Omit `module` for every document type (party then does not apply). */
export async function fetchTransactionDocuments(params: {
  module?: string;
  from_date?: string;
  to_date?: string;
  party?: number | string;
  location?: string;
}): Promise<{ rows: SmsDocRow[]; other_visible: boolean }> {
  const resp = await http.get<Envelope<{ rows: SmsDocRow[]; other_visible: boolean }>>(
    "/sms/transaction/documents", { params });
  return resp.data.data;
}

export interface TransactionSendResult extends SendResult {
  duplicate?: boolean;
}

/** Render + send one document's SMS. `force` re-sends past the 1-minute duplicate guard. */
export async function sendTransactionDocument(body: {
  module: string;
  doc_id: number | string;
  template_id: number;
  force?: boolean;
}): Promise<TransactionSendResult> {
  const resp = await http.post<Envelope<TransactionSendResult>>("/sms/transaction/send", body);
  return resp.data.data;
}

/** Render + send a template to a phone number. `context` fills {placeholder}s. */
export async function sendTemplate(
  templateId: number,
  body: { phone: string; party_name?: string; context?: Record<string, string> }
): Promise<SendResult> {
  const resp = await http.post<Envelope<SendResult>>(`/sms/templates/${templateId}/send`, body);
  return resp.data.data;
}

/** Re-send a failed message, keeping an audit trail. */
export async function retryMessage(messageId: number): Promise<SendResult> {
  const resp = await http.post<Envelope<SendResult>>(`/sms/messages/${messageId}/retry`, {});
  return resp.data.data;
}

/** Placeholders in a template body, e.g. "Hi {name}, {doc_no}" -> ["name","doc_no"]. */
export function extractPlaceholders(body: string): string[] {
  const out = new Set<string>();
  const re = /\{(\w+)\}/g;
  let m: RegExpExecArray | null;
  while ((m = re.exec(body || "")) !== null) out.add(m[1]);
  return [...out];
}

/* ------------------------------ History ---------------------------------- */

export interface SmsMessageRow {
  id: number;
  created_at: string;
  party_type: string;
  party_name: string;
  mobile: string;
  module_label: string;
  document_no: string;
  template_name: string;
  message: string;
  char_count: number;
  sms_parts: number;
  is_unicode: boolean;
  status: string;
  error_message: string;
  gateway_message_id: string;
  gateway_response: unknown;
  retry_count: number;
  retry_of: number | null;
  sent_by: string;
  delivery_time: string;
  can_retry: boolean;
}

export interface SmsHistory {
  rows: SmsMessageRow[];
  stats: {
    today: number; delivered: number; failed: number; pending: number;
    success_rate: number; month: number;
  };
  filters: { modules: SmsOption[]; templates: SmsOption[]; statuses: SmsOption[] };
  may_retry: boolean;
}

export async function fetchHistory(params: Record<string, string>): Promise<SmsHistory> {
  return (await http.get<Envelope<SmsHistory>>("/sms/history", { params })).data.data;
}

/* ------------------------------ Settings --------------------------------- */

export interface SmsSettingsState {
  enabled: boolean;
  mock: boolean;
  sender_id: string;
  entity_id: string;
  default_country_code: string;
  api_key_in_db: boolean;
  api_key_effective: boolean;
  effective: {
    enabled: boolean; mock: boolean; provider: string; sender_id: string;
    entity_id: string; country_code: string;
  };
  can_edit: boolean;
}

export async function fetchSettings(): Promise<SmsSettingsState> {
  return (await http.get<Envelope<SmsSettingsState>>("/sms/settings-page")).data.data;
}

export async function saveSettings(body: {
  enabled: boolean;
  mock: boolean;
  sender_id: string;
  entity_id: string;
  api_key: string;
  clear_api_key: boolean;
  default_country_code: string;
}): Promise<void> {
  await http.post("/sms/settings-page", body);
}

export async function sendTestSms(body: { mobile: string; message: string }) {
  const resp = await http.post<Envelope<{
    success: boolean; status: string; error: string | null; message_id: string | null;
  }>>("/sms/settings-page/test", body);
  return resp.data.data;
}

/* ------------------------------ Templates -------------------------------- */

export interface SmsTemplateOptions {
  modules: SmsOption[];
  transactions: Record<string, SmsOption[]>;
  categories: SmsOption[];
  sms_types: SmsOption[];
  variables: { name: string; hint: string }[];
  transaction_variables: Record<string, string[]>;
  generic_variables: string[];
  can_send: boolean;
}

export async function fetchTemplateOptions(): Promise<SmsTemplateOptions> {
  return (await http.get<Envelope<SmsTemplateOptions>>("/sms/template-options")).data.data;
}

export type SmsTemplateValues = Record<
  "key" | "module" | "transaction" | "name" | "category" | "sms_type" | "sender_id"
  | "description" | "dlt_template_id" | "body", string>;

export async function fetchTemplate(id: number): Promise<SmsTemplateValues> {
  return (await http.get<Envelope<SmsTemplateValues>>(`/sms/templates/${id}/`)).data.data;
}

export async function saveTemplate(id: number | undefined, values: SmsTemplateValues): Promise<void> {
  if (id) await http.patch(`/sms/templates/${id}/`, values);
  else await http.post("/sms/templates/", values);
}

export async function setTemplateActive(id: number, is_active: boolean): Promise<void> {
  await http.patch(`/sms/templates/${id}/`, { is_active });
}

export async function deleteTemplate(id: number): Promise<void> {
  await http.delete(`/sms/templates/${id}/`);
}
