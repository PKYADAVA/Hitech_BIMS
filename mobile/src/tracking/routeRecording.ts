/**
 * Records the route between My Attendance check-in and check-out, for the
 * employees chosen under HR > App Tracking. The server alone decides whether
 * to record; the phone asks it, and stops as soon as it says no.
 *
 * The task is defined when this module loads, so App.tsx must import it.
 */
import AsyncStorage from "@react-native-async-storage/async-storage";
import * as Location from "expo-location";
import { Linking } from "react-native";
import { create } from "zustand";

import { http } from "@/api/client";
import { tokenStore } from "@/api/tokenStore";
import { sendPendingPunch } from "@/attendance/pendingPunch";
import { Envelope } from "@/api/types";
import { withPrivilegedUI } from "@/lockSuppress";
import { confirm, notify, proceed } from "@/ui/confirm";

import {
  batteryPercent, batteryRestricted, openBatterySettings, ROUTE_TASK, taskManager, TRACKING_SUPPORTED,
} from "./native";
import { drainEvents } from "./events";
import { askForMotion } from "./motion";
import { reportPhone } from "./phoneStatus";
import { SHIFT_COMPLETED, SHIFT_TITLE, shiftActiveBody } from "./shiftNotice";
import { addToQueue, isEvent, Queued, removeFromQueue, RoutePoint, waitingFor } from "./queue";

const SESSION_KEY = "bims.route.session";
export const MAX_SHIFT_MS = 16 * 60 * 60 * 1000;
/** A phone that has not moved this far is not sent a new point. */
const MIN_MOVE_M = 30;
const BATCH = 200;
/** A background run sends this much and leaves the rest for the next point. */
const BATCHES_PER_WAKE = 2;
/**
 * A nudge with no new position may empty a whole queue: queue.ts keeps up to
 * 5000, BATCH of them at a time, so this is enough batches for all of it.
 */
const BATCHES_PER_FLUSH = 26;

/**
 * off: nothing to do. needs_permission: chosen and checked in, but location is
 * not allowed it. failed: it should be recording and Android would not start it.
 */
export type RouteState = "off" | "on" | "needs_permission" | "update_app" | "failed";

export const useRouteStore = create<{
  state: RouteState; batteryRestricted: boolean; problem: string;
  /** A tracked person who has not chosen "Allow all the time". */
  whileUsingOnly: boolean;
  /** For such a person: whether location is allowed while using the app. */
  locationAllowed: boolean;
}>(() => ({
  state: "off", batteryRestricted: false, problem: "", whileUsingOnly: false, locationAllowed: false,
}));
const setState = (state: RouteState) => useRouteStore.setState({ state });

/**
 * Answers can arrive out of order: a status asked before check-out must not
 * restart recording after it. Every refresh and stop takes the next number,
 * and only the latest one is acted on.
 */
let latest = 0;
/** Starting and stopping the native service never overlap. */
let native: Promise<unknown> = Promise.resolve();
function serially(work: () => Promise<void>): Promise<void> {
  const run = native.then(work, work);
  native = run.catch(() => {});
  return run;
}

interface Session {
  user: string;
  since: number;
  /** The server's pilot switch for this person (see autoSync.ts). */
  autoSync?: boolean;
}

interface Status {
  track: boolean;
  selected: boolean;
  since: string | null;
  interval_seconds: number;
  /** Missing from a server without the pilot switch: off. */
  auto_sync?: boolean;
}

export async function readSession(): Promise<Session | null> {
  try {
    return JSON.parse((await AsyncStorage.getItem(SESSION_KEY)) ?? "null");
  } catch {
    return null;
  }
}

async function stopUpdates(): Promise<void> {
  if (TRACKING_SUPPORTED && (await Location.hasStartedLocationUpdatesAsync(ROUTE_TASK))) {
    await Location.stopLocationUpdatesAsync(ROUTE_TASK);
  }
}

/**
 * "SHIFT COMPLETED – Thank you." once, when a shift that was running ends at a
 * Punch Out. An ordinary notification with a fixed id, so a repeat replaces it.
 * Sign-out and errors do not say it: the shift did not complete there.
 */
async function announceShiftCompleted(): Promise<void> {
  if (!TRACKING_SUPPORTED) return;
  try {
    const Notifications = await import("expo-notifications");
    await Notifications.scheduleNotificationAsync({
      identifier: "shift-completed",
      content: { title: SHIFT_COMPLETED.title, body: SHIFT_COMPLETED.body },
      trigger: null,
    });
  } catch {
    // Notifications off, or not available: the notice is a courtesy, never a reason to fail.
  }
}

async function halt(): Promise<void> {
  // What the service noted belongs to the shift that is ending.
  const session = await readSession();
  if (session) await drainEvents(session.user);
  await AsyncStorage.removeItem(SESSION_KEY);
  await stopUpdates();
  setState("off");
  useRouteStore.setState({ whileUsingOnly: false });
}

/**
 * The server has switched automatic sync off for this person. In line with
 * apply and halt, so that it never brings back a shift that has just ended.
 */
export function turnAutoSyncOff(user: string): Promise<void> {
  return serially(async () => {
    const session = await readSession();
    if (session?.user === user && session.autoSync) {
      await AsyncStorage.setItem(SESSION_KEY, JSON.stringify({ ...session, autoSync: false }));
    }
  });
}

/** Stops recording now. Called on check-out, sign-out and whenever the server says so. */
export function stopRouteRecording(): Promise<void> {
  latest += 1;
  return serially(halt);
}

/**
 * Uploads take turns in one line: two are never out at once, and each batch is
 * read from the queue only when its turn has come.
 */
let lane: Promise<void> | null = null; // null: nothing is under way
function inTurn(work: () => Promise<void>): Promise<void> {
  // An idle line starts at once, not a tick later.
  const run = lane ? lane.then(work) : work();
  const tail: Promise<void> = run.catch(() => {}).then(() => {
    if (lane === tail) lane = null;
  });
  lane = tail;
  return run;
}

/**
 * The app's own sends, under way or waiting their turn. Automatic sync's are
 * not listed, so that nobody joins one and stops where it stops.
 */
const sends = new Set<{ user: string; limit: number; done: Promise<void> }>();
/** Automatic sync's uploads, under way or waiting their turn. */
let automatic = 0;

/**
 * Sends this user's waiting points, oldest first. A call shares a run that will
 * send at least as much as it asked for; otherwise it takes its own turn.
 */
export function sendRoute(user: string, maxBatches = Infinity): Promise<void> {
  for (const other of sends) {
    if (other.user === user && other.limit >= maxBatches) return other.done;
  }
  const send = { user, limit: maxBatches, done: Promise.resolve() };
  sends.add(send);
  send.done = inTurn(async () => {
    if ((await readSession())?.user === user) await drainEvents(user);
    for (let sent = 0; sent < maxBatches; sent += 1) {
      const batch = (await waitingFor(user)).slice(0, BATCH);
      if (!batch.length || !(await sendBatch(user, batch))) return;
    }
  }).finally(() => {
    sends.delete(send);
  });
  return send.done;
}

const isCount = (value: unknown): value is number => Number.isInteger(value) && (value as number) >= 0;
const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const allCounts = (value: unknown): value is Record<string, number> =>
  isRecord(value) && Object.values(value).every(isCount);

/**
 * Our server saying it has dealt with these very points: a 200 in its own
 * envelope, with counts that add up to what was sent. A Wi-Fi sign-in page, a
 * proxy's message or any other answer with a success status does not.
 */
function acknowledges(
  resp: { status?: number; data?: unknown }, points: { recorded_at: string }[], events: number,
): boolean {
  const body = resp.data;
  if (resp.status !== 200 || !isRecord(body) || body.success !== true) return false;
  const data = body.data;
  if (!isRecord(data) || typeof data.track !== "boolean") return false;
  const { accepted, duplicates, rejected } = data;
  if (!isCount(accepted) || !isCount(duplicates) || !allCounts(rejected)) return false;
  // The server keeps one point per time, so a time sent twice may count once.
  const answered = Object.values(rejected).reduce((total, n) => total + n, accepted + duplicates);
  if (answered > points.length || answered < new Set(points.map((p) => p.recorded_at)).size) return false;
  return !events || (isRecord(data.events) && isCount(data.events.accepted) && allCounts(data.events.rejected));
}

/**
 * Sends one batch. False when the run must end because the batch is kept for
 * later. A success answer removes it from the queue only if it acknowledges it,
 * whichever send this is.
 */
async function sendBatch(user: string, batch: Queued[]): Promise<boolean> {
  const asked = latest;
  const points = batch.filter((item) => !isEvent(item)).map(({ user: _owner, ...point }) => point);
  const events = batch.filter(isEvent).map(({ user: _owner, ...event }) => event);
  try {
    const resp = await http.post<Envelope<{ track: boolean }>>("/tracking/app-points", {
      user, // the server refuses these under anyone else's login
      points,
      events,
    });
    if (!acknowledges(resp, points, events.length)) return false;
    await removeFromQueue(batch);
    if (!resp.data.data.track && asked === latest) await stopRouteRecording();
  } catch (e) {
    const { status, code } = e as { status?: number; code?: string };
    // The session is over (expired or signed out): stop, keep the points for next sign-in.
    if (status === 401) {
      await stopRouteRecording();
      return false;
    }
    // Only our own server's refusal is final. No signal, a busy server or a
    // proxy's error page must not throw points away.
    if ((status !== 400 && status !== 403) || code === "network_error") return false;
    await removeFromQueue(batch);
    if (status === 403 && asked === latest) await stopRouteRecording();
  }
  return true;
}

/**
 * The recording service's nudge, with no new position: the network came back,
 * or about five minutes passed. A phone that stays put is sent almost no
 * positions, so without this a queue built up without signal would wait for
 * the next one. Sends what is waiting, oldest first, and does nothing, not even
 * a request, when nothing is. It takes its turn with any other send (see
 * sendRoute). Nothing is dropped here: a failure leaves the queue as it was for
 * the next nudge.
 *
 * With ``limit`` (automatic sync, see autoSync.ts) it is one turn of at most
 * that many batches, and asks ``stillAllowed`` before each of them.
 */
export async function flushWaiting(
  user: string, limit?: number, stillAllowed?: () => Promise<boolean>,
): Promise<void> {
  // What the service noted joins the queue; this makes no request.
  await drainEvents(user);
  if (limit !== undefined) {
    automatic += 1;
    try {
      await inTurn(async () => {
        for (let sent = 0; sent < limit; sent += 1) {
          const batch = (await waitingFor(user)).slice(0, BATCH);
          if (!batch.length || (stillAllowed && !(await stillAllowed()))) return;
          if (!(await sendBatch(user, batch))) return;
        }
      });
    } finally {
      automatic -= 1;
    }
    return;
  }
  for (let round = 0; round < BATCHES_PER_FLUSH; round += 1) {
    const before = (await waitingFor(user)).length;
    if (!before) return;
    // Android may have started the app just for this, with nothing loaded yet.
    if (!tokenStore.getAccess()) await tokenStore.hydrate();
    await sendRoute(user, BATCHES_PER_FLUSH);
    // No headway (no signal, a busy server, a refused session): the next nudge tries again.
    if ((await waitingFor(user)).length >= before) return;
  }
}

if (TRACKING_SUPPORTED) {
  taskManager().defineTask(ROUTE_TASK, async ({ data, error }) => {
    const locations = (data as { locations?: Location.LocationObject[] } | undefined)?.locations;
    if (error || !locations) return;
    const session = await readSession();
    if (!session) {
      // A nudge that lands after check-out has nothing to do. Only real positions
      // arriving with no shift behind them mean recording should be stopped.
      if (locations.length) await stopRouteRecording();
      return;
    }
    // The service's nudge: no positions, so no point is added and the phone's
    // state is not reported; only what is waiting is sent.
    if (!locations.length) {
      await flushWaiting(session.user);
      return;
    }
    const cutoff = session.since + MAX_SHIFT_MS;
    const battery = await batteryPercent();
    await addToQueue(locations.filter((l) => l.timestamp <= cutoff).map((l): RoutePoint => ({
      user: session.user,
      recorded_at: new Date(l.timestamp).toISOString(),
      latitude: l.coords.latitude,
      longitude: l.coords.longitude,
      accuracy_m: l.coords.accuracy,
      speed_kmh: l.coords.speed === null || l.coords.speed < 0 ? null : Math.round(l.coords.speed * 36) / 10,
      battery_pct: battery,
      is_mock: l.mocked === true,
    })));
    // Checked here, not by a timer: this runs with the app closed too.
    const over = Date.now() > cutoff;
    if (over) await stopRouteRecording(); // a forgotten check-out never records into the night
    // Android may have started the app just for this, with nothing loaded yet.
    if (!tokenStore.getAccess()) await tokenStore.hydrate();
    // A send already under way or waiting is left to it, and these points to it
    // or the next one. Waiting here would make Android pile up the new ones
    // behind this job, and adding to automatic sync would exceed its limit.
    if (!sends.size && !automatic) await sendRoute(session.user, BATCHES_PER_WAKE);
    await reportPhone().catch(() => {});
  });
}

/**
 * Called even when the task is already registered: after a reboot, or once
 * Android has killed the app, it stays registered but its foreground service
 * and notification are gone. Registering again brings them back.
 */
async function startUpdates(intervalSeconds: number, cutoff: number, since: number): Promise<void> {
  await Location.startLocationUpdatesAsync(ROUTE_TASK, {
    // High: the GPS chip itself. Balanced left it off, and positions from masts
    // alone were about 100 m out and jumped, which added distance never
    // travelled. In the built app the service drops to Balanced while the phone
    // is still, to spare the battery.
    accuracy: Location.Accuracy.High,
    timeInterval: intervalSeconds * 1000,
    distanceInterval: MIN_MOVE_M,
    // Android has no use for this option (it is iOS's). Our patch of expo-location
    // reads it as the second the shift's 16 hours end, and there also sets the
    // 20 s shortest interval and 90 s batching that Expo does not offer.
    deferredUpdatesTimeout: Math.floor(cutoff / 1000),
    foregroundService: {
      // One notification, the same one every time this is registered again, so
      // it is replaced and never doubled. Wording lives in shiftNotice.ts.
      notificationTitle: SHIFT_TITLE,
      notificationBody: shiftActiveBody(since),
      notificationColor: "#15803d",
      killServiceOnDestroy: false,
    },
  });
}

async function apply(user: string, status: Status): Promise<void> {
  if (!status.track) {
    const hadShift = !!(await readSession());
    await halt();
    if (hadShift) void announceShiftCompleted();
    return;
  }
  if (!TRACKING_SUPPORTED) {
    setState("update_app");
    return;
  }
  useRouteStore.setState({ batteryRestricted: await batteryRestricted() });
  // "While using the app" is enough: the recording service is started with the
  // app in front, and keeps location while its notification is up.
  if (!(await Location.getForegroundPermissionsAsync()).granted) {
    await stopUpdates();
    setState("needs_permission");
    return;
  }
  const since = status.since ? Date.parse(status.since) : Date.now();
  // A new punch in starts clean: whatever was left running is removed first.
  // For the same one, registering again replaces the request without dropping
  // the points Android is still holding.
  const running = await readSession();
  if (running?.user !== user || running.since !== since) await stopUpdates();
  // Before the service starts, so that it can tell still from moving at once.
  await askForMotion();
  await AsyncStorage.setItem(SESSION_KEY, JSON.stringify({ user, since, autoSync: status.auto_sync === true }));
  await startUpdates(status.interval_seconds, since + MAX_SHIFT_MS, since);
  setState("on");
  // Not waited for, and a failure is left to the next time.
  void reportPhone(true).catch(() => {});
}

/** Brings the phone into line with the server. Safe to call at any time. */
export async function refreshRouteRecording(user: string): Promise<void> {
  // Taken first: a check-out while anything below waits must win.
  const mine = (latest += 1);
  // Punched out without signal: the server still thinks the shift is open, and
  // must not set the recording going again.
  if (await sendPendingPunch(user)) {
    const hadShift = !!(await readSession());
    await stopRouteRecording();
    if (hadShift) void announceShiftCompleted();
    if (TRACKING_SUPPORTED) void sendRoute(user).catch(() => {});
    return;
  }
  let status: Status | null = null;
  try {
    status = (await http.get<Envelope<Status>>("/tracking/app-status")).data.data;
  } catch {
    // Offline, or a server without this feature: leave whatever is running alone,
    // and say so if this person's recording is running.
    if (TRACKING_SUPPORTED && (await readSession())?.user === user
        && (await Location.hasStartedLocationUpdatesAsync(ROUTE_TASK).catch(() => false))) {
      setState("on");
    }
  }
  if (status) {
    const wanted = status;
    try {
      await serially(async () => {
        if (mine === latest) await apply(user, wanted);
      });
    } catch (e) {
      // Never silent: the person believes their route is being recorded.
      const problem = e instanceof Error ? e.message : String(e);
      console.warn("Route recording could not start:", problem);
      useRouteStore.setState({ state: "failed", problem });
    }
    // Shown whether or not they are punched in, until it is set.
    const whileUsingOnly = wanted.selected && TRACKING_SUPPORTED
      && !(await Location.getBackgroundPermissionsAsync()).granted;
    const locationAllowed = whileUsingOnly
      && (await Location.getForegroundPermissionsAsync()).granted;
    if (mine === latest) useRouteStore.setState({ whileUsingOnly, locationAllowed });
  }
  // Not awaited: a long backlog must not hold up check-in or check-out.
  if (TRACKING_SUPPORTED) void sendRoute(user).catch(() => {});
}

/** The prompt, the permissions, then recording. Only ever from a button or a check-in. */
export async function allowRouteRecording(user: string): Promise<void> {
  if (!TRACKING_SUPPORTED) return;
  // Google Play asks for this to be said before the background permission prompt.
  const agreed = await confirm({
    title: "Allow location?",
    message: "Location is used until you punch out, even when the app is closed. "
      + 'Choose "Allow all the time" next.',
    cancelLabel: "Not now",
    confirmLabel: "Turn on",
  });
  if (!agreed) return;
  const granted = await withPrivilegedUI(async () => {
    const foreground = await Location.requestForegroundPermissionsAsync();
    if (!foreground.granted) return false;
    await Location.requestBackgroundPermissionsAsync();
    return true;
  });
  if (!granted) {
    await notify("Not allowed yet", "Open the app's settings and allow Location.");
  }
  await refreshRouteRecording(user);
}

// A new name, so that a phone shown the older, longer box is asked this once too.
const ASKED_ALWAYS_KEY = "bims.route.offeredAlways";

/**
 * Asked once, after Punch In. "Turn on" goes where the My Attendance button goes.
 * Recording works without "Allow all the time", but with it has a better chance
 * of carrying on if Android closes the app.
 */
export async function offerAlwaysAllow(): Promise<void> {
  if (!TRACKING_SUPPORTED || useRouteStore.getState().state !== "on") return;
  if ((await Location.getBackgroundPermissionsAsync()).granted
    || (await AsyncStorage.getItem(ASKED_ALWAYS_KEY))) return;
  await AsyncStorage.setItem(ASKED_ALWAYS_KEY, "1");
  if (await confirm({
    title: "Allow location all the time?",
    message: "Tap Turn on, then Permissions, Location, Allow all the time.",
    cancelLabel: "Not now",
    confirmLabel: "Turn on",
  })) await allowAlways();
}

/**
 * The "Allow all the time" button on My Attendance: opens the app's page in
 * Android's settings, and the card says what to tap there. Android stops showing
 * its own prompt after a refusal, so the button goes one way for everyone. Coming
 * back to the app refreshes the card (RouteRecorder). A copy listed on Google
 * Play would need its location disclosure here again.
 */
export async function allowAlways(): Promise<void> {
  await withPrivilegedUI(() => Linking.openSettings());
}

const ASKED_BATTERY_KEY = "bims.route.offeredBattery";

/**
 * Asked once, after any Punch In, when Android may still stop this app to save
 * battery. It is asked of everyone and says nothing about why, so it tells no
 * one whether they are recorded. Keep the wording that way.
 */
export async function offerBatteryUnrestricted(): Promise<void> {
  if (!(await batteryRestricted()) || (await AsyncStorage.getItem(ASKED_BATTERY_KEY))) return;
  await AsyncStorage.setItem(ASKED_BATTERY_KEY, "1");
  await proceed({
    title: "Allow unrestricted battery use?",
    message: "Tap Turn on, then find this app and turn battery optimisation off.",
    label: "Turn on",
  });
  await allowBattery();
}

/** Opens the phone's battery list for this app. */
export async function allowBattery(): Promise<void> {
  await withPrivilegedUI(() => openBatterySettings());
}
