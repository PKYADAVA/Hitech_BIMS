import type { WhatsappTemplateChoice } from "@/utils/whatsappPreview";
import { http } from "./client";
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
