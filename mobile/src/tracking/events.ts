/**
 * Location and internet going off and on during a shift.
 *
 * In the built app the recording service watches for them (it must: with
 * Location off the app is never woken) and writes them to a file, read here
 * into the upload queue. Expo Go has no such service, so there the app watches
 * for itself, which works only while it is running.
 */
import NetInfo from "@react-native-community/netinfo";
import { isRunningInExpoGo } from "expo";
import * as FileSystem from "expo-file-system/legacy";
import * as Location from "expo-location";

import { addToQueue, ShiftEvent, ShiftEventKind } from "./queue";

const FILE = "bims-shift-events.jsonl";
const KINDS: ShiftEventKind[] = ["gps_off", "gps_on", "net_off", "net_on"];

/** The lines the service wrote; anything half written or unknown is left out. */
export function parseEvents(text: string, user: string): ShiftEvent[] {
  return text.split("\n").flatMap((line) => {
    try {
      const { event, at, airplane } = JSON.parse(line);
      if (!KINDS.includes(event) || typeof at !== "number") return [];
      return [{ user, event, recorded_at: new Date(at).toISOString(), airplane: airplane === true }];
    } catch {
      return [];
    }
  });
}

let reading: Promise<unknown> = Promise.resolve();

/** Moves what the service noted into the queue, as ``user``'s. */
export function drainEvents(user: string): Promise<void> {
  const run = reading.then(async () => {
    const directory = FileSystem.documentDirectory;
    if (!directory) return;
    const taken = `${directory}${FILE}.reading`;
    // One left behind by a run that was cut off comes first; else take the
    // file, so that the service starts a new one while this is read.
    if (!(await FileSystem.getInfoAsync(taken)).exists) {
      const source = `${directory}${FILE}`;
      if (!(await FileSystem.getInfoAsync(source)).exists) return;
      await FileSystem.moveAsync({ from: source, to: taken });
    }
    await addToQueue(parseEvents(await FileSystem.readAsStringAsync(taken), user));
    await FileSystem.deleteAsync(taken, { idempotent: true });
  });
  reading = run.catch(() => {});
  return run.catch(() => {});
}

const note = (user: string, event: ShiftEventKind) =>
  addToQueue([{ user, event, recorded_at: new Date().toISOString(), airplane: false }]);

/** Expo Go's stand-in for the service's watcher. Returns how to stop it. */
export function watchInExpoGo(user: string): () => void {
  if (!isRunningInExpoGo()) return () => {};
  let gpsOff = false;
  let netOff = false;
  const timer = setInterval(async () => {
    const off = !(await Location.hasServicesEnabledAsync().catch(() => true));
    if (off === gpsOff) return;
    gpsOff = off;
    await note(user, off ? "gps_off" : "gps_on");
  }, 5000);
  const unsubscribe = NetInfo.addEventListener((state) => {
    const off = state.isConnected === false;
    if (off === netOff) return;
    netOff = off;
    void note(user, off ? "net_off" : "net_on");
  });
  return () => {
    clearInterval(timer);
    unsubscribe();
  };
}
