import { DuplicateMatch, findDuplicates, Probe } from "@/api/duplicateCheck";
import { confirm } from "@/ui/confirm";

/** Most questions one save will ask, so a long sheet cannot hold the save up. */
export const MAX_PROBES = 12;
/** Most look-alikes listed in the dialog; the rest are counted. */
const MAX_LISTED = 5;

/** The same probe asked twice finds the same thing: ask once. */
export function uniqueProbes(probes: Probe[]): Probe[] {
  const seen = new Set<string>();
  const out: Probe[] = [];
  for (const p of probes) {
    const sig = JSON.stringify([p.key, Object.entries(p.params).sort(), p.exclude ?? null]);
    if (seen.has(sig)) continue;
    seen.add(sig);
    out.push(p);
  }
  return out.slice(0, MAX_PROBES);
}

/** The dialog's text for what was found. Pure, so what the person is told is testable. */
export function describeMatches(matches: DuplicateMatch[], noun: string): string {
  const shown = matches.slice(0, MAX_LISTED).map((m) => `• ${m.text}${m.date ? ` (${m.date})` : ""}`);
  const more = matches.length - shown.length;
  return [
    `This ${noun} looks like one already on the books:`,
    ...shown,
    ...(more > 0 ? [`…and ${more} more.`] : []),
    "",
    "Save it anyway only if it really is a second one.",
  ].join("\n");
}

/** Matches from several probes, each record once. */
export function mergeMatches(results: DuplicateMatch[][], probes: Probe[]): DuplicateMatch[] {
  const seen = new Set<string>();
  const out: DuplicateMatch[] = [];
  results.forEach((found, i) => {
    for (const m of found) {
      const sig = `${probes[i].key}:${m.id}:${m.number ? "n" : "m"}:${m.text}`;
      if (seen.has(sig)) continue;
      seen.add(sig);
      out.push(m);
    }
  });
  return out;
}

/**
 * Ask whether what is about to be saved is already on the books, and if it looks like it is, ask the
 * person before going on.
 *
 * Returns true to carry on with the save: nothing found, the answer did not come, or the person said
 * save anyway. False means they chose to go back.
 */
export async function goAheadDespiteTwins(probes: Probe[], noun: string): Promise<boolean> {
  const asked = uniqueProbes(probes);
  if (!asked.length) return true;
  const results = await Promise.all(asked.map((p) => findDuplicates(p)));
  const matches = mergeMatches(results, asked);
  if (!matches.length) return true;
  return confirm({
    title: "Possible duplicate",
    message: describeMatches(matches, noun),
    confirmLabel: "Save anyway",
    cancelLabel: "Go back",
  });
}
