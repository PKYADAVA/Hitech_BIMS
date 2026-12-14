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
    | "SendWhatsapp" | "RecordFiles" | "DocumentPrint" | "ChickSaleForm" | "GeneralPurchaseForm"
    | "TransactionHistory" | "SmsSend" | "WhatsappTemplateSend",
  params: {
    row?: Row; ending?: boolean; completing?: boolean; module?: string;
    path?: string; listPath?: string; title?: string; hint?: string;
    action?: "print" | "share"; fromChallan?: number; copy?: boolean;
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
  /** Sending from a message template. */
  send?: boolean;
  /** Print and Share, on the lists that have a printed document. */
  print?: boolean;
  /** Raising a chick sale, for the challan's Convert. */
  convert?: boolean;
  /** Relieving an employee: Edit on the Employee list, which the read-only register itself never offers. */
  relieve?: boolean;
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

/** The register's Print, and its Share as PDF or image. */
function printActions(row: Row, navigate: RowActionNavigate, path: string, number: unknown): RecordAction[] {
  const open = (action: "print" | "share") => () => navigate("DocumentPrint", {
    path: `/${path}/print/${row.id}`, title: String(number ?? "Document"), action,
  });
  return [
    { key: "print", label: "Print", icon: "printer-outline", onPress: open("print") },
    { key: "share", label: "Share", icon: "share-variant-outline", onPress: open("share") },
  ];
}

/** A challan becomes a chick sale once; after that the web shows a lock. */
function convertAction(row: Row, navigate: RowActionNavigate): RecordAction {
  const done = !!row.converted_bill_no;
  return {
    key: "convert",
    label: done ? "Converted" : "Convert",
    icon: done ? "lock-outline" : "file-document-edit-outline",
    disabled: done,
    onPress: () => navigate("ChickSaleForm", { fromChallan: Number(row.id) }),
  };
}

/** A new purchase started from this one — the web's Duplicate. Nothing is saved until it is saved. */
const duplicateAction = (row: Row, navigate: RowActionNavigate): RecordAction => ({
  key: "duplicate",
  label: "Duplicate",
  icon: "content-copy",
  onPress: () => navigate("GeneralPurchaseForm", { row, copy: true }),
});

/** Who added and edited the record, and when — the web list's Transaction History icon. */
const historyAction = (row: Row, navigate: RowActionNavigate, path: string, number: unknown): RecordAction => ({
  key: "history",
  label: "History",
  icon: "history",
  onPress: () => navigate("TransactionHistory", {
    path: `/${path}/${row.id}/history`, title: `History · ${number ?? ""}`,
  }),
});

/** Send the record on WhatsApp; the server says who it would go to. */
const sendAction = (row: Row, navigate: RowActionNavigate, module: string): RecordAction => ({
  key: "whatsapp",
  label: "WhatsApp",
  icon: "whatsapp",
  onPress: () => navigate("SendWhatsapp", { row, module }),
});

/**
 * The order of each web list's Action column, where it is not simply View, Edit,
 * Delete. The phone's View stays first.
 */
const PRINTED = ["view", "print", "share", "upload", "whatsapp", "edit", "convert", "delete"];
const EDIT_FIRST = ["view", "edit", "upload", "whatsapp", "delete"];
const UPLOAD_FIRST = ["view", "upload", "whatsapp", "edit", "delete"];
const ACTION_ORDER: Record<string, string[] | undefined> = {
  "hatchery-delivery-challans": PRINTED,
  "hatchery-chick-sales": PRINTED,
  "broiler-bird-sales": EDIT_FIRST,
  "hatchery-chick-sale-receipts": EDIT_FIRST,
  "broiler-chicks-placement": EDIT_FIRST,
  "purchase-general-purchases": ["view", "edit", "upload", "whatsapp", "duplicate", "delete"],
  "purchase-chicks-purchases": EDIT_FIRST,
  "purchase-supplier-payments": EDIT_FIRST,
  "sales-receipts": EDIT_FIRST,
  "broiler-sale-receipts": UPLOAD_FIRST,
  "broiler-gc-payments": UPLOAD_FIRST,
  "hatchery-egg-purchases": UPLOAD_FIRST,
  "hatchery-egg-gradings": UPLOAD_FIRST,
  "hatchery-tray-settings": UPLOAD_FIRST,
  "hatchery-hatch-entries": UPLOAD_FIRST,
  "purchase-debit-notes": UPLOAD_FIRST,
  "purchase-credit-notes": UPLOAD_FIRST,
  "sales-invoices": UPLOAD_FIRST,
  "sales-customer-debit-notes": UPLOAD_FIRST,
  "sales-customer-credit-notes": UPLOAD_FIRST,
  "inventory-stock-transfers": ["view", "history", "upload", "whatsapp", "edit", "delete"],
  "sms-templates": ["view", "send", "edit", "toggle", "delete"],
  "whatsapp-templates": ["view", "send", "edit", "toggle", "delete"],
  "inventory-medicine-transfers": UPLOAD_FIRST,
  "inventory-adjustments": UPLOAD_FIRST,
  "inventory-stock-issues": UPLOAD_FIRST,
  "inventory-stock-receives": UPLOAD_FIRST,
};

/** A card's actions in its web list's order. */
export function orderActions(resourceKey: string, actions: RecordAction[]): RecordAction[] {
  const order = ACTION_ORDER[resourceKey];
  if (!order) return actions;
  // A request to change stands where the change itself would.
  const at = (a: RecordAction) => {
    const i = order.indexOf(a.key.replace(/^request-/, ""));
    return i < 0 ? order.length : i;
  };
  return [...actions].sort((a, b) => at(a) - at(b));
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

/** Registers that take files the same way: their address and number column. */
const FILE_REGISTERS: Record<string, { path: string; number: string } | undefined> = {
  "inventory-stock-transfers": { path: "inventory/stock-transfers", number: "trnum" },
  "inventory-medicine-transfers": { path: "inventory/medicine-transfers", number: "trnum" },
  "inventory-adjustments": { path: "inventory/adjustments", number: "trnum" },
  "inventory-stock-issues": { path: "inventory/stock-issues", number: "trnum" },
  "inventory-stock-receives": { path: "inventory/stock-receives", number: "trnum" },
  "hatchery-egg-purchases": { path: "hatchery/egg-purchases", number: "transaction_no" },
  "hatchery-egg-gradings": { path: "hatchery/egg-gradings", number: "transaction_no" },
  "hatchery-tray-settings": { path: "hatchery/tray-settings", number: "setting_no" },
  "hatchery-hatch-entries": { path: "hatchery/hatch-entries", number: "transaction_no" },
  "hatchery-delivery-challans": { path: "hatchery/delivery-challans", number: "challan_no" },
  "hatchery-chick-sales": { path: "hatchery/chick-sales", number: "bill_no" },
  "hatchery-chick-sale-receipts": { path: "hatchery/chick-sale-receipts", number: "receipt_no" },
  "purchase-general-purchases": { path: "purchase/general-purchases", number: "purchase_no" },
  "purchase-chicks-purchases": { path: "purchase/chicks-purchases", number: "purchase_no" },
  "purchase-supplier-payments": { path: "purchase/supplier-payments", number: "payment_no" },
  "purchase-debit-notes": { path: "purchase/debit-notes", number: "note_no" },
  "purchase-credit-notes": { path: "purchase/credit-notes", number: "note_no" },
  "sales-invoices": { path: "sales/invoices", number: "invoice_no" },
  "sales-receipts": { path: "sales/receipts", number: "receipt_no" },
  "sales-customer-debit-notes": { path: "sales/customer-debit-notes", number: "note_no" },
  "sales-customer-credit-notes": { path: "sales/customer-credit-notes", number: "note_no" },
};

export function extraRowActions(
  resourceKey: string,
  row: Row,
  navigate: RowActionNavigate,
  perms: RowActionPerms,
  handlers?: {
    clearLocation?: (row: Row) => void; relieve?: (row: Row) => void; toggleActive?: (row: Row) => void;
  },
): RecordAction[] {
  if (resourceKey === "sms-templates" || resourceKey === "whatsapp-templates") {
    // The web list's Send and Pause. A paused template is not sent, so Send greys out.
    const out: RecordAction[] = perms.send ? [{
      key: "send", label: "Send", icon: "send-outline", disabled: !row.is_active,
      onPress: () => navigate(resourceKey === "sms-templates" ? "SmsSend" : "WhatsappTemplateSend", { row }),
    }] : [];
    if (perms.edit && handlers?.toggleActive) {
      out.push({
        key: "toggle", label: row.is_active ? "Pause" : "Activate",
        icon: row.is_active ? "pause" : "play",
        onPress: () => handlers.toggleActive!(row),
      });
    }
    return out;
  }
  if (resourceKey === "hr-employees") {
    // The web list's Relieve: gone once the employee has left.
    return perms.relieve && handlers?.relieve && !row.relieve ? [{
      key: "relieve", label: "Relieve", icon: "account-cancel-outline", danger: true,
      onPress: () => handlers.relieve!(row),
    }] : [];
  }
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
  const register = FILE_REGISTERS[resourceKey];
  if (register) {
    const out: RecordAction[] = perms.print
      ? printActions(row, navigate, register.path, row[register.number]) : [];
    if (perms.add && perms.upload !== false) {
      out.push(filesAction(navigate, {
        path: `/${register.path}/${row.id}/attachments`,
        listPath: `/${register.path}/`,
        title: `Attachments · ${row[register.number] ?? ""}`,
        hint: "Pictures and PDF.",
      }));
    }
    if (perms.whatsapp) out.push(sendAction(row, navigate, perms.whatsapp));
    if (resourceKey === "purchase-general-purchases" && perms.add) {
      out.push(duplicateAction(row, navigate));
    }
    if (resourceKey === "inventory-stock-transfers") {
      out.push(historyAction(row, navigate, register.path, row[register.number]));
    }
    if (resourceKey === "hatchery-delivery-challans" && perms.convert) {
      out.push(convertAction(row, navigate));
    }
    return out;
  }
  if (resourceKey === "broiler-gc-settlements") {
    // The farmer's printed settlement: Print and Share, then the scans filed against it.
    const out: RecordAction[] = perms.print
      ? printActions(row, navigate, "broiler/gc-settlements", row.settlement_code) : [];
    if (perms.add && perms.upload !== false) {
      out.push(filesAction(navigate, {
        path: `/broiler/gc-settlements/${row.id}/attachments`,
        listPath: "/broiler/gc-settlements/",
        title: `Attachments · ${row.settlement_code ?? ""}`,
        hint: "Scans of the farm register. Pictures and PDF.",
      }));
    }
    return out;
  }
  if (resourceKey === "broiler-gc-payments") {
    return perms.add && perms.upload !== false ? [filesAction(navigate, {
      path: `/broiler/gc-payments/${row.id}/attachments`,
      listPath: "/broiler/gc-payments/",
      title: `Payment Proof · ${row.payment_no ?? ""}`,
      hint: "Bank slip, UPI screenshot or scanned cheque. Pictures and PDF.",
    })] : [];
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
