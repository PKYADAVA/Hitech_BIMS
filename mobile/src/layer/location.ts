import * as Location from "expo-location";

import { withPrivilegedUI } from "@/lockSuppress";

import { EntryPoint, soon } from "./place";

/** A phone with no satellite view can take a very long time; give up rather than keep spinning. */
const WAIT_MS = 20_000;

/**
 * Where the phone is now, or null: permission refused, location switched off, or no fix.
 * Never throws - a position is a bonus on an entry, not a condition of saving it.
 */
export async function captureEntryPoint(): Promise<EntryPoint | null> {
  try {
    return await withPrivilegedUI(async () => {
      const perm = await Location.requestForegroundPermissionsAsync();
      if (!perm.granted) return null;
      const pos = await soon(Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.Balanced }), WAIT_MS);
      if (!pos) return null;
      return {
        latitude: pos.coords.latitude,
        longitude: pos.coords.longitude,
        accuracy: pos.coords.accuracy ?? null,
        at: new Date(pos.timestamp || Date.now()).toISOString(),
      };
    });
  } catch {
    return null;
  }
}
