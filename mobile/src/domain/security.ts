/**
 * What may be offered on a device or a rule: the same choices the website makes. The server checks
 * every one of them again.
 */
import { DeviceAction, DeviceRow, RuleRow } from "@/api/security";

export interface Offered {
  action: DeviceAction;
  title: string;
  message: string;
  destructive?: boolean;
}

export function deviceActions(
  status: DeviceRow["status"] | "",
  trusted: boolean,
  permissions: string[],
  /** The phone in your hand: blocking or revoking it would shut you out, so neither is offered. */
  own = false,
): Offered[] {
  const can = (code: string) => permissions.includes(code);
  const out: Offered[] = [];
  if (!status) return out;
  if (status !== "approved" && can("devices.approve")) {
    out.push({
      action: "approve",
      title: status === "blocked" ? "Unblock" : "Approve",
      message: "This device will be able to sign in.",
    });
  }
  if (status === "pending" && can("devices.approve")) {
    out.push({ action: "reject", title: "Reject", message: "This device will not be let in.", destructive: true });
  }
  if (status === "approved" && can("devices.trust")) {
    out.push(trusted
      ? { action: "untrust", title: "Remove trust", message: "This device will no longer be trusted." }
      : { action: "trust", title: "Mark as trusted", message: "Trust this device?" });
  }
  if (status === "pending") return out;
  if (!own && status !== "blocked" && can("devices.block")) {
    out.push({
      action: "block",
      title: "Block",
      message: "It is signed out at once and cannot sign in again, even after reinstalling the app.",
      destructive: true,
    });
  }
  if (!own && status !== "revoked" && can("devices.revoke")) {
    out.push({
      action: "revoke",
      title: "Revoke",
      message: "It is signed out and has to be approved again before it can be used.",
      destructive: true,
    });
  }
  return out;
}

/** One line under a user's name on the Sign-in Rules list. */
export function ruleSummary(rule: RuleRow): string {
  const limit = rule.max_devices ?? rule.default_max_devices;
  const parts = [
    rule.lock_to_one_phone ? `Locked to ${rule.locked_device || "the next phone to sign in"}` : "",
    rule.app_only ? "App only" : "",
    rule.web_only ? "Web only" : "",
    limit ? `Up to ${limit} phone${limit === 1 ? "" : "s"}` : "",
    rule.require_approval ? "Approval required" : "",
  ].filter(Boolean);
  return parts.join(" · ") || "No limits";
}

/** What is wrong with a rule as typed, or "" when it can be saved. */
export function ruleProblem(appOnly: boolean, webOnly: boolean, maxDevices: string): string {
  if (appOnly && webOnly) {
    return "Choose App only or Web only, not both: together they shut the user out.";
  }
  const text = maxDevices.trim();
  if (text && !(/^\d+$/.test(text) && Number(text) <= 50)) {
    return "Maximum phones is a number from 0 to 50, or empty.";
  }
  return "";
}
