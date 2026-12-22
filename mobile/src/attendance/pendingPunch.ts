/**
 * A Punch Out, from the tap until the server has it. It is written to the phone
 * before anything is sent, so that no signal, a Wi-Fi sign-in page or a closed
 * app cannot lose it. Punching in is never kept.
 *
 * It leaves the phone only when the server's answer confirms it, naming this
 * person and this request. One the server refuses is not deleted unless the
 * person was there to be told.
 */
import AsyncStorage from "@react-native-async-storage/async-storage";
import * as FileSystem from "expo-file-system/legacy";
import { create } from "zustand";

import { MyAttendance, postPunch } from "@/api/myAttendance";
import { queryClient } from "@/query/queryClient";
import { notify } from "@/ui/confirm";

/** Waiting to be delivered, oldest first: one entry as it is, or a list of several. */
const KEY = "bims.punch.pending";
/** Refused by the server: kept, with its reason, until the person deals with it. */
const REFUSED_KEY = "bims.punch.refused";
/** A request half way or a stored answer this old is passed by under a new name. */
const STUCK_MS = 15 * 60 * 1000;

export interface PendingPunch {
  user: string;
  /** When Punch Out was tapped, on the phone's clock. */
  occurred_at: string;
  latitude: string;
  longitude: string;
  attendance_type: string;
  remarks: string;
  photo?: string;
}

export interface RefusedPunch extends PendingPunch {
  /** What the server said. */
  reason: string;
  /** Refused for the place it was made: it may not be sent again. */
  final?: boolean;
}

/** The server's reply to a punch out it has. */
export interface PunchedOut {
  message: string;
  time: string;
  date: string;
}

export type Delivery =
  | { state: "confirmed"; done: PunchedOut }
  | { state: "refused"; error: Error; final: boolean }
  /** Not known to have arrived: still on the phone, to be sent again. */
  | { state: "kept"; noSignal: boolean };

export const usePendingPunch = create<{ pending: PendingPunch | null }>(() => ({ pending: null }));
export const useRefusedPunches = create<{ refused: RefusedPunch[] }>(() => ({ refused: [] }));

async function read<T extends PendingPunch = PendingPunch>(key: string): Promise<T[]> {
  try {
    const stored = JSON.parse((await AsyncStorage.getItem(key)) ?? "null");
    return Array.isArray(stored) ? stored : stored ? [stored] : [];
  } catch {
    return [];
  }
}

async function write(key: string, entries: PendingPunch[]): Promise<void> {
  if (!entries.length) await AsyncStorage.removeItem(key);
  // A single waiting punch keeps the shape earlier versions of the app read.
  else await AsyncStorage.setItem(key, JSON.stringify(key === KEY && entries.length === 1 ? entries[0] : entries));
}

/** Changes to what is stored never overlap: one would undo the other. */
let chain: Promise<unknown> = Promise.resolve();
function locked(work: () => Promise<void>): Promise<void> {
  const run = chain.then(work, work);
  chain = run.catch(() => {});
  return run;
}

const same = (a: PendingPunch, b: PendingPunch) => a.user === b.user && a.occurred_at === b.occurred_at;
const without = <T extends PendingPunch>(entries: T[], one: PendingPunch) => entries.filter((p) => !same(p, one));
const waiting = async (user: string) => (await read(KEY)).filter((p) => p.user === user);
/** The day is shown as the latest punch out left it. */
const show = async (user: string) => usePendingPunch.setState({ pending: (await waiting(user)).pop() ?? null });

/** Whether ``user`` has a Punch Out the server has not heard of yet. */
export const punchOutWaiting = async (user: string): Promise<boolean> => (await waiting(user)).length > 0;

/** Writes it to the phone, without sending it or showing it as waiting. */
async function keep(punch: PendingPunch): Promise<PendingPunch> {
  let { photo } = punch;
  // The camera leaves it in the cache, which Android empties when it likes.
  // Named for this punch, so that the next one does not write over it.
  if (photo && FileSystem.documentDirectory) {
    const copy = `${FileSystem.documentDirectory}punch-out-selfie-${Date.parse(punch.occurred_at)}.jpg`;
    // A copy that fails must not stop the punch: the camera's file is used.
    try {
      await FileSystem.copyAsync({ from: photo, to: copy });
      photo = copy;
    } catch {}
  }
  const saved = { ...punch, photo };
  await locked(async () => write(KEY, [...without(await read(KEY), saved), saved]
    .sort((a, b) => a.occurred_at.localeCompare(b.occurred_at))));
  return saved;
}

/** Keeps a punch out for a later try. */
export async function savePunchOut(punch: PendingPunch): Promise<void> {
  usePendingPunch.setState({ pending: await keep(punch) });
}

/** Takes this one punch, and no other, out of the queue. */
const unqueue = (saved: PendingPunch) => locked(async () => write(KEY, without(await read(KEY), saved)));

async function discardSelfie(saved: PendingPunch): Promise<void> {
  if (saved.photo) await FileSystem.deleteAsync(saved.photo, { idempotent: true }).catch(() => {});
}

/** The server has it, or refused it to the person's face: it may go. */
async function forget(saved: PendingPunch): Promise<void> {
  await unqueue(saved);
  await discardSelfie(saved);
}

export async function loadRefused(user: string): Promise<void> {
  useRefusedPunches.setState({ refused: (await read<RefusedPunch>(REFUSED_KEY)).filter((p) => p.user === user) });
}

/** Kept aside first, so that it is never in neither place. */
async function setAside(saved: PendingPunch, reason: string, final: boolean): Promise<void> {
  const refused: RefusedPunch = { ...saved, reason, ...(final ? { final } : {}) };
  await locked(async () => write(REFUSED_KEY, [...without(await read(REFUSED_KEY), saved), refused]));
  await unqueue(saved);
  await loadRefused(saved.user);
}

const dropRefused = (entry: PendingPunch) =>
  locked(async () => write(REFUSED_KEY, without(await read(REFUSED_KEY), entry)));

/**
 * This punch's name, the same on every try: the server does a named request once
 * and answers a repeat with what it answered the first time.
 */
export const punchRef = (punch: PendingPunch) => `punch-out-${punch.user}-${Date.parse(punch.occurred_at)}`;

/**
 * Our server saying it has this punch out: a 200 in its own envelope that names
 * the person, the attendance record, the time with its zone, and the request it
 * is answering. A Wi-Fi sign-in page, a proxy's message or the answer to some
 * other punch does not.
 */
export function confirmsPunchOut(resp: { status?: number; data?: unknown }, user: string, ref: string): boolean {
  const body = resp.data as { success?: unknown; data?: Record<string, unknown> | null } | null | undefined;
  if (resp.status !== 200 || body?.success !== true) return false;
  const done = body.data;
  return done?.message === "Checked out."
    && done.punch_ref === ref
    && done.user === user
    && Number.isInteger(done.attendance_id) && (done.attendance_id as number) > 0
    && typeof done.check_out_at === "string"
    && /T\d{2}:\d{2}.*(Z|[+-]\d{2}:\d{2})$/.test(done.check_out_at)
    && !Number.isNaN(Date.parse(done.check_out_at));
}

/**
 * One try. ``live``: the person is tapping Punch Out now, so the server stamps
 * the time itself and applies its rules for a punch made on the spot. A later
 * try says when it was tapped.
 */
async function attempt(saved: PendingPunch, live: boolean, name = punchRef(saved)): Promise<Delivery> {
  const { user, occurred_at, photo, latitude, longitude, attendance_type, remarks } = saved;
  const fields = {
    latitude, longitude, attendance_type, remarks,
    ...(photo ? { photo } : {}),
    ...(live ? {} : { occurred_at }),
  };
  const old = Date.now() - Date.parse(occurred_at) > STUCK_MS;
  for (const ref of old ? [name, `${name}-${Date.now()}`] : [name]) {
    try {
      const resp = await postPunch("check_out", fields, ref);
      if (confirmsPunchOut(resp, user, ref)) return { state: "confirmed", done: resp.data.data };
      if (!resp.headers?.["idempotent-replay"]) break;
    } catch (e) {
      const { status, code, body } = e as {
        status?: number; code?: string;
        body?: { user?: unknown; punch_ref?: unknown; place_refused?: unknown };
      };
      // Only our own server's "this punch cannot be taken", naming this person and
      // this request, ends the attempts. A 400 from anything else, no signal, a
      // busy server, a lost sign-in or a refused access are tried again.
      if (status === 400 && code === "validation_error" && body?.punch_ref === ref && body.user === user) {
        return { state: "refused", error: e as Error, final: body.place_refused === true };
      }
      // The server repeats other 4xx answers to a name it has seen, "still
      // processing" among them; it does not remember 401, 403 or a failure.
      const remembered = !!status && status >= 400 && status < 500 && status !== 401 && status !== 403;
      if (!remembered) return { state: "kept", noSignal: !status };
    }
  }
  return { state: "kept", noSignal: false };
}

let sending: Promise<boolean> | null = null;

/** One send at a time, whether it is the button's or a retry. */
function alone(work: () => Promise<boolean>): Promise<boolean> {
  const run = work().finally(() => {
    sending = null;
  });
  sending = run.catch(() => true);
  return run;
}

/** The Punch Out button: kept on the phone first, then sent. */
export async function punchOutNow(punch: PendingPunch): Promise<Delivery> {
  while (sending) await sending;
  let result: Delivery = { state: "kept", noSignal: false };
  await alone(async () => {
    const saved = await keep(punch);
    result = await attempt(saved, true);
    if (result.state === "kept") await show(saved.user);
    // Confirmed, or refused while the person is looking: nothing more is owed.
    else await forget(saved);
    return punchOutWaiting(saved.user);
  });
  return result;
}

const timeOf = (punch: PendingPunch) =>
  new Date(punch.occurred_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

/** Sends ``user``'s saved Punch Outs, oldest first. True while one is still waiting. */
export function sendPendingPunch(user: string): Promise<boolean> {
  if (sending) return sending;
  return alone(async () => {
    const queue = await waiting(user);
    // One read when nothing is waiting, which is nearly every time.
    usePendingPunch.setState({ pending: queue[queue.length - 1] ?? null });
    if (!queue.length) return false;
    for (const saved of queue) {
      const result = await attempt(saved, false);
      if (result.state === "kept") return true;
      if (result.state === "confirmed") {
        await forget(saved);
        await show(user);
        void notify("Punch Out sent", `Your punch out from ${timeOf(saved)} is now recorded.`);
      } else {
        await setAside(saved, result.error.message, result.final);
        await show(user);
        void notify("Punch Out not accepted",
          `Your punch out from ${timeOf(saved)} was refused: ${result.error.message} Contact HR.`);
      }
      await queryClient.invalidateQueries({ queryKey: ["my-attendance"] });
    }
    return punchOutWaiting(user);
  });
}

/**
 * The person asks again for one the server refused, usually after HR has put
 * something right. It stays aside until confirmed, so that it holds nothing up.
 */
export async function retryRefused(entry: RefusedPunch): Promise<Delivery> {
  // A later try counts as offline, which would get round the punch-place rule.
  if (entry.final) return { state: "refused", error: new Error(entry.reason), final: true };
  while (sending) await sending;
  let result: Delivery = { state: "kept", noSignal: false };
  await alone(async () => {
    const { reason: _reason, final: _final, ...punch } = entry;
    // A new name: under the old one the server would repeat its refusal.
    result = await attempt(punch, false, `${punchRef(punch)}-${Date.now()}`);
    if (result.state === "confirmed") {
      await dropRefused(punch);
      await discardSelfie(punch);
      await loadRefused(punch.user);
      await queryClient.invalidateQueries({ queryKey: ["my-attendance"] });
    } else if (result.state === "refused") {
      await setAside(punch, result.error.message, result.final);
    }
    return punchOutWaiting(punch.user);
  });
  return result;
}

/** The person says it is dealt with. */
export async function removeRefused(entry: RefusedPunch): Promise<void> {
  await dropRefused(entry);
  await discardSelfie(entry);
  await loadRefused(entry.user);
}

/**
 * A time of day the way the server writes the confirmed one ("08:40 PM"). The phone's own
 * locale would give "20:40" on some phones, so a waiting Punch Out would look different
 * from a confirmed one.
 */
export function clockTime(iso: string): string {
  const at = new Date(iso);
  const hour = at.getHours();
  const two = (n: number) => String(n).padStart(2, "0");
  return `${two(hour % 12 || 12)}:${two(at.getMinutes())} ${hour < 12 ? "AM" : "PM"}`;
}

/** The day as the person left it: punched out, though the server has not heard. */
export function withPendingPunch(
  data: MyAttendance | undefined, pending: PendingPunch | null, user: string,
): MyAttendance | undefined {
  if (!data || !pending || pending.user !== user || !data.can_check_out) return data;
  const { today } = data;
  const since = data.now ? Math.floor((Date.parse(pending.occurred_at) - Date.parse(data.now)) / 1000) : 0;
  return {
    ...data,
    can_check_in: false,
    can_check_out: false,
    today: {
      ...today,
      check_out: clockTime(pending.occurred_at),
      check_out_at: pending.occurred_at,
      worked_seconds: today.worked_seconds === undefined ? undefined : today.worked_seconds + Math.max(0, since),
    },
  };
}
