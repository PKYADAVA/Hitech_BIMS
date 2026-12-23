import { onlineManager } from "@tanstack/react-query";

import { ApiError, Envelope, Row } from "@/api/types";
import { createResource, getResource, listResource } from "@/api/resources";
import { http } from "@/api/client";
import {
  confirmFields, createFields, cleanStrokes, emptyChecklist, Stroke, totals, weighmentFields,
} from "@/domain/lifting";
import { LiftingDraft, Stock, newDraft, patchDraft } from "@/domain/liftingDraft";
import { writeThrough } from "@/net/writeThrough";

export const CHALLANS = "/broiler/lifting-challans/";
export const PHOTOS = "/broiler/lifting-photos/";

/** What the server says, in words — its workflow refusals come in `fields.detail`. */
export function errorText(e: unknown): string {
  if (e instanceof ApiError) {
    const detail = e.fields?.detail;
    if (detail?.length) return detail.join(" ");
    const first = Object.values(e.fields ?? {})[0];
    if (first?.length) return first.join(" ");
    return e.message;
  }
  return (e as Error)?.message || "Something went wrong.";
}

/* ----------------------------------------------------------------- reading */

export interface StockPanel {
  batch: number | null;
  batch_name: string;
  shed: number | null;
  shed_name: string;
  age_days: number | null;
  available_birds: number;
  feed: { name: string; balance: string }[];
}

export async function fetchStock(farm: string, batch?: string): Promise<StockPanel> {
  const resp = await http.get<Envelope<StockPanel>>(`${CHALLANS}stock/`, { params: { farm, batch: batch || undefined } });
  return resp.data.data;
}

export interface Summary {
  today_count: number;
  birds: number;
  weight: string;
  pending_challans: number;
}

export async function fetchSummary(): Promise<Summary> {
  const resp = await http.get<Envelope<Summary>>(`${CHALLANS}summary/`);
  return resp.data.data;
}

export const listChallans = (params?: Record<string, string | number | undefined>) =>
  listResource<Row>(CHALLANS, params);

/** Every challan the filters match, page after page, for a printout. Stops at a thousand. */
export async function fetchAllChallans(params?: Record<string, string | number | undefined>): Promise<Row[]> {
  const out: Row[] = [];
  let page = await listChallans({ page_size: 100, ...params });
  for (;;) {
    out.push(...page.items);
    const next = page.pagination?.next;
    if (!next || out.length >= 1000) return out;
    page = await listResource<Row>(next);
  }
}

export const getChallan = (id: number | string) => getResource<Row>(CHALLANS, id);

/**
 * The challan as the website prints it — the same pink Ready Bird Delivery Challan, drawn by the
 * server's own template, so paper from the phone and from the website match. Needs a signal.
 */
export async function fetchChallanSheet(id: number): Promise<string> {
  const resp = await http.get<string>(`${CHALLANS}${id}/print-html/`, {
    responseType: "text", transformResponse: (data) => data,
  });
  const html = String(resp.data ?? "");
  if (!/<html/i.test(html)) throw new Error("The server did not send a printable challan.");
  return html;
}

/** The server saying the challan is not there: deleted on the website (404), or removed for good (410). */
export function isGoneOnServer(e: unknown): boolean {
  return e instanceof ApiError && (e.status === 404 || e.status === 410);
}

/**
 * Whether the website still holds this challan. false only when the server says it is gone; with no
 * signal, or any other trouble, the answer is true — a phone must never discard its copy on a guess.
 */
export async function stillOnServer(id: number): Promise<boolean> {
  if (!onlineManager.isOnline()) return true;
  try {
    await getChallan(id);
    return true;
  } catch (e) {
    return !isGoneOnServer(e);
  }
}

export const stockOf = (s: StockPanel): Stock => ({
  available: s.available_birds, ageDays: s.age_days, feed: s.feed ?? [],
});

/**
 * A draft built from a challan that only the server holds — started on another phone, or this
 * phone's copy was cleared. Its rows are all known to the server, so they start "synced".
 */
export async function draftFromServer(row: Row, now: string): Promise<LiftingDraft> {
  const full = await getChallan(row.id as number);
  const d = newDraft(String(full.client_uuid ?? ""), String(full.date), now);
  const weighments = ((full.weighments as Row[] | null) ?? []).map((w) => ({
    uuid: String(w.client_uuid ?? ""), serial: Number(w.serial), birds: Number(w.birds),
    weight: String(w.weight), source: (w.source as "manual" | "scale") ?? "manual",
    deviceId: String(w.device_id ?? ""), capturedAt: String(w.captured_at ?? now),
  }));
  const text = (v: unknown) => (v == null ? "" : String(v));
  return patchDraft(d, {
    serverId: Number(full.id), challanNo: text(full.challan_no), status: full.status as LiftingDraft["status"],
    header: {
      date: text(full.date), farm: text(full.farm), batch: text(full.batch), shed: text(full.shed),
      saleType: (full.sale_type as "customer" | "farmer") ?? "customer", customer: text(full.customer),
      vehicle: text(full.vehicle), driver: text(full.driver),
      supervisor: full.lifting_supervisor ? text(full.lifting_supervisor)
        : full.lifting_supervisor_other ? "__other__" : "",
      supervisorOther: text(full.lifting_supervisor_other),
    },
    labels: {
      farm: text(full.farm_label), batch: text(full.batch_label), shed: text(full.shed_label),
      customer: text(full.customer_label), farmer: text(full.farmer_label),
      supervisor: text(full.lifting_supervisor_label),
    },
    weighments, syncedUuids: weighments.map((w) => w.uuid),
    liftStart: (full.lift_start as string) ?? null, liftEnd: (full.lift_end as string) ?? null,
    vehicleOut: (full.vehicle_out as string) ?? null,
    // What was verified and signed at the farm, so a challan opened from the server reads as it was left.
    checklist: { ...emptyChecklist(), ...((full.checklist as Record<string, boolean> | null) ?? {}) },
    supervisorSignature: (full.supervisor_signature as Stroke[] | null)?.length ? (full.supervisor_signature as Stroke[]) : null,
    buyerSignature: (full.buyer_signature as Stroke[] | null)?.length ? (full.buyer_signature as Stroke[]) : null,
    remarks: text(full.remarks),
    latitude: text(full.lift_latitude), longitude: text(full.lift_longitude), place: text(full.lift_place),
    step: weighments.length ? 2 : 1,
  }, now);
}

/* ------------------------------------------------------- keeping it in step */

const headerFields = (d: LiftingDraft) => createFields({
  uuid: d.uuid, header: d.header, latitude: d.latitude, longitude: d.longitude, place: d.place,
});

/**
 * Bring the server's copy level with the phone's, if there is a signal — and quietly give up if not.
 *
 * Called after each accepted weighment so the server's draft follows the supervisor, but it is never
 * waited on: the draft on the phone is what the screen trusts. Returns what changed, to be merged
 * into the draft; an empty object means nothing was done (offline, locked, or a refusal).
 */
export async function pushDraft(d: LiftingDraft): Promise<Partial<LiftingDraft>> {
  if (!onlineManager.isOnline() || d.queued || d.status === "posted" || d.status === "cancelled") return {};
  const change: Partial<LiftingDraft> = {};
  try {
    let id = d.serverId;
    if (!id) {
      const made = await createResource<Row>(CHALLANS, headerFields(d) as Partial<Row>);
      id = Number(made.id);
      change.serverId = id;
      change.challanNo = String(made.challan_no ?? "");
    }
    const resp = await http.post<Envelope<{ saved: { client_uuid: string }[]; conflicts: unknown[] }>>(
      `${CHALLANS}${id}/sync-weighments/`,
      { replace: true, known_uuids: d.syncedUuids, weighments: d.weighments.map(weighmentFields) });
    const out = resp.data.data;
    if (!out.conflicts.length) change.syncedUuids = d.weighments.map((w) => w.uuid);
    else change.syncedUuids = out.saved.map((s) => s.client_uuid);
  } catch {
    // No signal, or the server said no. The phone's copy is complete either way, and the
    // confirmation step sends it again and shows any refusal then.
  }
  return change;
}

/* -------------------------------------------------------------- the posting */

/**
 * Close a lifting that was never posted. One only the phone knows about needs nothing from the
 * server; one the server already holds is cancelled there too, which needs a signal.
 */
export async function cancelLifting(d: LiftingDraft, reason: string): Promise<void> {
  if (!d.serverId) return;
  await cancelOnServer(d.serverId, reason);
}

/** Cancel a challan the server holds. Needs a signal, and says so when there is none. */
export async function cancelOnServer(id: number, reason: string): Promise<void> {
  if (!onlineManager.isOnline()) {
    throw new Error("This challan is already saved on the server, so cancelling it needs a signal. Try again when you are online.");
  }
  await http.post(`${CHALLANS}${id}/cancel/`, { reason });
}

/** Take a posted challan back for correction: its birds go back to the flock. Needs a signal and a reason. */
export async function reopenOnServer(id: number, reason: string): Promise<void> {
  if (!onlineManager.isOnline()) {
    throw new Error("Reopening a posted challan needs a signal. Try again when you are online.");
  }
  await http.post(`${CHALLANS}${id}/reopen/`, { reason });
}

/** Delete a draft or cancelled challan the server holds. Needs a signal, and says so when there is none. */
export async function deleteOnServer(id: number): Promise<void> {
  if (!onlineManager.isOnline()) {
    throw new Error("This challan is already saved on the server, so deleting it needs a signal. Try again when you are online.");
  }
  try {
    await http.delete(`${CHALLANS}${id}/`);
  } catch (e) {
    // Already deleted on the website: the challan is gone, which is what was asked for.
    if (!isGoneOnServer(e)) throw e;
  }
}

export interface SubmitResult {
  /** The posted challan, when it reached the server now. */
  posted: Row | null;
  /** Some step is waiting in the sync queue instead. */
  queued: boolean;
}

export class WeighmentConflict extends Error {
  constructor(public count: number) {
    super(`${count} weighment${count === 1 ? "" : "s"} on the server differ from this phone. `
      + "Another phone may have added or changed rows — open the challan and check them.");
    this.name = "WeighmentConflict";
  }
}

/**
 * Confirm & Post.
 *
 * Each step goes through the app's normal write path: with a signal it is sent at once, without
 * one it is filed in the offline queue behind the step before it, so the same chain completes
 * itself when the phone is back in range. Every step is safe to repeat — the challan and each
 * weighment carry the phone's own UUIDs — which is also what makes a retry after a dropped
 * connection harmless.
 *
 * `progress` is called as steps succeed, so a later refusal (not enough birds in the batch, say)
 * leaves the draft knowing what the server already holds.
 */
export async function submitLifting(
  d: LiftingDraft,
  progress: (change: Partial<LiftingDraft>) => void,
): Promise<SubmitResult> {
  const scope = { farm_id: d.header.farm, batch_id: d.header.batch || null };
  const date = d.header.date;
  let ref: string | number | null = d.serverId;
  let dep: string | null = null;
  let queued = false;
  const track = (r: { queued: boolean; localId?: string }) => {
    if (r.queued) { queued = true; dep = r.localId ?? null; }
  };

  if (ref == null) {
    const r = await writeThrough({
      label: "Lifting challan", type: "lifting_challan", method: "POST", path: CHALLANS,
      body: { fields: headerFields(d) }, producesId: true, date, scope,
    });
    if (r.queued) { ref = r.id; track(r); }
    else {
      const row = r.data as Row;
      ref = Number(row.id);
      progress({ serverId: ref, challanNo: String(row.challan_no ?? "") });
    }
  }

  const w = await writeThrough({
    label: "Lifting weighments", type: "lifting_weighments", method: "POST",
    path: `${CHALLANS}${ref}/sync-weighments/`,
    body: { fields: { replace: true, known_uuids: d.syncedUuids, weighments: d.weighments.map(weighmentFields) } },
    dependsOn: dep, date, scope,
  });
  if (w.queued) track(w);
  else {
    const out = w.data as { conflicts?: unknown[]; saved?: { client_uuid: string }[] };
    if (out?.conflicts?.length) throw new WeighmentConflict(out.conflicts.length);
    progress({ syncedUuids: d.weighments.map((x) => x.uuid) });
  }

  const confirm = confirmFields({
    checklist: d.checklist,
    supervisorSignature: d.supervisorSignature ? cleanStrokes(d.supervisorSignature) : null,
    buyerSignature: d.buyerSignature ? cleanStrokes(d.buyerSignature) : null,
    liftStart: d.liftStart, liftEnd: d.liftEnd, vehicleOut: d.vehicleOut, remarks: d.remarks,
  });
  const p = await writeThrough({
    label: "Lifting confirmation", type: "lifting_confirm", method: "PATCH", path: `${CHALLANS}${ref}/`,
    body: { fields: { ...confirm, lift_latitude: d.latitude || null, lift_longitude: d.longitude || null, lift_place: d.place } },
    dependsOn: dep, date, scope,
  });
  track(p);

  for (const kind of ["vehicle", "dispatch"] as const) {
    for (const uri of d.photos[kind]) {
      try {
        const ph = await writeThrough({
          label: "Lifting photo", type: "lifting_photo", method: "POST", path: PHOTOS,
          body: { fields: { challan: ref, kind }, files: [{ field: "image", uri }] },
          dependsOn: dep, date, scope,
        });
        track(ph);
      } catch {
        // A photo that would not go is not worth holding up the posting for.
      }
    }
  }

  const t = totals(d.weighments);
  const post = await writeThrough({
    label: "Post lifting", type: "lifting_post", method: "POST", path: `${CHALLANS}${ref}/post/`,
    body: { fields: { expected_birds: t.birds, expected_weight: t.weight } },
    dependsOn: dep, date, scope,
  });
  track(post);

  return { posted: post.queued ? null : (post.data as Row), queued };
}
