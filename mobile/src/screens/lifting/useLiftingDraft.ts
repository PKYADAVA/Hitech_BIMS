import { useCallback, useEffect, useRef, useState } from "react";

import { draftFromServer, pushDraft } from "@/api/lifting";
import { Row } from "@/api/types";
import { onlineManager } from "@tanstack/react-query";
import { LiftingDraft, newDraft, staleFinishedCopy } from "@/domain/liftingDraft";
import { newLocalId } from "@/offline/identity";
import { loadDraft, saveDraft } from "@/offline/liftingDraft";
import { localDay } from "@/utils/format";

/**
 * The lifting being worked on, kept in step with the phone's storage.
 *
 * Every change goes through `update`, which applies a pure function from domain/liftingDraft,
 * shows the result at once and writes it to the phone before anything else can happen — so
 * "Accept" is only ever as slow as one small write, and a crash loses nothing that was accepted.
 *
 * Opens one of three ways: a new draft (no arguments), a draft already on this phone (`uuid`), or
 * a challan only the server holds (`serverRow`), which is copied down first.
 */
export function useLiftingDraft(args: { uuid?: string; serverRow?: Row }) {
  const [draft, setDraft] = useState<LiftingDraft | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Always the latest, for callbacks that outlive a render.
  const latest = useRef<LiftingDraft | null>(null);

  const adopt = useCallback((d: LiftingDraft) => {
    latest.current = d;
    setDraft(d);
  }, []);

  useEffect(() => {
    let live = true;
    (async () => {
      try {
        const now = new Date().toISOString();
        let d: LiftingDraft | null = null;
        if (args.uuid) d = await loadDraft(args.uuid);
        if (!d && args.serverRow) {
          // The phone's own copy wins when there is one: it may hold rows the server has not seen.
          const uuid = String(args.serverRow.client_uuid ?? "");
          d = uuid ? await loadDraft(uuid) : null;
          // A finished challan is read from the server again when there is a signal, so a copy saved
          // before the phone kept signatures and the checklist is made whole; offline, the saved one stands.
          if (d && staleFinishedCopy(d) && onlineManager.isOnline()) {
            d = await draftFromServer(args.serverRow, now).catch(() => d);
          }
          if (!d) d = await draftFromServer(args.serverRow, now);
          await saveDraft(d);
        }
        if (!d && !args.uuid && !args.serverRow) {
          d = newDraft(await newLocalId(), localDay(), now);
          await saveDraft(d);
        }
        if (live) {
          if (d) adopt(d);
          else setError("This lifting is no longer on this phone.");
        }
      } catch (e) {
        if (live) setError((e as Error)?.message || "Could not open this lifting.");
      }
    })();
    return () => { live = false; };
  // The arguments identify the lifting; changing them mid-screen is not something this screen does.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /** Apply a change; resolves once it is on the phone's storage. */
  const update = useCallback(async (change: (d: LiftingDraft) => LiftingDraft): Promise<LiftingDraft | null> => {
    const base = latest.current;
    if (!base) return null;
    const next = change(base);
    adopt(next);
    await saveDraft(next);
    return next;
  }, [adopt]);

  /** Try to bring the server's copy level, without waiting on it. */
  const syncQuietly = useCallback(() => {
    const d = latest.current;
    if (!d) return;
    void pushDraft(d).then(async (change) => {
      if (!Object.keys(change).length) return;
      // Merge into the *latest* draft: the person may have accepted another reading since.
      await update((cur) => ({ ...cur, ...change }));
    });
  }, [update]);

  return { draft, error, update, syncQuietly };
}
