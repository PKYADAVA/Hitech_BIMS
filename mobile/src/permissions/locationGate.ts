/**
 * What stands between a signed-in user and the app when location is required.
 * Pure, so the rule can be tested without a device.
 */

export interface LocationPermission {
  granted: boolean;
  /** "undetermined" until the OS has been asked once. */
  status: string;
  /** False once the OS will no longer show its dialog (refused twice / "never ask again"). */
  canAskAgain: boolean;
  /** Android 12+: "fine" for Precise, "coarse" when only Approximate was allowed. */
  android?: { accuracy?: string };
}

/**
 *   ok        — allowed and switched on: nothing in the way.
 *   ask       — not decided, or refused but the OS will still ask: show its dialog.
 *   settings  — refused for good: only this app's settings can allow it.
 *   precise   — allowed, but only Approximate: an entry would carry a position
 *               kilometres out, so Precise has to be chosen.
 *   services  — allowed, but the phone's location switch is off.
 */
export type LocationNeed = "ok" | "ask" | "settings" | "precise" | "services";

export function locationNeed(perm: LocationPermission, servicesEnabled: boolean): LocationNeed {
  if (!perm.granted) {
    return perm.status === "undetermined" || perm.canAskAgain ? "ask" : "settings";
  }
  if (perm.android?.accuracy === "coarse") return "precise";
  return servicesEnabled ? "ok" : "services";
}

/** Location switched off in the middle of a shift. */
export const SHIFT_LOCATION_COPY = {
  title: "Enable Location",
  body: "You are punched in. Turn Location back on so your route is recorded.",
  button: "Enable Location",
};

/** The words for each way of being blocked. */
export const LOCATION_COPY: Record<Exclude<LocationNeed, "ok">, { body: string; button: string }> = {
  ask: {
    body: "Hitech BIMS needs your location to record where each entry is made. Please allow it to continue.",
    button: "Allow location",
  },
  settings: {
    body: "Location is blocked for Hitech BIMS. Open the app's settings, allow Location, then come back.",
    button: "Open app settings",
  },
  precise: {
    body: "Hitech BIMS needs your precise location, and only approximate location is allowed. Choose Precise to continue.",
    button: "Allow precise location",
  },
  services: {
    body: "Your phone's location (GPS) is switched off. Turn it on to keep using Hitech BIMS.",
    button: "Turn on location",
  },
};
