import type { WhatsappTemplateChoice } from "@/utils/whatsappPreview";
import { http } from "./client";
import type { SmsDocRow, SmsOption, SmsTransactionOptions } from "./sms";
import { Envelope } from "./types";

export interface WhatsappDocument {
  document: { doc_no: string; date: string; party_name: string; amount: string; label: string };
  mobile: string;
  mobile_ok: boolean;
  templates: WhatsappTemplateChoice[];
  history: { template_name: string; status: string; sent_at: string; sent_by: string }[];
}

export interface WhatsappResult {
  success: boolean;
  /** The same message went to this number within the last minute. */
  duplicate: boolean;
  status: string;
  error: string;
}

const path = (module: string, docId: number) => `/whatsapp/document/${module}/${docId}`;

export async function fetchWhatsappDocument(module: string, docId: number) {
  const resp = await http.get<Envelope<WhatsappDocument>>(path(module, docId));
  return resp.data.data;
}

/**
 * Sent straight to the server, never queued: a message held on the phone would
 * go out hours later without anyone looking at it.
 */
export async function sendWhatsapp(module: string, docId: number, templateId: number, force: boolean) {
  const resp = await http.post<Envelope<WhatsappResult>>(path(module, docId), {
    template_id: templateId, force,
  });
  return resp.data.data;
}

const read = async <T,>(url: string, params?: object): Promise<T> =>
  (await http.get<Envelope<T>>(url, { params })).data.data;
const write = async <T,>(url: string, body: object = {}): Promise<T> =>
  (await http.post<Envelope<T>>(url, body)).data.data;

/** What a send from the phone's WhatsApp screens came to. */
export interface WhatsappSent {
  sent: boolean;
  duplicate?: boolean;
  status: string;
  error: string;
  message_id?: string;
}

/* ------------------------- Transaction Messaging ------------------------- */

export interface WhatsappTransactionTemplate {
  id: number;
  name: string;
  template_name: string;
  /** The ERP fields that fill the approved template's {{1}}, {{2}}, in order. */
  parameter_map: string[];
  module: string;
  module_display: string;
  transaction: string;
}

export type WhatsappTransactionOptions =
  Omit<SmsTransactionOptions, "templates"> & { templates: WhatsappTransactionTemplate[] };

export const fetchWhatsappTransactionOptions = () =>
  read<WhatsappTransactionOptions>("/whatsapp/transaction/options");

export const fetchWhatsappTransactionDocuments = (params: object) =>
  read<{ rows: SmsDocRow[]; other_visible: boolean }>("/whatsapp/transaction/documents", params);

export const sendWhatsappTransaction = (body: {
  module: string;
  doc_id: number | string;
  template_id: number;
  force?: boolean;
}) => write<WhatsappSent>("/whatsapp/transaction/send", body);

/** True known, false no record of it, null could not tell. A hint, never a block. */
export const checkContact = async (phone: string) =>
  (await read<{ known: boolean | null }>("/whatsapp/contact-check", { phone })).known;

/* ------------------------------ History ---------------------------------- */

export interface WhatsappMessageRow {
  id: number;
  created_at: string;
  party_type: string;
  party_name: string;
  mobile: string;
  module_label: string;
  document_no: string;
  template_name: string;
  status: string;
  wamid: string;
  has_provider_id: boolean;
  sent_content: string;
  gateway_response: unknown;
  error_message: string;
  retry_count: number;
  retry_of: number | null;
  sent_by: string;
  can_retry: boolean;
  can_refresh: boolean;
}

export interface WhatsappHistory {
  rows: WhatsappMessageRow[];
  stats: {
    today: number; delivered: number; failed: number; pending: number;
    success_rate: number; month: number;
  };
  filters: { modules: SmsOption[]; templates: SmsOption[]; statuses: SmsOption[] };
  may_retry: boolean;
}

export const fetchWhatsappHistory = (params: Record<string, string>) =>
  read<WhatsappHistory>("/whatsapp/history", params);

export const retryWhatsapp = (id: number) => write<WhatsappSent>(`/whatsapp/history/${id}/retry`);

export const refreshWhatsappStatus = (id: number) =>
  write<{ status: string }>(`/whatsapp/history/${id}/refresh-status`);

export async function refreshPendingWhatsapp(filters: Record<string, string>) {
  const resp = await http.post<Envelope<{
    checked: number; updated: number; unchanged: number; failed: number; more_pending: boolean;
  }>>("/whatsapp/history/refresh-status", {}, { params: filters });
  return resp.data.data;
}

/* ------------------------------ Templates -------------------------------- */

export interface WhatsappTemplateOptions {
  modules: SmsOption[];
  transactions: Record<string, SmsOption[]>;
  categories: SmsOption[];
  header_types: SmsOption[];
  variables: { name: string; hint: string }[];
  transaction_variables: Record<string, string[]>;
  generic_variables: string[];
  can_send: boolean;
}

export const fetchWhatsappTemplateOptions = () =>
  read<WhatsappTemplateOptions>("/whatsapp/template-options");

export interface WhatsappTemplateValues {
  key: string;
  module: string;
  transaction: string;
  name: string;
  template_name: string;
  language: string;
  category: string;
  header_type: string;
  header_media_url: string;
  description: string;
  body_preview: string;
  parameter_map: string[];
}

export const fetchWhatsappTemplate = (id: number) =>
  read<WhatsappTemplateValues>(`/whatsapp/templates/${id}/`);

export async function saveWhatsappTemplate(id: number | undefined, values: WhatsappTemplateValues) {
  if (id) await http.patch(`/whatsapp/templates/${id}/`, values);
  else await http.post("/whatsapp/templates/", values);
}

export async function setWhatsappTemplateActive(id: number, is_active: boolean) {
  await http.patch(`/whatsapp/templates/${id}/`, { is_active });
}

export async function deleteWhatsappTemplate(id: number) {
  await http.delete(`/whatsapp/templates/${id}/`);
}

export const sendFromTemplate = (id: number, phone: string, values: Record<string, string>) =>
  write<WhatsappSent>(`/whatsapp/templates/${id}/send`, { phone, values });

/* ------------------------------ Settings --------------------------------- */

export interface WhatsappSettingsState {
  enabled: boolean;
  mock: boolean;
  api_key_in_db: boolean;
  api_key_effective: boolean;
  effective: { enabled: boolean; mock: boolean; provider: string; base_url: string };
  templates: { id: number; name: string; template_name: string; parameter_map: string[] }[];
  can_edit: boolean;
}

export const fetchWhatsappSettings = () =>
  read<WhatsappSettingsState>("/whatsapp/settings-page");

export async function saveWhatsappSettings(body: {
  enabled: boolean; mock: boolean; api_key: string; clear_api_key: boolean;
}) {
  await http.post("/whatsapp/settings-page", body);
}

export const sendTestWhatsapp = (body: {
  mobile: string; template_id: number; parameters: Record<string, string>;
}) => write<{
  success: boolean; status: string; error: string | null; message_id: string | null;
}>("/whatsapp/settings-page/test", body);

/* ---------------------------- Conversations ------------------------------ */

export interface WhatsappContact {
  mobile: string;
  party_name: string;
  party_type: string;
}

export interface WhatsappBubble {
  id: string | number;
  direction: string;
  type: string;
  status: string;
  preview: string;
  media_id: string | null;
  created_at: string;
}

export const fetchRecentContacts = async () =>
  (await read<{ contacts: WhatsappContact[] }>("/whatsapp/conversations/contacts")).contacts;

export const fetchThread = async (phone: string) =>
  (await read<{ messages: WhatsappBubble[] }>("/whatsapp/conversations/thread", { phone })).messages;

export const fetchMediaLink = async (media_id: string) =>
  (await read<{ download_url?: string }>("/whatsapp/conversations/media", { media_id })).download_url;

export const sendReply = (phone: string, body: string) =>
  write<WhatsappSent>("/whatsapp/conversations/reply", { phone, body });

export const syncContact = (contact: { name: string; phone: string; party_type: string }) =>
  write<object>("/whatsapp/conversations/sync-contact", contact);
