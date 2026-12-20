import { Row } from "@/api/types";
import { ChallanDoc } from "@/domain/liftingChallanHtml";
import { statusLabel, Stroke } from "@/domain/lifting";
import { LiftingDraft, supervisorName } from "@/domain/liftingDraft";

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
