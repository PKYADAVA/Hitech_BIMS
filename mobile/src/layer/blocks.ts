/** The rules about server-drawn pages that need no screen, so they can be tested on their own. */
import { LayerBlock, LayerTarget } from "./types";

/** The block kinds this build can draw. A kind it does not know is left out, never shown broken. */
const KNOWN = new Set(["figures", "facts", "list", "note", "actions"]);

export function knownBlocks(blocks: LayerBlock[] | undefined): LayerBlock[] {
  return (blocks ?? []).filter((b) => KNOWN.has(b.type));
}

/** What to keep after a day is picked. Today is kept as "no date", so the page moves on with the calendar
 *  instead of staying on the day it was picked. */
export function pickedDate(picked: string, today: string | undefined): string {
  return picked === today ? "" : picked;
}

/** Where a tap leads, as a route in the Layer stack; null for a place this build does not have. */
export function routeFor(target: LayerTarget | undefined): [string, Record<string, unknown>] | null {
  if (!target) return null;
  switch (target.screen) {
    case "page":
      return target.path ? ["Page", { path: target.path, title: target.title }] : null;
    case "form":
      return target.key
        ? ["Form", { key: target.key, kind: target.kind ?? "doc", id: target.id, initial: target.initial }]
        : null;
    case "list":
      return target.key ? ["List", { kind: target.kind ?? "doc", key: target.key }] : null;
    case "detail":
      return target.key && target.id ? ["Detail", { key: target.key, id: target.id }] : null;
    case "report":
      return target.tab ? ["Report", { tab: target.tab, title: target.title ?? "Report" }] : null;
    default:
      return null;
  }
}

export function toneFor(tone: string | undefined): "neutral" | "success" | "danger" | "warning" {
  return tone === "good" ? "success" : tone === "bad" ? "danger" : tone === "warn" ? "warning" : "neutral";
}
