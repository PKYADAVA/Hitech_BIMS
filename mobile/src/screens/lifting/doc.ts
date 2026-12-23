import { onlineManager } from "@tanstack/react-query";

import { fetchChallanSheet, isGoneOnServer } from "@/api/lifting";
import { Row } from "@/api/types";
import { challanHtml, ChallanDoc } from "@/domain/liftingChallanHtml";
import { statusLabel, Stroke } from "@/domain/lifting";
import { hasPendingWork, LiftingDraft, supervisorName } from "@/domain/liftingDraft";

/**
 * The sheet to print or share for a lifting.
 *
 * With a signal and a challan the server holds, it is the server's own page — the one the website
 * prints — so the paper is the same wherever it comes from. The phone draws its own copy of the form
 * only when it has to: no signal, the server cannot be reached, or the phone holds work the server has
 * not been given (its copy would be out of date). A challan the website has deleted is reported, not
 * quietly printed from the phone.
 */
export async function challanSheet(draft: LiftingDraft | null, posted?: Row | null, serverId?: number | null): Promise<string> {
  const id = serverId ?? (posted?.id != null ? Number(posted.id) : draft?.serverId ?? null);
  const phoneIsAhead = !!draft && (draft.queued || hasPendingWork(draft));
  if (id && !phoneIsAhead && onlineManager.isOnline()) {
    try {
      return await fetchChallanSheet(id);
    } catch (e) {
      if (isGoneOnServer(e)) throw e;
      // Any other trouble: fall through to the phone's own copy.
    }
  }
  if (!draft) throw new Error("This lifting is no longer on this phone.");
  return challanHtml(docFromDraft(draft, posted));
}

/** The printable challan from what the phone holds, with the server's figures where it has them. */
export function docFromDraft(d: LiftingDraft, posted?: Row | null): ChallanDoc {
  const num = (v: unknown) => (v == null || v === "" ? null : Number(v));
  return {
    challanNo: String(posted?.challan_no ?? d.challanNo ?? "Pending sync"),
    status: statusLabel(String(posted?.status ?? (d.queued ? "pending_confirmation" : d.status))),
    date: d.header.date,
    farm: d.labels.farm, batch: d.labels.batch, shed: d.labels.shed, farmer: d.labels.farmer,
    buyer: d.header.saleType === "customer" ? d.labels.customer : "Farmer (buy-back)",
    vehicle: d.header.vehicle, driver: d.header.driver, supervisor: supervisorName(d),
    weighments: d.weighments,
    liftStart: d.liftStart, liftEnd: d.liftEnd, vehicleOut: d.vehicleOut,
    supervisorSignature: d.supervisorSignature as Stroke[] | null,
    buyerSignature: d.buyerSignature as Stroke[] | null,
    remarks: d.remarks,
    birdsBefore: num(posted?.birds_before),
    birdsAfter: num(posted?.birds_after),
  };
}
