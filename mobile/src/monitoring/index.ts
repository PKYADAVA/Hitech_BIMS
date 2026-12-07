/**
 * The app's one error reporter, and the few helpers the rest of the app calls.
 *
 * Every function here is safe to call from anywhere and never throws; see
 * monitor.ts for why. The network, storage and device APIs are reached lazily,
 * so importing this costs nothing at start-up and a test that imports a screen
 * does not drag the native modules in.
 *
 * What is reported: uncaught JavaScript errors, failed and slow requests, sync
 * and upload failures, and how long the app took to start. What is never sent:
 * passwords, tokens, money or personal details (scrub.ts), and no photo or
 * transaction payload ever goes in a report.
 */
import { onlineManager } from "@tanstack/react-query";
import { AppState, Platform } from "react-native";

import { createMonitor, MonitorContext, MonitorEvent } from "./monitor";
import { scrubUrl } from "./scrub";

/** A request slower than this is worth a report. */
export const SLOW_REQUEST_MS = 8_000;
/** The path reports go to; never itself reported, or a failure would loop. */
export const EVENTS_PATH = "/monitoring/events";

const STORE_KEY = "bims_monitor_buffer";
const FLUSH_EVERY_MS = 60_000;

let deviceId: string | null = null;
let appVersion = "";
let otaUpdateId: string | null = null;
let runtimeVersion: string | null = null;
let deviceModel = "";
let osVersion = "";

const startedAt = Date.now();
let started = false;

const monitor = createMonitor({
  context: (): MonitorContext => ({
    device_id: deviceId,
    app_version: appVersion,
    ota_update_id: otaUpdateId,
    runtime_version: runtimeVersion,
    os: Platform.OS,
    os_version: osVersion,
    device_model: deviceModel,
  }),
  canSend: () => onlineManager.isOnline() && signedIn(),
  send: async (batch, context) => {
    // Loaded here, not at the top, because the HTTP client reports its own
    // failures through this module and the two would otherwise import each other.
    const { http } = await import("@/api/client");
    await http.post(EVENTS_PATH, {
      device_id: context.device_id ?? undefined,
      context: {
        app_version: context.app_version,
        ota_update_id: context.ota_update_id ?? undefined,
        runtime_version: context.runtime_version ?? undefined,
        os: context.os,
        os_version: context.os_version,
        device_model: context.device_model,
      },
      events: batch.map((e) => ({
        type: e.type, message: e.message, detail: e.detail,
        occurred_at: e.occurred_at, count: e.count,
      })),
    });
  },
});

function signedIn(): boolean {
  try {
    // Required lazily for the same import-cycle reason as above.
    // eslint-disable-next-line @typescript-eslint/no-var-requires
    return !!require("@/api/tokenStore").tokenStore.getAccess();
  } catch {
    return false;
  }
}

// --- saving the buffer across a crash -------------------------------------

async function persist(): Promise<void> {
  try {
    const AsyncStorage = (await import("@react-native-async-storage/async-storage")).default;
    await AsyncStorage.setItem(STORE_KEY, JSON.stringify(monitor.snapshot()));
  } catch {
    // Nothing useful to do; the report is best effort.
  }
}

async function restore(): Promise<void> {
  try {
    const AsyncStorage = (await import("@react-native-async-storage/async-storage")).default;
    const raw = await AsyncStorage.getItem(STORE_KEY);
    if (raw) monitor.restore(JSON.parse(raw) as MonitorEvent[]);
  } catch {
    // A corrupt save is dropped.
  }
}

// --- start-up --------------------------------------------------------------

/**
 * Call once, as early as possible. Installs the uncaught-error handler,
 * learns what build and handset this is, and brings back any report that was
 * waiting when the app last died.
 */
export function initMonitoring(): void {
  if (started) return;
  started = true;
  try {
    installGlobalHandler();
    void learnDevice();
    void restore().then(() => flushSoon());
    AppState.addEventListener("change", (s) => {
      if (s === "active") void flushSoon();
      else void persist();
    });
    setInterval(() => void monitor.flush().then(persist), FLUSH_EVERY_MS);
  } catch {
    // Never let monitoring stop the app starting.
  }
}

async function learnDevice(): Promise<void> {
  try {
    const Constants = (await import("expo-constants")).default;
    appVersion = Constants.expoConfig?.version ?? "";
  } catch { /* leave blank */ }
  try {
    const Device = await import("expo-device");
    deviceModel = Device.modelName ?? "";
    osVersion = Device.osVersion ?? "";
  } catch { /* leave blank */ }
  try {
    const Updates = await import("expo-updates");
    otaUpdateId = Updates.updateId ?? null;
    runtimeVersion = Updates.runtimeVersion ?? null;
  } catch { /* not in a build with updates */ }
  try {
    deviceId = await (await import("@/offline/identity")).currentDeviceId();
  } catch { /* leave null */ }
}

function installGlobalHandler(): void {
  const utils = (globalThis as { ErrorUtils?: {
    getGlobalHandler?: () => (e: unknown, fatal?: boolean) => void;
    setGlobalHandler?: (h: (e: unknown, fatal?: boolean) => void) => void;
  } }).ErrorUtils;
  if (!utils?.setGlobalHandler) return;
  const previous = utils.getGlobalHandler?.();
  utils.setGlobalHandler((error, isFatal) => {
    try {
      const err = error as { message?: string; name?: string; stack?: string } | undefined;
      monitor.record("js_error", err?.message ?? String(error), {
        fatal: !!isFatal,
        name: err?.name,
        // The top of the stack says where; the rest only makes a larger report.
        stack: String(err?.stack ?? "").split("\n").slice(0, 8).join("\n"),
      });
      // A fatal error ends the app before the next scheduled send, so it is
      // saved now and goes out the next time the app opens.
      void persist();
    } catch { /* never mask the original error */ }
    previous?.(error, isFatal);
  });
}

async function flushSoon(): Promise<void> {
  await monitor.flush();
  await persist();
}

/** The app has drawn its first screen: record how long that took. */
export function markStartupComplete(): void {
  try {
    const detail: Record<string, unknown> = { duration_ms: Date.now() - startedAt };
    void (async () => {
      try {
        const Device = await import("expo-device");
        if (Device.totalMemory) detail.total_memory_mb = Math.round(Device.totalMemory / 1_048_576);
      } catch { /* optional */ }
      try {
        const { Paths } = await import("expo-file-system");
        detail.disk_free_mb = Math.round(Paths.availableDiskSpace / 1_048_576);
        detail.disk_total_mb = Math.round(Paths.totalDiskSpace / 1_048_576);
      } catch { /* optional */ }
      monitor.record("startup", "App started", detail);
      void flushSoon();
    })();
  } catch { /* never block */ }
}

// --- helpers other modules call -------------------------------------------

interface RequestFacts {
  method?: string;
  url?: string;
  status?: number;
  durationMs?: number;
  code?: string;
}

function isOwnRequest(url?: string): boolean {
  return !!url && url.includes(EVENTS_PATH);
}

/**
 * A request failed in a way that is the server's or the network's fault: no
 * answer at all, or a 5xx. Validation errors, permission refusals and expired
 * sessions are the user's business, not faults, and are not reported.
 */
export function reportApiFailure(facts: RequestFacts): void {
  try {
    if (isOwnRequest(facts.url)) return;
    // With no signal every request fails; that is the offline queue's job to
    // handle and not a fault to report.
    if (!onlineManager.isOnline()) return;
    const status = facts.status;
    if (status != null && status < 500) return;
    monitor.record("api_error",
      `${facts.method ?? "GET"} ${scrubUrl(facts.url ?? "")} ${status ?? "no response"}`,
      { status: status ?? null, code: facts.code, duration_ms: facts.durationMs });
  } catch { /* never throw */ }
}

/** A request that succeeded but took too long. */
export function reportSlowRequest(facts: RequestFacts): void {
  try {
    if (isOwnRequest(facts.url)) return;
    if ((facts.durationMs ?? 0) < SLOW_REQUEST_MS) return;
    monitor.record("slow_request",
      `${facts.method ?? "GET"} ${scrubUrl(facts.url ?? "")}`,
      { status: facts.status ?? null, duration_ms: facts.durationMs });
  } catch { /* never throw */ }
}

/** A queued entry reached a final failed or conflict state. No payload is sent. */
export function reportSyncFailure(facts: {
  transactionType: string;
  hasFiles: boolean;
  status?: number;
  code?: string;
  attempts: number;
  conflict?: boolean;
}): void {
  try {
    monitor.record(
      facts.hasFiles && !facts.conflict ? "upload_failure" : "sync_failure",
      `${facts.conflict ? "Conflict" : "Failed"}: ${facts.transactionType}`,
      { transaction_type: facts.transactionType, status: facts.status ?? null,
        code: facts.code, attempts: facts.attempts, has_files: facts.hasFiles });
    void persist();
  } catch { /* never throw */ }
}

/** For tests and diagnostics. */
export const __monitor = monitor;
