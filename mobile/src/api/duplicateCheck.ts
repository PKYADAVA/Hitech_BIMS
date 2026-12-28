/**
 * "Is this already on the books?" — the website's duplicate alert, for the phone's entry screens.
 *
 * Asks the server, which runs the very same rules the website's Add pages do, so the two never
 * disagree about what makes two entries alike. Advisory in the same way: a screen lists what was
 * found and asks before saving; it never refuses.
 *
 * Never throws and never waits long. A phone with no signal, a slow link or a server that does not
 * know the question must still be able to save, so every failure is read as "nothing found".
 */
import { Envelope } from "@/api/types";
import { http } from "./client";

export interface DuplicateMatch {
  id: number;
  /** dd-mm-yyyy, as the website prints it. */
  date: string;
  /** "SALE-00012 · Farm A · Customer · 120 birds, 240 kg". */
  text: string;
  /** True when the match is a typed number (Doc No, DC No…) already used, not a look-alike. */
  number: boolean;
}

/** The website's own entry-type key, with the few fields that say what the entry is. */
export interface Probe {
  key: string;
  params: Record<string, string | number | null | undefined>;
  /** The record being edited, so it is not reported as its own twin. */
  exclude?: number | null;
}

/** How long a save waits for the answer before going ahead without it. */
export const CHECK_TIMEOUT_MS = 4000;

const clean = (params: Probe["params"]): Record<string, string> => {
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(params)) {
    if (v === undefined || v === null) continue;
    const text = String(v).trim();
    if (text !== "") out[k] = text;
  }
  return out;
};

export async function findDuplicates(probe: Probe): Promise<DuplicateMatch[]> {
  const params = clean(probe.params);
  if (probe.exclude) params.exclude = String(probe.exclude);
  try {
    const res = await http.get<Envelope<{ matches: DuplicateMatch[] }>>(
      `/duplicate-check/${probe.key}`, { params, timeout: CHECK_TIMEOUT_MS });
    const matches = res.data?.data?.matches;
    return Array.isArray(matches) ? matches : [];
  } catch {
    return [];
  }
}
