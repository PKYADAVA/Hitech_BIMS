import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import { CapturedImage } from "@/capture";
import { SaveResult, saveOffline } from "@/offline/save";

import {
  LayerAttachKind, LayerBatchResult, LayerContext, LayerAttachmentState, LayerBlockPage, LayerDetail, LayerFigure, LayerManifest, LayerMasterDetail, LayerMasterRow, LayerOption, LayerPage, LayerReport, LayerRow,
} from "./types";

/** Every Layer path hangs from here, under the app's /api/v1/ base. */
const BASE = "/layer";

type Params = Record<string, string | number | undefined | null>;

function clean(params?: Params): Record<string, string | number> {
  const out: Record<string, string | number> = {};
  for (const [k, v] of Object.entries(params ?? {})) {
    if (v !== undefined && v !== null && v !== "") out[k] = v;
  }
  return out;
}

interface PageMeta { page: number; total: number; has_next: boolean }

async function getPage<T>(path: string, params?: Params): Promise<LayerPage<T>> {
  const resp = await http.get<Envelope<T[]> & { meta: { pagination?: PageMeta } }>(path, { params: clean(params) });
  const meta = resp.data.meta?.pagination;
  return { items: resp.data.data, page: meta?.page ?? 1, total: meta?.total ?? resp.data.data.length,
           hasNext: !!meta?.has_next };
}

export async function fetchManifest(): Promise<LayerManifest> {
  const resp = await http.get<Envelope<LayerManifest>>(`${BASE}/manifest`);
  return resp.data.data;
}

/** A page of blocks. `path` comes from the server, relative to the API root. */
export async function fetchPage(path: string, params?: Record<string, string>): Promise<LayerBlockPage> {
  return (await http.get<Envelope<LayerBlockPage>>(`/${path.replace(/^\/+/, "")}`, { params })).data.data;
}

export async function fetchSummary(): Promise<LayerFigure[]> {
  return (await http.get<Envelope<LayerFigure[]>>(`${BASE}/summary`)).data.data;
}

export const listDocs = (key: string, params?: Params) =>
  getPage<LayerRow>(`${BASE}/docs/${key}/`, params);

export const listMaster = (key: string, params?: Params) =>
  getPage<LayerMasterRow>(`${BASE}/masters/${key}/`, params);

export async function getDoc(key: string, id: number): Promise<LayerDetail> {
  return (await http.get<Envelope<LayerDetail>>(`${BASE}/docs/${key}/${id}/`)).data.data;
}

/** The figures an entry form shows as it is filled in; null until enough is chosen. Nothing is saved. */
export async function fetchContext(key: string, fields: Record<string, unknown>, id?: number): Promise<LayerContext | null> {
  const resp = await http.post<Envelope<{ context: LayerContext | null }>>(
    `${BASE}/docs/${key}/context`, fields, { params: id ? { pk: id } : undefined });
  return resp.data.data.context ?? null;
}

export async function getMaster(key: string, id: number): Promise<LayerMasterDetail> {
  return (await http.get<Envelope<LayerMasterDetail>>(`${BASE}/masters/${key}/${id}/`)).data.data;
}

/** Masters are set up at a desk or on a good connection, so they go straight to the server (no queue). */
export async function saveMaster(key: string, fields: Record<string, unknown>, id?: number): Promise<LayerMasterDetail> {
  const resp = id
    ? await http.put<Envelope<LayerMasterDetail>>(`${BASE}/masters/${key}/${id}/`, fields)
    : await http.post<Envelope<LayerMasterDetail>>(`${BASE}/masters/${key}/`, fields);
  return resp.data.data;
}

export async function actOnMaster(key: string, id: number, action: string): Promise<LayerMasterDetail> {
  return (await http.post<Envelope<LayerMasterDetail>>(`${BASE}/masters/${key}/${id}/action`, { action })).data.data;
}

export async function deleteMaster(key: string, id: number, reason = ""): Promise<void> {
  await http.delete(`${BASE}/masters/${key}/${id}/`, { params: clean({ reason }) });
}

export async function fetchOptions(path: string, params?: Params): Promise<LayerOption[]> {
  // `options_url` comes from the server, relative to the API root. Report filters name theirs
  // without the module prefix, so add it when it is missing.
  const bare = path.replace(/^\/+/, "");
  const url = `/${bare.startsWith("layer/") ? bare : `layer/${bare}`}`;
  return (await http.get<Envelope<LayerOption[]>>(url, { params: clean(params) })).data.data;
}

export async function fetchReport(tab: string, params?: Params): Promise<LayerReport> {
  return (await http.get<Envelope<LayerReport>>(`${BASE}/reports/${tab}/`, { params: clean(params) })).data.data;
}

/**
 * Save a new document. Goes out now with a signal; with none it is kept on the phone and sent
 * later through the same queue every other module uses. `post` also submits and posts it.
 * `files` go in the same request, so the entry and its photos are kept and sent together - only
 * for a document whose attachment rules say `with_entry`.
 */
export function createDoc(key: string, label: string, fields: Record<string, unknown>, post: boolean,
                          date?: string | null,
                          gps?: { latitude: number; longitude: number; accuracy?: number | null } | null,
                          files: CapturedImage[] = []): Promise<SaveResult> {
  return saveOffline({
    type: `layer_${key}`, label, method: "POST", path: `${BASE}/docs/${key}/`, date: date ?? null, gps: gps ?? null,
    body: {
      fields: post ? { ...fields, then: "post" } : fields,
      ...(files.length
        ? { files: files.map((f) => ({ field: "files", uri: f.uri, name: f.name, type: f.mimeType })) }
        : {}),
    },
  });
}

/**
 * Several documents in one go: all saved or none. Kept on the phone and sent later like a single
 * one when there is no signal. `path` is the server's, from the tab's "several at once" rules.
 */
export function createBatch(key: string, label: string, path: string, rows: Record<string, unknown>[],
                            post: boolean, date?: string | null): Promise<SaveResult> {
  return saveOffline({
    type: `layer_${key}`, label, method: "POST", path: `/${path.replace(/^\/+/, "")}`, date: date ?? null,
    body: { fields: post ? { rows, then: "post" } : { rows } },
  });
}

/** Masters are not queued, singly or several at once. */
export async function saveMasterBatch(path: string, rows: Record<string, unknown>[]): Promise<LayerBatchResult> {
  return (await http.post<Envelope<LayerBatchResult>>(`/${path.replace(/^\/+/, "")}`, { rows })).data.data;
}

/** Change a draft, or correct a posted document (``amend_reason`` is required for the latter). */
export async function updateDoc(key: string, id: number, fields: Record<string, unknown>): Promise<LayerDetail> {
  return (await http.put<Envelope<LayerDetail>>(`${BASE}/docs/${key}/${id}/`, fields)).data.data;
}

export async function actOnDoc(key: string, id: number, action: string, reason = ""): Promise<LayerDetail> {
  return (await http.post<Envelope<LayerDetail>>(`${BASE}/docs/${key}/${id}/action`, { action, reason })).data.data;
}

export async function deleteDoc(key: string, id: number, reason = ""): Promise<void> {
  await http.delete(`${BASE}/docs/${key}/${id}/`, { params: clean({ reason }) });
}

/** Files added to a record already on the server go straight there. */
export async function uploadAttachments(kind: LayerAttachKind, key: string, id: number, files: CapturedImage[],
                                        caption = "", fileKind = ""): Promise<LayerAttachmentState & { refused?: string[] }> {
  const form = new FormData();
  for (const f of files) form.append("files", { uri: f.uri, name: f.name, type: f.mimeType } as unknown as Blob);
  if (caption) form.append("caption", caption);
  if (fileKind) form.append("kind", fileKind);
  const resp = await http.post<Envelope<LayerAttachmentState & { refused?: string[] }>>(
    `${BASE}/${kind}/${key}/${id}/attachments`, form, { headers: { "Content-Type": "multipart/form-data" } });
  return resp.data.data;
}

export async function removeAttachment(kind: LayerAttachKind, key: string, id: number, attachment: string): Promise<void> {
  await http.delete(`${BASE}/${kind}/${key}/${id}/attachments`, { params: { attachment } });
}
