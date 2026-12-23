import { isOpen } from "./lifting";

/**
 * The register's Action column, as the website offers it: Edit (View when it may not be edited),
 * Print, Cancel and Delete — each shown only where the website would show it.
 */
export type LiftActionKey = "open" | "print" | "reopen" | "cancel" | "delete";

export interface LiftActionPerms {
  add: boolean;
  edit: boolean;
  delete: boolean;
}

export interface LiftActionFacts {
  status: string;
  /** Only on this phone, or waiting in the sync queue. */
  waiting: boolean;
  /** Handed to the sync queue: read-only until the server confirms. */
  queued: boolean;
  /** The server's id for it; null while only the phone knows it. */
  serverId: number | null;
  /** A Bird Sale has been raised from it, so it can no longer be taken back. */
  hasSale?: boolean;
  /** The website no longer has it (deleted there): only the phone's copy is left. */
  gone?: boolean;
}

export interface LiftAction {
  key: LiftActionKey;
  label: string;
}

export function liftActions(f: LiftActionFacts, perms: LiftActionPerms): LiftAction[] {
  // Deleted on the website: nothing can be edited, posted or cancelled any more, and the server has
  // nothing to refuse. The phone's leftover copy may always be cleared, whatever its status or queue,
  // and without the Delete tick — it removes no record anyone else can still see.
  if (f.gone) return [{ key: "open", label: "View" }, { key: "delete", label: "Delete" }];
  const open = isOpen(f.status) && !f.queued;
  const out: LiftAction[] = [];
  // Field staff with only Add still pick their own open lifting up again, as tapping the card always did.
  out.push({ key: "open", label: open && (perms.edit || perms.add) ? "Edit" : "View" });
  // The website refuses to print a cancelled challan.
  if (f.status !== "cancelled") out.push({ key: "print", label: "Print" });
  // A posted challan is taken back for correction with a reason, until a Bird Sale has taken its birds over.
  if (f.status === "posted" && perms.edit && !f.queued && !f.hasSale && f.serverId != null) {
    out.push({ key: "reopen", label: "Reopen" });
  }
  if (open && perms.edit) out.push({ key: "cancel", label: "Cancel" });
  // The server deletes only a draft or a cancelled challan. A lifting the server has never heard
  // of has nothing to refuse it, so the phone may simply throw it away.
  const onlyHere = f.serverId == null && f.waiting && !f.queued && f.status !== "posted";
  const deletable = f.status === "draft" || f.status === "cancelled";
  if (perms.delete && !f.queued && (onlyHere || deletable)) out.push({ key: "delete", label: "Delete" });
  return out;
}
