/**
 * Whether the phone should be told its alerts are switched off. Pure, so the
 * rule can be tested without a device.
 */

export interface NotificationPermission {
  granted: boolean;
  /** "undetermined" until the OS has been asked once. */
  status: string;
  /** False once the OS will no longer show its dialog (refused twice / "never ask again"). */
  canAskAgain: boolean;
}

/**
 *   ok        — allowed: nothing to say.
 *   ask       — not decided, or refused but the OS will still ask: show its dialog.
 *   settings  — refused for good: only this app's settings can allow it.
 */
export type NotificationNeed = "ok" | "ask" | "settings";

export function notificationNeed(perm: NotificationPermission): NotificationNeed {
  if (perm.granted) return "ok";
  return perm.status === "undetermined" || perm.canAskAgain ? "ask" : "settings";
}

export const NOTIFICATION_COPY = {
  message: "Notifications are off, so you will miss alerts.",
  ask: "Turn on",
  settings: "Open settings",
};
