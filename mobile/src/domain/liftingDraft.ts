/**
 * A lifting kept on the phone while it is weighed.
 *
 * The draft is the source of truth until the challan is posted: every accepted
 * weighment lands here first (see offline/liftingDraft.ts for the storage), so a
 * crash, a dead battery or no signal loses nothing, and "resume" is just
 * opening the draft again. The server copy catches up when there is a signal.
 *
 * Pure functions only — each returns a new draft, so a screen can hold one in
 * state and the tests can walk it through a whole lifting.
 */
import {
  Checklist, emptyChecklist, Header, LiftStatus, nextSerial, OTHER, renumber, Stroke, totals,
  Weighment, WeighSource,
} from "./lifting";

export interface Photos {
  vehicle: string[];
  dispatch: string[];
}

/** What the screens show about things the draft only holds ids for — kept so it reads offline. */
export interface Labels {
  farm: string;
  batch: string;
  shed: string;
  customer: string;
  farmer: string;
  supervisor: string;
}

export interface Stock {
  available: number | null;
  ageDays: number | null;
  /** Feed on hand, one line per feed item, as Inventory says. */
  feed: { name: string; balance: string }[];
}

export interface LiftingDraft {
  /** The challan's client_uuid: how the phone and the server recognise the same lifting. */
  uuid: string;
  serverId: number | null;
  challanNo: string | null;
  status: LiftStatus;
  header: Header;
  labels: Labels;
  stock: Stock;
  weighments: Weighment[];
  /** Rows the server is known to hold, so a delete here is a delete there. */
  syncedUuids: string[];
  checklist: Checklist;
  supervisorSignature: Stroke[] | null;
  buyerSignature: Stroke[] | null;
  liftStart: string | null;
  liftEnd: string | null;
  vehicleOut: string | null;
  remarks: string;
  latitude: string;
  longitude: string;
  place: string;
  photos: Photos;
  /** Which step the person was on, so resume lands where they left off. */
  step: 1 | 2 | 3;
  /** Handed to the sync queue: read-only here until the server confirms. */
  queued: boolean;
  createdAt: string;
  updatedAt: string;
}

export const blankHeader = (date: string): Header => ({
  date, farm: "", batch: "", shed: "", saleType: "customer", customer: "", vehicle: "", driver: "",
  supervisor: "", supervisorOther: "",
});

export function newDraft(uuid: string, date: string, now: string): LiftingDraft {
  return {
    uuid, serverId: null, challanNo: null, status: "draft",
    header: blankHeader(date),
    labels: { farm: "", batch: "", shed: "", customer: "", farmer: "", supervisor: "" },
    stock: { available: null, ageDays: null, feed: [] },
    weighments: [], syncedUuids: [],
    checklist: emptyChecklist(), supervisorSignature: null, buyerSignature: null,
    liftStart: null, liftEnd: null, vehicleOut: null, remarks: "",
    latitude: "", longitude: "", place: "",
    photos: { vehicle: [], dispatch: [] },
    step: 1, queued: false, createdAt: now, updatedAt: now,
  };
}

const touch = (d: LiftingDraft, now: string, over: Partial<LiftingDraft>): LiftingDraft => ({
  ...d, ...over, updatedAt: now,
});

/** Locked once handed to the queue or posted: nothing here may change under a sync in flight. */
export const isLocked = (d: LiftingDraft): boolean =>
  d.queued || d.status === "posted" || d.status === "cancelled";

/**
 * Whether the phone's saved copy of a challan should be replaced by the server's when it is opened.
 *
 * Only for one that is finished (posted or cancelled) and not waiting in the sync queue: nothing on
 * the phone can still be newer than the server's copy of it, and an older copy of the app saved it
 * without the checklist, signatures and remarks. An open lifting is never replaced — the phone's copy
 * may hold weighments the server has not seen.
 */
export const staleFinishedCopy = (d: LiftingDraft): boolean =>
  !d.queued && (d.status === "posted" || d.status === "cancelled") && d.serverId != null;

/** The supervisor's display name, whichever way they were chosen. */
export const supervisorName = (d: LiftingDraft): string =>
  d.header.supervisor === OTHER ? d.header.supervisorOther.trim() : d.labels.supervisor;

/* ------------------------------------------------------------- weighments */

export interface NewWeighment {
  uuid: string;
  birds: number;
  weight: string;
  source: WeighSource;
  deviceId?: string;
}

/**
 * Accept a reading. The first one starts the lifting clock; any change to the weighments
 * un-ticks the confirmation, because what was verified is no longer what is there.
 */
export function addWeighment(d: LiftingDraft, w: NewWeighment, now: string): LiftingDraft {
  const row: Weighment = {
    uuid: w.uuid, serial: nextSerial(d.weighments), birds: w.birds, weight: w.weight,
    source: w.source, deviceId: w.deviceId ?? "", capturedAt: now,
  };
  return touch(d, now, {
    weighments: [...d.weighments, row],
    status: d.status === "draft" ? "in_progress" : d.status,
    liftStart: d.liftStart ?? now,
    checklist: emptyChecklist(),
  });
}

export function editWeighment(
  d: LiftingDraft, uuid: string, change: { birds: number; weight: string }, now: string,
): LiftingDraft {
  return touch(d, now, {
    weighments: d.weighments.map((r) => (r.uuid === uuid ? { ...r, ...change } : r)),
    checklist: emptyChecklist(),
  });
}

export function deleteWeighment(d: LiftingDraft, uuid: string, now: string): LiftingDraft {
  return touch(d, now, {
    weighments: renumber(d.weighments.filter((r) => r.uuid !== uuid)),
    checklist: emptyChecklist(),
  });
}

/** An empty row added by hand: the next serial, to be filled in on the grid. */
export const draftTotals = (d: LiftingDraft) => totals(d.weighments);

/** Weighments the server has not been given yet (or has had edited since). */
export const unsyncedRows = (d: LiftingDraft): Weighment[] => {
  const known = new Set(d.syncedUuids);
  return d.weighments.filter((r) => !known.has(r.uuid));
};

/** Everything the server needs to match its rows to ours. */
export const hasPendingWork = (d: LiftingDraft): boolean =>
  !d.serverId || unsyncedRows(d).length > 0 || d.syncedUuids.length !== d.weighments.length;

/* ----------------------------------------------------------------- state */

/** Ready to move to the confirmation step. */
export function canConfirm(d: LiftingDraft): boolean {
  return d.weighments.length > 0 && totals(d.weighments).birds > 0;
}

export function setPhotos(d: LiftingDraft, photos: Photos, now: string): LiftingDraft {
  return touch(d, now, { photos });
}

export function patchDraft(d: LiftingDraft, change: Partial<LiftingDraft>, now: string): LiftingDraft {
  return touch(d, now, change);
}

/** A short line for a register row of something not yet on the server. */
export function localSummary(d: LiftingDraft) {
  const t = totals(d.weighments);
  return { birds: t.birds, weight: t.weight, rows: t.rows };
}
