/**
 * Collecting what went wrong on the phone, and getting it to the ERP.
 *
 * The rules, in order of how much they matter:
 *
 * 1. Reporting must never be the thing that breaks the app. Every public
 *    function here swallows its own failures.
 * 2. Nothing sensitive leaves the device. Every event is scrubbed (scrub.ts) at
 *    the moment it is recorded, not at the moment it is sent, so a secret is
 *    never even held in the buffer.
 * 3. A fault that repeats must not become a flood. Identical events inside a
 *    short window are counted, not stored again, and there is an hourly cap.
 * 4. Reports survive a crash. The buffer can be saved and restored, because the
 *    most interesting event is the one that killed the app before it could send.
 *
 * Kept free of the network, storage and platform APIs, which are handed in, so
 * the behaviour can be tested without a phone.
 */
import { scrub, scrubString } from "./scrub";

export type EventType =
  | "js_error"
  | "api_error"
  | "slow_request"
  | "sync_failure"
  | "upload_failure"
  | "startup";

export interface MonitorEvent {
  type: EventType;
  message: string;
  detail?: Record<string, unknown>;
  occurred_at: string;
  /** How many identical events this one stands for (see dedupe). */
  count: number;
}

/** What is true of the whole device and build, sent beside the events. */
export interface MonitorContext {
  device_id?: string | null;
  app_version?: string;
  ota_update_id?: string | null;
  runtime_version?: string | null;
  os?: string;
  os_version?: string;
  device_model?: string;
}

export interface MonitorOptions {
  /** Delivers one batch. Resolve on success, reject on failure. */
  send: (batch: MonitorEvent[], context: MonitorContext) => Promise<void>;
  context: () => MonitorContext;
  /** Is it worth trying to send right now (signed in and online)? */
  canSend?: () => boolean;
  now?: () => number;
  /** Events held at most. The oldest go first. */
  maxBuffer?: number;
  /** Identical events inside this window are merged. */
  dedupeMs?: number;
  /** Events recorded at most per hour; the rest are counted, not kept. */
  maxPerHour?: number;
  /** Events per request. */
  batchSize?: number;
}

export interface Monitor {
  record(type: EventType, message: string, detail?: Record<string, unknown>): void;
  flush(): Promise<void>;
  /** The events currently held, for saving across a crash. */
  snapshot(): MonitorEvent[];
  /** Put previously saved events back (older than what is already held). */
  restore(saved: MonitorEvent[]): void;
  /** Events dropped for volume since the app started. */
  dropped(): number;
}

const HOUR = 3_600_000;

export function createMonitor(options: MonitorOptions): Monitor {
  const now = options.now ?? Date.now;
  const maxBuffer = options.maxBuffer ?? 50;
  const dedupeMs = options.dedupeMs ?? 60_000;
  const maxPerHour = options.maxPerHour ?? 60;
  const batchSize = options.batchSize ?? 20;

  let buffer: MonitorEvent[] = [];
  const lastSeen = new Map<string, { at: number; event: MonitorEvent }>();
  let hourStart = now();
  let inHour = 0;
  let droppedCount = 0;
  let flushing = false;

  function record(type: EventType, message: string, detail?: Record<string, unknown>): void {
    try {
      const t = now();
      if (t - hourStart >= HOUR) {
        hourStart = t;
        inHour = 0;
      }

      const text = scrubString(String(message ?? ""));
      const key = `${type}|${text}`;
      const seen = lastSeen.get(key);
      if (seen && t - seen.at < dedupeMs && buffer.includes(seen.event)) {
        seen.event.count += 1;
        seen.at = t;
        return;
      }

      if (inHour >= maxPerHour) {
        droppedCount += 1;
        return;
      }
      inHour += 1;

      const event: MonitorEvent = {
        type,
        message: text,
        detail: detail ? (scrub(detail) as Record<string, unknown>) : undefined,
        occurred_at: new Date(t).toISOString(),
        count: 1,
      };
      buffer.push(event);
      lastSeen.set(key, { at: t, event });
      if (lastSeen.size > 200) lastSeen.clear();
      if (buffer.length > maxBuffer) buffer = buffer.slice(buffer.length - maxBuffer);
    } catch {
      // Reporting a fault must never become one.
    }
  }

  async function flush(): Promise<void> {
    if (flushing || !buffer.length) return;
    if (options.canSend && !options.canSend()) return;
    flushing = true;
    try {
      const batch = buffer.slice(0, batchSize);
      await options.send(batch, options.context());
      // Only what was sent is removed: events recorded meanwhile stay.
      buffer = buffer.filter((e) => !batch.includes(e));
    } catch {
      // Keep everything; the next flush tries again.
    } finally {
      flushing = false;
    }
  }

  return {
    record,
    flush,
    snapshot: () => buffer.slice(),
    restore(saved) {
      try {
        const valid = (Array.isArray(saved) ? saved : []).filter(
          (e) => e && typeof e.type === "string" && typeof e.message === "string");
        buffer = valid.concat(buffer).slice(-maxBuffer);
      } catch {
        // A corrupt save is not worth a failed start.
      }
    },
    dropped: () => droppedCount,
  };
}
