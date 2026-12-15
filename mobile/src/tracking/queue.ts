/**
 * Points, and Location/internet changes, waiting for the server. Kept on disk so
 * a dead signal loses nothing, and sent oldest first, the two together.
 */
import AsyncStorage from "@react-native-async-storage/async-storage";

const KEY = "bims.route.queue";
/** Several days of shifts; the oldest go first if a phone never gets signal. */
const LIMIT = 5000;

export interface RoutePoint {
  /** Who recorded it: a shared phone must never send one person's route as another's. */
  user: string;
  recorded_at: string;
  latitude: number;
  longitude: number;
  accuracy_m: number | null;
  speed_kmh: number | null;
  battery_pct: number | null;
  is_mock: boolean;
}

export type ShiftEventKind = "gps_off" | "gps_on" | "net_off" | "net_on";

/** Location or the internet going off or on, at the time it happened. */
export interface ShiftEvent {
  user: string;
  recorded_at: string;
  event: ShiftEventKind;
  airplane: boolean;
}

export type Queued = RoutePoint | ShiftEvent;

export const isEvent = (item: Queued): item is ShiftEvent => "event" in item;

let chain: Promise<unknown> = Promise.resolve();
function locked<T>(work: () => Promise<T>): Promise<T> {
  const run = chain.then(work, work);
  chain = run.catch(() => {});
  return run;
}

async function read(): Promise<Queued[]> {
  try {
    return JSON.parse((await AsyncStorage.getItem(KEY)) ?? "[]");
  } catch {
    return [];
  }
}

const keyOf = (p: Queued) => `${p.user}|${p.recorded_at}|${isEvent(p) ? p.event : ""}`;

export const addToQueue = (items: Queued[]) => locked(async () => {
  if (!items.length) return;
  const queue = await read();
  const known = new Set(queue.map(keyOf));
  const merged = queue.concat(items.filter((p) => !known.has(keyOf(p))));
  merged.sort((a, b) => a.recorded_at.localeCompare(b.recorded_at));
  await AsyncStorage.setItem(KEY, JSON.stringify(merged.slice(-LIMIT)));
});

export const removeFromQueue = (sent: Queued[]) => locked(async () => {
  const done = new Set(sent.map(keyOf));
  await AsyncStorage.setItem(KEY, JSON.stringify((await read()).filter((p) => !done.has(keyOf(p)))));
});

export async function waitingFor(user: string): Promise<Queued[]> {
  return (await read()).filter((p) => p.user === user);
}
