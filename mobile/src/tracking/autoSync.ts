/**
 * Automatic sync: when the network comes back during a shift, sends what is
 * waiting, without waiting for the next position or for the app to be opened.
 *
 * It is registered for the whole app, not by a screen, so it keeps listening
 * after the screens are gone, for as long as Android keeps the app running. It
 * cannot wake an app that Android has closed, and it never asks for a position.
 *
 * Only for people switched on by the server (pilot). Every run is checked with
 * the server first, sends at most three batches through flushWaiting, and there
 * is at most one run in five minutes.
 */
import NetInfo, { NetInfoState } from "@react-native-community/netinfo";
import AsyncStorage from "@react-native-async-storage/async-storage";

import { http } from "@/api/client";
import { tokenStore } from "@/api/tokenStore";
import { Envelope } from "@/api/types";
import { punchOutWaiting } from "@/attendance/pendingPunch";

import { drainEvents } from "./events";
import { TRACKING_SUPPORTED } from "./native";
import { waitingFor } from "./queue";
import { flushWaiting, MAX_SHIFT_MS, readSession, turnAutoSyncOff } from "./routeRecording";

/** When the last run began; on disk, so that a restart does not forget it. */
const LAST_RUN_KEY = "bims.route.autoSyncAt";
const MIN_GAP_MS = 5 * 60 * 1000;
const BATCHES = 3;

interface Status {
  track: boolean;
  since: string | null;
  auto_sync?: boolean;
  /** Whose answer this is. */
  user?: string;
}

let unsubscribe: (() => void) | null = null;
/** As last heard; null until the first answer. */
let online: boolean | null = null;
let running: Promise<void> | null = null;

/** Connected but not yet checked counts as not heard from, not as back. */
function reachable(state: NetInfoState): boolean | null {
  if (state.isConnected === false || state.isInternetReachable === false) return false;
  return state.isConnected === true ? true : null;
}

function onNetwork(state: NetInfoState): void {
  const now = reachable(state);
  if (now === null) return;
  const back = online === false && now;
  online = now;
  if (back) void runAutoSync().catch(() => {});
}

export function stopAutoSync(): void {
  unsubscribe?.();
  unsubscribe = null;
  online = null;
}

/** Listens for the network. Calling it again changes nothing. */
export function startAutoSync(): () => void {
  if (TRACKING_SUPPORTED && !unsubscribe) unsubscribe = NetInfo.addEventListener(onNetwork);
  return stopAutoSync;
}

async function run(): Promise<void> {
  // No shift on this phone (punched out, or signed out), switched off, or too old.
  const session = await readSession();
  if (!session?.autoSync || Date.now() - session.since >= MAX_SHIFT_MS) return;
  const { user, since } = session;

  // Nothing waiting: no request at all, and the five minutes are not used up.
  await drainEvents(user);
  if (!(await waitingFor(user)).length) return;
  if (await punchOutWaiting(user)) return;

  const elapsed = Date.now() - (Number(await AsyncStorage.getItem(LAST_RUN_KEY)) || 0);
  if (elapsed >= 0 && elapsed < MIN_GAP_MS) return;
  await AsyncStorage.setItem(LAST_RUN_KEY, String(Date.now()));

  // Android may have started the app without anything loaded yet.
  if (!tokenStore.getAccess()) await tokenStore.hydrate();
  if (!tokenStore.getAccess()) return;

  // The server's word, now: it may have been punched out on the website, closed
  // by HR, or switched off. No answer means no sync; the points stay.
  let status: Status;
  try {
    status = (await http.get<Envelope<Status>>("/tracking/app-status")).data.data;
  } catch {
    return;
  }
  if (status.user !== user) return;
  if (!status.auto_sync) {
    await turnAutoSyncOff(user);
    return;
  }
  if (!status.track || !status.since || Date.parse(status.since) !== since) return;

  // Asked again before each batch: a punch out may arrive while one is out.
  await flushWaiting(user, BATCHES, async () => {
    const now = await readSession();
    return now?.user === user && now.since === since && now.autoSync === true
      && Date.now() - since < MAX_SHIFT_MS && !(await punchOutWaiting(user));
  });
}

/** One run at a time: a trigger that arrives during one shares it. */
export function runAutoSync(): Promise<void> {
  running ??= run().finally(() => {
    running = null;
  });
  return running;
}
