/**
 * What this phone tells the server about itself while its route is recorded, so HR can see why
 * a route is missing or a battery is draining. Only what Android already answers without asking.
 */
import NetInfo from "@react-native-community/netinfo";
import * as Location from "expo-location";

import { http } from "@/api/client";

import { motionAllowed } from "./motion";
import { batteryPercent, batteryRestricted } from "./native";

/** How often a background run reports; opening the app reports at once. */
const EVERY_MS = 5 * 60 * 1000;
let last = 0;

async function attempt<T>(read: () => Promise<T>): Promise<T | null> {
  try {
    return await read();
  } catch {
    return null;
  }
}

async function network(): Promise<string | null> {
  const state = await NetInfo.fetch();
  if (state.type === "wifi") return "wifi";
  if (state.type === "cellular") return state.details?.cellularGeneration ?? "mobile";
  return state.type === "none" || state.type === "unknown" ? null : "other";
}

export async function reportPhone(now = false): Promise<void> {
  if (!now && Date.now() - last < EVERY_MS) return;
  last = Date.now();
  const [battery, net, locationOn, always, motion, restricted, version] = await Promise.all([
    attempt(batteryPercent),
    attempt(network),
    attempt(() => Location.hasServicesEnabledAsync()),
    attempt(async () => (await Location.getBackgroundPermissionsAsync()).granted),
    attempt(motionAllowed),
    attempt(batteryRestricted),
    attempt(async () => (require("expo-application") as typeof import("expo-application")).nativeApplicationVersion),
  ]);
  await http.post("/tracking/app-status", {
    phone: {
      battery_pct: battery, network: net, location_on: locationOn, location_always: always,
      motion_allowed: motion, battery_restricted: restricted, app_version: version,
    },
  });
}
