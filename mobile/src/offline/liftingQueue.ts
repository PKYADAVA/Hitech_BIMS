import { CHALLANS, PHOTOS } from "@/api/lifting";
import { removeDraft } from "@/offline/liftingDraft";
import { deleteEntry, listEntries } from "@/offline/queue";
import { OfflineEntry } from "@/offline/types";

/** Whether a waiting queue step is one of this challan's: its own steps, or a photo filed against it. */
export function isStepOfChallan(e: Pick<OfflineEntry, "path" | "payload">, serverId: number): boolean {
  if (e.path.startsWith(`${CHALLANS}${serverId}/`)) return true;
  if (e.path !== PHOTOS) return false;
  // The queue keeps the body's fields as the payload, so a photo's challan sits directly on it.
  const challan = e.payload?.challan;
  return challan != null && Number(challan) === serverId;
}

/**
 * Drop the sync steps still waiting for a challan the website has deleted. They can only come back
 * 404 and sit as failures in the Sync Center for ever.
 */
export async function discardStepsOfChallan(serverId: number): Promise<number> {
  const entries = await listEntries();
  const mine = entries.filter((e) => e.sync_status !== "synced" && isStepOfChallan(e, serverId));
  for (const e of mine) await deleteEntry(e.local_id);
  return mine.length;
}

/**
 * Clear everything this phone still holds for a lifting the website has deleted: its saved copy and
 * its waiting sync steps. Either may be absent (a row that only ever came from the server list).
 */
export async function forgetGoneLifting(serverId: number | null, uuid: string | null): Promise<void> {
  if (serverId != null) await discardStepsOfChallan(serverId);
  if (uuid) await removeDraft(uuid);
}
