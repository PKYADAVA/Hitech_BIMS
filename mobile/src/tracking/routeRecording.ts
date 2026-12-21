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
import { confirm, notify } from "@/ui/confirm";

import { batteryPercent, batteryRestricted, ROUTE_TASK, taskManager, TRACKING_SUPPORTED } from "./native";
import { drainEvents } from "./events";
import { askForMotion } from "./motion";
import { reportPhone } from "./phoneStatus";
import { SHIFT_COMPLETED, SHIFT_TITLE, shiftActiveBody } from "./shiftNotice";
import { addToQueue, isEvent, removeFromQueue, RoutePoint, waitingFor } from "./queue";

const SESSION_KEY = "bims.route.session";
const MAX_SHIFT_MS = 16 * 60 * 60 * 1000;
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
}

interface Status {
  track: boolean;
  selected: boolean;
  since: string | null;
  interval_seconds: number;
}

async function readSession(): Promise<Session | null> {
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

/** Stops recording now. Called on check-out, sign-out and whenever the server says so. */
export function stopRouteRecording(): Promise<void> {
  latest += 1;
  return serially(halt);
}

let sending: Promise<void> | null = null;

/** Sends this user's waiting points, oldest first. Overlapping calls share one run. */
export function sendRoute(user: string, maxBatches = Infinity): Promise<void> {
  if (sending) return sending;
  sending = (async () => {
    if ((await readSession())?.user === user) await drainEvents(user);
    for (let sent = 0; sent < maxBatches; sent += 1) {
      const batch = (await waitingFor(user)).slice(0, BATCH);
      if (!batch.length) return;
      const asked = latest;
      try {
        const resp = await http.post<Envelope<{ track: boolean }>>("/tracking/app-points", {
          user, // the server refuses these under anyone else's login
          points: batch.filter((item) => !isEvent(item)).map(({ user: _owner, ...point }) => point),
          events: batch.filter(isEvent).map(({ user: _owner, ...event }) => event),
        });
        await removeFromQueue(batch);
        if (!resp.data.data.track && asked === latest) await stopRouteRecording();
      } catch (e) {
        const { status, code } = e as { status?: number; code?: string };
        // The session is over (expired or signed out): stop, keep the points for next sign-in.
        if (status === 401) {
          await stopRouteRecording();
          return;
        }
        // Only our own server's refusal is final. No signal, a busy server or a
        // proxy's error page must not throw points away.
        if ((status !== 400 && status !== 403) || code === "network_error") return;
        await removeFromQueue(batch);
        if (status === 403 && asked === latest) await stopRouteRecording();
      }
    }
  })().finally(() => {
    sending = null;
  });
  return sending;
}

/**
 * The recording service's nudge, with no new position: the network came back,
 * or about five minutes passed. A phone that stays put is sent almost no
 * positions, so without this a queue built up without signal would wait for
 * the next one. Sends what is waiting, oldest first, and does nothing, not even
 * a request, when nothing is. A run already under way is joined, never doubled
 * (sendRoute shares one). Nothing is dropped here: a failure leaves the queue
 * as it was for the next nudge.
 */
export async function flushWaiting(user: string): Promise<void> {
  // What the service noted joins the queue; this makes no request.
  await drainEvents(user);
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
    // A run already under way takes these points too. Waiting on it here would
    // make Android pile up the new ones behind this job.
    if (!sending) await sendRoute(session.user, BATCHES_PER_WAKE);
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
  await AsyncStorage.setItem(SESSION_KEY, JSON.stringify({ user, since }));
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
