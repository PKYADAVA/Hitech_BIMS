import { Row } from "@/api/types";
import { RecordAction } from "@/components/RecordCard";

/**
 * Extra actions a particular resource offers on its register card, beyond the
 * View / Edit / Delete every resource gets.
 *
 * Kept out of ResourceListScreen so the generic list does not accumulate
 * knowledge of individual modules, and out of the catalog so these can reach
 * navigation without dragging it into a config file.
 */

/**
 * Pushes one of the screens these actions use. Narrow on purpose: a `string`
 * here would need a cast at every call site and would let a typo through.
 */
export type RowActionNavigate = (
  screen: "SupervisorTripForm" | "FarmCaptureFill" | "BirdSalePhotos" | "HatchSettingForm"
    | "SendWhatsapp" | "RecordFiles",
  params: {
    row?: Row; ending?: boolean; completing?: boolean; module?: string;
    path?: string; listPath?: string; title?: string; hint?: string;
  },
) => void;

/** What the asker may do here, so each action gates itself the way the ERP
 *  register gates its own button rather than all of them sharing one check. */
export interface RowActionPerms {
  add: boolean;
  edit: boolean;
  delete: boolean;
  /** Attaching files. Left out means no opinion, so older callers still work. */
  upload?: boolean;
  /** The document type, when the record may be sent on WhatsApp. */
  whatsapp?: string;
}

/**
 * Ending a trip opens the trip, rather than closing it where you stand.
 *
 * Ending is not a status flip — it is the moment the closing evidence is
 * recorded: the end photograph with its GPS stamp, and the end odometer that
 * the whole reimbursement is calculated from. Settling the trip straight off
 * the row would close it with neither, and the reading can only be read while
 * standing at the vehicle.
 *
 * Greyed out once settled rather than removed, so the row still shows the
 * action exists and the buttons do not shuffle about between an open trip and
 * a closed one.
 */
function endTripAction(row: Row, navigate: RowActionNavigate): RecordAction {
  const settled = row.status === "Completed";
  return {
    key: "end-trip",
    label: settled ? "Ended" : "End Trip",
    icon: "flag-checkered",
    danger: !settled,
    disabled: settled,
    onPress: () => navigate("SupervisorTripForm", { row, ending: true }),
  };
}

/**
 * Fill in what a capture is still missing — the register's "+".
 *
 * A visit is often recorded in pieces: the pin and the photographs on the
 * farm, the cheque scan when it turns up a week later. Editing the whole
 * capture to add one missing file invites overwriting what is already there,
 * so this only offers the blanks. Gated on *add* rather than edit, as the ERP
 * gates it: filling a blank is adding, not amending.
 */
function fillCaptureAction(row: Row, navigate: RowActionNavigate): RecordAction {
  return {
    key: "fill",
    label: "Fill",
    icon: "plus",
    onPress: () => navigate("FarmCaptureFill", { row }),
  };
}

/**
 * Drop the pin, keeping the visit.
 *
 * A wrong GPS reading is the thing that needs undoing; the pictures taken on
 * that visit are still good. Greyed when there is no location to clear, so the
 * row keeps its shape and the button says why it is idle.
 */
function clearLocationAction(row: Row, onClear: () => void): RecordAction {
  const pinned = row.latitude != null && row.longitude != null;
  return {
    key: "clear-location",
    label: pinned ? "Clear Pin" : "No Pin",
    icon: "eraser-variant",
    disabled: !pinned,
    onPress: onClear,
  };
}

/**
 * Attach the photographs a lifting was raised without.
 *
 * The evidence is often later than the sale: the weighbridge slip is handed
 * over after the truck has gone, and a sale raised at the desk from a slip
 * brought back has no pictures at all. Editing the sale to add one means
 * re-submitting a record that is already right — and re-submitting a lifting
 * is how a quantity gets changed by accident — so the upload stands on its own
 * and only ever adds.
 */
function uploadPhotosAction(row: Row, navigate: RowActionNavigate): RecordAction {
  return {
    key: "upload",
    label: "Upload",
    icon: "cloud-upload-outline",
    onPress: () => navigate("BirdSalePhotos", { row }),
  };
}

/**
 * Fill in the pending sections — transfer/hatch date, candling and hatch
 * output, environmental log, sales — without touching what's already saved.
 *
 * The register's "+", same rule as fillCaptureAction: a batch is set on Day
 * 1 with only its identity and egg intake known, and candling/hatch/sales
 * data lands 18-21 days later from a different visit. Opening the full Edit
 * form for that risks overwriting the Day 1 figures by mistake; this opens
 * the same form with everything already filled locked read-only, matching
 * the web register's own Complete Data modal. Gated on add, not edit — the
 * same "filling a blank is adding" rule fillCaptureAction uses above.
 */
function completeHatchAction(row: Row, navigate: RowActionNavigate): RecordAction {
  return {
    key: "complete",
    label: "Complete",
    icon: "plus",
    onPress: () => navigate("HatchSettingForm", { row, completing: true }),
  };
}

/**
 * The register's WhatsApp button. Only a customer's document has somebody to
 * send it to; a farmer's shows the button greyed, as the web register offers
 * none.
 */
function customerWhatsappAction(row: Row, navigate: RowActionNavigate, module: string): RecordAction {
  return {
    key: "whatsapp",
    label: "WhatsApp",
    icon: "whatsapp",
    disabled: row.sale_type !== "customer",
    onPress: () => navigate("SendWhatsapp", { row, module }),
  };
}

/** Papers added to a record already filed, on the screen that lists and takes them. */
function filesAction(
  navigate: RowActionNavigate,
  where: { path: string; listPath: string; title: string; hint: string },
): RecordAction {
  return {
    key: "upload",
    label: "Upload",
    icon: "cloud-upload-outline",
    onPress: () => navigate("RecordFiles", where),
  };
}

export function extraRowActions(
  resourceKey: string,
  row: Row,
  navigate: RowActionNavigate,
  perms: RowActionPerms,
  handlers?: { clearLocation?: (row: Row) => void },
): RecordAction[] {
  if (resourceKey === "hr-supervisor-trips") {
    return perms.edit || perms.add ? [endTripAction(row, navigate)] : [];
  }
  if (resourceKey === "broiler-bird-sales") {
    // Gated on add, not edit — see uploadPhotosAction above: this only ever
    // adds evidence to a filed sale, the same "filling a blank is adding"
    // rule fillCaptureAction uses below. A user with no edit right on Bird
    // Sale can still have add, and could not see this action at all before.
    // And on Upload: the server refuses every photo from someone without it,
    // so the action would only lead to a screen that fails.
    const out = perms.add && perms.upload !== false ? [uploadPhotosAction(row, navigate)] : [];
    if (perms.whatsapp) out.push(customerWhatsappAction(row, navigate, perms.whatsapp));
    return out;
  }
  if (resourceKey === "broiler-sale-receipts") {
    const out = perms.add && perms.upload !== false ? [filesAction(navigate, {
      path: `/broiler/bird-sale-receipts/${row.id}/attachments`,
      listPath: "/broiler/bird-sale-receipts/",
      title: `Payment Proof · ${row.receipt_no ?? ""}`,
      hint: "Bank slip, UPI screenshot or scanned cheque. Pictures and PDF.",
    })] : [];
    if (perms.whatsapp) out.push(customerWhatsappAction(row, navigate, perms.whatsapp));
    return out;
  }
  if (resourceKey === "broiler-daily-entries") {
    return perms.add && perms.upload !== false ? [filesAction(navigate, {
      path: `/broiler/daily-entries/${row.id}/attachments`,
      listPath: "/broiler/daily-entries/",
      title: `Attachments · ${row.entry_no ?? ""}`,
      hint: "Photo or document for this day. Pictures and PDF.",
    })] : [];
  }
  if (resourceKey === "broiler-medicine-vaccine") {
    return perms.add && perms.upload !== false ? [filesAction(navigate, {
      path: `/broiler/medicine-vaccine-entries/${row.id}/attachments`,
      listPath: "/broiler/medicine-vaccine-entries/",
      title: `Attachments · ${row.entry_no ?? ""}`,
      hint: "Medicine bill, label or photo. Pictures and PDF.",
    })] : [];
  }
  if (resourceKey === "broiler-chicks-placement") {
    return perms.add && perms.upload !== false ? [filesAction(navigate, {
      path: `/broiler/chicks-placement/${row.id}/attachments`,
      listPath: "/inventory/stock-transfers/?to_location_type=farm&item_family=chicks",
      title: `Attachments · ${row.trnum ?? ""}`,
      hint: "Delivery challan, hatchery slip or photo. Pictures and PDF.",
    })] : [];
  }
  if (resourceKey === "broiler-farm-location-capture") {
    const out: RecordAction[] = [];
    if (perms.add) out.push(fillCaptureAction(row, navigate));
    if (perms.edit && handlers?.clearLocation) {
      out.push(clearLocationAction(row, () => handlers.clearLocation!(row)));
    }
    return out;
  }
  if (resourceKey === "broiler-farmer-farm-setup-request") {
    // Same eraser as the location capture register above, but only while the
    // request is still a Draft — once submitted, the pin is part of what a
    // reviewer is approving, same rule the web register enforces server-side.
    const out: RecordAction[] = [];
    if (row.status === "draft" && perms.edit && handlers?.clearLocation) {
      out.push(clearLocationAction(row, () => handlers.clearLocation!(row)));
    }
    if (perms.add && perms.upload !== false) {
      out.push(filesAction(navigate, {
        path: `/broiler/farmer-farm-setup-requests/${row.id}/attachments`,
        listPath: "/broiler/farmer-farm-setup-requests/",
        title: `Attachments · ${row.request_no ?? ""}`,
        hint: "Any paper or photo for this request. Pictures and PDF.",
      }));
    }
    return out;
  }
  if (resourceKey === "hatchery-hatch-settings") {
    return perms.add ? [completeHatchAction(row, navigate)] : [];
  }
  return [];
}
