import AsyncStorage from "@react-native-async-storage/async-storage";

import { LiftingDraft } from "@/domain/liftingDraft";

/**
 * Where a lifting lives while it is being weighed.
 *
 * One AsyncStorage entry per challan plus a small index. Written on every change
 * (the screens save as they go), so the phone dying mid-lifting loses at most the
 * reading being typed. Writes to one draft are chained, so two quick taps cannot
 * land out of order and leave the older copy standing.
 */
const KEY = (uuid: string) => `lifting:draft:${uuid}`;
const INDEX = "lifting:index";

const chains = new Map<string, Promise<unknown>>();

function inOrder<T>(key: string, work: () => Promise<T>): Promise<T> {
  const prior = chains.get(key) ?? Promise.resolve();
  const next = prior.then(work, work);
  chains.set(key, next.catch(() => undefined));
  return next;
}

async function readIndex(): Promise<string[]> {
  try {
    const raw = await AsyncStorage.getItem(INDEX);
    const list = raw ? JSON.parse(raw) : [];
    return Array.isArray(list) ? list.filter((x) => typeof x === "string") : [];
  } catch {
    return [];
  }
}

export function saveDraft(draft: LiftingDraft): Promise<void> {
  return inOrder("index", async () => {
    await AsyncStorage.setItem(KEY(draft.uuid), JSON.stringify(draft));
    const index = await readIndex();
    if (!index.includes(draft.uuid)) {
      await AsyncStorage.setItem(INDEX, JSON.stringify([...index, draft.uuid]));
    }
  });
}

export async function loadDraft(uuid: string): Promise<LiftingDraft | null> {
  try {
    const raw = await AsyncStorage.getItem(KEY(uuid));
    return raw ? (JSON.parse(raw) as LiftingDraft) : null;
  } catch {
    // A draft that cannot be read is treated as absent; the server copy, if any, still stands.
    return null;
  }
}

/** Every draft on this phone, newest first. */
export async function listDrafts(): Promise<LiftingDraft[]> {
  const index = await readIndex();
  const found = await Promise.all(index.map(loadDraft));
  return found
    .filter((d): d is LiftingDraft => !!d)
    .sort((a, b) => (a.updatedAt < b.updatedAt ? 1 : -1));
}

export function removeDraft(uuid: string): Promise<void> {
  return inOrder("index", async () => {
    await AsyncStorage.removeItem(KEY(uuid));
    const index = await readIndex();
    await AsyncStorage.setItem(INDEX, JSON.stringify(index.filter((u) => u !== uuid)));
  });
}
