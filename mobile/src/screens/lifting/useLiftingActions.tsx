import React, { useState } from "react";

import {
  cancelOnServer, deleteOnServer, draftFromServer, errorText, isGoneOnServer, reopenOnServer,
} from "@/api/lifting";
import { challanHtml } from "@/domain/liftingChallanHtml";
import { liftActions } from "@/domain/liftingActions";
import { patchDraft } from "@/domain/liftingDraft";
import { loadDraft, removeDraft, saveDraft } from "@/offline/liftingDraft";
import { forgetGoneLifting } from "@/offline/liftingQueue";
import { queryClient } from "@/query/queryClient";
import { usePermissionsStore } from "@/store/permissionsStore";
import { confirm, notify } from "@/ui/confirm";
import { docFromDraft } from "./doc";
import { CardAction, LiftItem } from "./LiftingRowCard";
import { ReasonModal } from "./ReasonModal";

/** The two screens an action sends the person on to. */
interface Nav {
  navigate: {
    (screen: "LiftingWizard", params: { uuid?: string; serverRow?: LiftItem["serverRow"] }): void;
    (screen: "DocumentPrint", params: { html: string; title: string; action: "print" }): void;
  };
}

/**
 * The register's Action column — Edit/View, Print, Cancel, Delete — as the website offers it, for any
 * list of liftings. `refresh` is called after a change so the list shows the result. Render `modal`
 * somewhere on the screen: it is the box Reopen asks its reason in.
 */
export function useLiftingActions(navigation: Nav, refresh: () => Promise<void> | void) {
  const can = usePermissionsStore((s) => s.canResource);
  const perms = {
    add: can("ready-bird-lifting", "broiler", "add"),
    edit: can("ready-bird-lifting", "broiler", "edit"),
    delete: can("ready-bird-lifting", "broiler", "delete"),
  };
  const [busyKey, setBusyKey] = useState<string | null>(null);
  // The lifting a written reason is being asked for, and what for.
  const [asking, setAsking] = useState<{ item: LiftItem; what: "reopen" | "cancel" } | null>(null);

  const open = (item: LiftItem) => {
    if (item.waiting) return navigation.navigate("LiftingWizard", { uuid: item.uuid });
    // On the server: resume it while it is being worked on, read it once posted or cancelled.
    return navigation.navigate("LiftingWizard", { serverRow: item.serverRow, uuid: item.uuid || undefined });
  };

  /** The challan as the printed sheet: this phone's copy if it has one (it holds the signatures), else the server's. */
  const printIt = async (item: LiftItem) => {
    const now = new Date().toISOString();
    const mine = item.uuid ? await loadDraft(item.uuid) : null;
    const draft = mine ?? (item.serverRow ? await draftFromServer(item.serverRow, now) : null);
    if (!draft) throw new Error("This lifting is no longer on this phone.");
    navigation.navigate("DocumentPrint", {
      html: challanHtml(docFromDraft(draft, item.serverRow)), title: item.challanNo, action: "print",
    });
  };

  const cancelIt = async (item: LiftItem, reason: string) => {
    if (item.serverId) await cancelOnServer(item.serverId, reason);
    const mine = item.uuid ? await loadDraft(item.uuid) : null;
    if (mine) await saveDraft(patchDraft(mine, { status: "cancelled" }, new Date().toISOString()));
  };

  const deleteIt = async (item: LiftItem) => {
    const yes = await confirm({
      title: "Delete this lifting?",
      message: item.gone
        ? `${item.challanNo} was deleted on the website. This clears what is left of it on this phone.`
        : item.serverId
          ? `${item.challanNo} and its weighments are removed from the server.`
          : "It was never sent to the server; it is removed from this phone.",
      confirmLabel: "Delete", cancelLabel: "Keep it", destructive: true,
    });
    if (!yes) return;
    // A challan already deleted on the website counts as deleted (deleteOnServer accepts that), so the
    // phone's copy always goes too instead of being stuck behind a refusal.
    if (item.serverId) await deleteOnServer(item.serverId);
    // Steps still waiting to sync for a challan the website deleted could only come back 404.
    if (item.gone) await forgetGoneLifting(item.serverId, item.uuid || null);
    else if (item.uuid) await removeDraft(item.uuid);
  };

  /** The reason is asked for by the box below; this does the reopening once it is written. */
  const reopenIt = async (item: LiftItem, reason: string) => {
    if (!item.serverId) return;
    await reopenOnServer(item.serverId, reason);
    // The phone's copy still says posted and locked; the server's is the one to work from now.
    if (item.uuid) await removeDraft(item.uuid);
  };

  const run = async (item: LiftItem, key: string, work: () => Promise<void>) => {
    setBusyKey(`${item.key}:${key}`);
    try {
      await work();
      if (key !== "print") {
        queryClient.invalidateQueries({ queryKey: ["lifting"] });
        await refresh();
      }
    } catch (e) {
      // Any action on a challan the website has deleted gets "not found". The list on screen was just
      // an out-of-date copy, so clear the leftovers and refresh it instead of reporting a failure.
      if (isGoneOnServer(e)) {
        try {
          await forgetGoneLifting(item.serverId, item.uuid || null);
          queryClient.invalidateQueries({ queryKey: ["lifting"] });
          await refresh();
        } catch { /* the list refreshes on the next open */ }
        notify("Already deleted", `${item.challanNo} was deleted on the website, so it has been removed from this phone.`);
        return;
      }
      const what = { print: "print", cancel: "cancel", reopen: "reopen", delete: "delete" }[key] ?? "do that";
      notify(`Could not ${what}`, errorText(e));
    } finally {
      setBusyKey(null);
    }
  };

  const actionsFor = (item: LiftItem): CardAction[] => liftActions({ ...item, hasSale: !!item.birdSale }, perms).map((a): CardAction => {
    const busy = busyKey === `${item.key}:${a.key}`;
    switch (a.key) {
      case "open":
        return { key: a.key, label: a.label, icon: a.label === "Edit" ? "pencil-outline" : "eye-outline",
                 tone: a.label === "Edit" ? "tint" : "info", onPress: () => open(item) };
      case "print":
        return { key: a.key, label: a.label, icon: "printer-outline", tone: "textMuted", busy,
                 onPress: () => void run(item, "print", () => printIt(item)) };
      case "reopen":
        return { key: a.key, label: a.label, icon: "lock-open-variant-outline", tone: "warning", busy,
                 onPress: () => setAsking({ item, what: "reopen" }) };
      case "cancel":
        return { key: a.key, label: a.label, icon: "cancel", tone: "warning", busy,
                 onPress: () => setAsking({ item, what: "cancel" }) };
      default:
        return { key: a.key, label: a.label, icon: "trash-can-outline", tone: "danger", busy,
                 onPress: () => void run(item, "delete", () => deleteIt(item)) };
    }
  });

  const item = asking?.item;
  const cancelling = asking?.what === "cancel";
  const modal = (
    <ReasonModal
      open={!!asking}
      title={cancelling ? "Cancel this lifting" : "Reopen posted challan"}
      message={!item ? undefined : cancelling
        ? `${item.challanNo} is closed with no birds taken off the batch, and cannot be reopened.`
        : `${item.challanNo}: its ${item.birds.toLocaleString("en-IN")} birds go back to the flock until it is posted again.`}
      confirmLabel={cancelling ? "Cancel Lifting" : "Reopen"}
      danger={cancelling}
      onClose={() => setAsking(null)}
      onSubmit={(reason) => {
        const picked = asking;
        setAsking(null);
        if (!picked) return;
        if (picked.what === "cancel") void run(picked.item, "cancel", () => cancelIt(picked.item, reason));
        else void run(picked.item, "reopen", () => reopenIt(picked.item, reason));
      }}
    />
  );

  return { actionsFor, open, canAdd: perms.add, modal };
}
