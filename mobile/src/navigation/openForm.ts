import { Row } from "@/api/types";
import { editRequestModule } from "@/config/changeRequestModules";
import { isDocumentForm } from "@/config/documents";
import { isEditable, isRecordEditable } from "@/config/forms";
import { ModuleStackParams } from "@/navigation/types";

/** Resources whose create/edit uses a bespoke screen instead of the generic Form. */
const CUSTOM_FORM_SCREEN: Record<string, "BirdSaleForm" | "BirdSaleReceiptForm"> = {
  "broiler-bird-sales": "BirdSaleForm",
  "broiler-sale-receipts": "BirdSaleReceiptForm",
};

/**
 * Resources handled by a bespoke screen that takes the row as `row` rather than
 * the generic `{resourceKey, mode, row}`.
 *
 * Daily Entry uses the Day Record screen for both: creating walks a round of
 * farms, editing opens one saved row on the same layout. Editing has to be the
 * same screen — the flock panel, the breed standards and the mandatory GPS
 * stamp are what make a day's numbers judgeable, and a correction made without
 * them is exactly as unverified as an original made without them.
 */
const ROW_FORM_SCREEN: Record<string,
  "DailyEntryGrid" | "MedicineEntryForm" | "FarmCaptureForm"
  | "SupervisorTripForm" | "BatchForm" | "RearingChargesForm" | "FarmerFarmSetupRequestForm" | "EggPurchaseForm"
  | "GeneralPurchaseForm" | "HatchSettingForm" | "DeliveryChallanForm" | "ChickSaleForm" | "SalesInvoiceForm" | "SalesReceiptForm" | "ChickReceiptForm"
  | "CustomerDebitNoteForm" | "CustomerCreditNoteForm" | "DebitNoteForm" | "CreditNoteForm" | "SupplierPaymentForm" | "EmployeePaymentForm" | "EmployeeAdvanceForm"
  | "SmsTemplateForm" | "WhatsappTemplateForm"> = {
  // The web's template modal: dependent drop-downs, variable buttons and a live preview.
  "sms-templates": "SmsTemplateForm",
  // The same for WhatsApp, with its ordered list of fields.
  "whatsapp-templates": "WhatsappTemplateForm",
  // The shed picker has to know which units are free, and the batch number is
  // minted server-side — neither fits the generic form.
  "broiler-batches": "BatchForm",
  // The web's Add Rearing Charges: figures worked out for a batch, which saving closes.
  "broiler-gc-settlements": "RearingChargesForm",
  "broiler-daily-entries": "DailyEntryGrid",
  // One supervisor, farm, batch and date over several consumption lines.
  "broiler-medicine-vaccine": "MedicineEntryForm",
  // The pin, the pictures and the scans are all taken standing on the farm.
  "broiler-farm-location-capture": "FarmCaptureForm",
  // Photographs, GPS stamps and odometer shots, all taken on the road.
  "hr-supervisor-trips": "SupervisorTripForm",
  // GPS pin, shed rows and KYC scans staged for office approval — none of
  // which the generic form has a shape for.
  "broiler-farmer-farm-setup-request": "FarmerFarmSetupRequestForm",
  // One supplier delivery over several egg-item lines plus freight/TCS, saved
  // in one call — the same document shape as Medicine, with a running Bill
  // Summary the generic form has no layout for.
  "hatchery-egg-purchases": "EggPurchaseForm",
  // One supplier bill over several item lines, each landing on a warehouse or
  // straight onto a farm's flock, plus TDS/bag tracking and reference-document
  // scans — none of which the generic document form has a shape for.
  "purchase-general-purchases": "GeneralPurchaseForm",
  // Header over three independently-repeatable groups — setter rows, hatcher
  // output rows and customer sale rows — plus running Damage%/Hatch%/Unsold
  // Chicks totals the generic form has no shape for.
  "hatchery-hatch-settings": "HatchSettingForm",
  // Four folding sections over item lines, with the customer's balance,
  // addresses and stock beside them, saved as one document.
  "hatchery-delivery-challans": "DeliveryChallanForm",
  // The same shape, plus freight, accounts and the margin summary.
  "hatchery-chick-sales": "ChickSaleForm",
  // The web New Sales Invoice page: details, item lines, terms and the price summary.
  "sales-invoices": "SalesInvoiceForm",
  // One date and location over any number of customer payments, as the web Add Receipt page.
  "sales-receipts": "SalesReceiptForm",
  "hatchery-chick-sale-receipts": "ChickReceiptForm",
  // The web grid: each row a note of its own, with its own date and sector.
  "sales-customer-debit-notes": "CustomerDebitNoteForm",
  "sales-customer-credit-notes": "CustomerCreditNoteForm",
  "purchase-debit-notes": "DebitNoteForm",
  "purchase-credit-notes": "CreditNoteForm",
  // The web Add Payment page: one date and location over any number of supplier payment lines.
  "purchase-supplier-payments": "SupplierPaymentForm",
  "hr-employee-payments": "EmployeePaymentForm",
  "hr-employee-advances": "EmployeeAdvanceForm",
};

/**
 * Bespoke screens that only write new records, so a correction stays on the
 * generic form.
 *
 * The Medicine screen writes a *document* — one header over several
 * consumption lines — which is the right shape for recording a round of doses
 * and the wrong shape for fixing the quantity on one saved line.
 */
const CREATE_ONLY = new Set(["broiler-medicine-vaccine", "broiler-gc-settlements"]);

/**
 * Whether an existing record can be corrected.
 *
 * Same reasoning as hasCreateForm: a bespoke screen that handles edit is
 * invisible to `isRecordEditable`, which only knows the generic and document
 * forms, so the register would offer no Edit at all.
 */
export function hasEditForm(resourceKey: string): boolean {
  if (CREATE_ONLY.has(resourceKey)) return isRecordEditable(resourceKey);
  return resourceKey in ROW_FORM_SCREEN
    || resourceKey in CUSTOM_FORM_SCREEN
    || isRecordEditable(resourceKey);
}

/**
 * Whether a new record can be started for this resource at all.
 *
 * `isEditable` alone answers only for the generic and document forms, so a
 * resource served by a bespoke screen — Farm Location Capture, Medicine
 * Consumption — had its list render with no New button and no way in. The
 * bespoke screens are registered right here, so the question is answered here
 * too rather than by a second list kept in step by hand.
 */
export function hasCreateForm(resourceKey: string): boolean {
  return resourceKey in ROW_FORM_SCREEN
    || resourceKey in CUSTOM_FORM_SCREEN
    || isEditable(resourceKey);
}

/** Anything that can push a screen in the module stack (screen props or header options). */
type Nav = { navigate: (screen: any, params?: any) => void };

/**
 * Navigate to the right create/edit form for a resource: a bespoke screen when
 * one is registered (Bird Sale), the header+items document form for a
 * transaction document (stock moves, etc.), otherwise the generic Form. Keeps
 * the "which form?" decision in one place instead of every call site.
 */
export function openRecordForm(
  navigation: Nav,
  resourceKey: string,
  mode: "create" | "edit",
  row?: Row,
  opts?: { propose?: boolean },
) {
  const propose = opts?.propose || undefined;
  const rowForm = mode === "edit" && CREATE_ONLY.has(resourceKey)
    ? undefined
    : ROW_FORM_SCREEN[resourceKey];
  const custom = CUSTOM_FORM_SCREEN[resourceKey];
  if (rowForm) {
    // Create carries no row; edit carries the one being corrected.
    // Not annotated as one screen's params: this branch covers every
    // ROW_FORM_SCREEN, and only some of them take `propose` — the ones whose
    // module the web offers "Request modification" on. The others never
    // receive it, because canProposeEdit refuses them first.
    const params: { row?: Row; propose?: boolean } | undefined =
      mode === "edit" ? { row, propose } : undefined;
    navigation.navigate(rowForm, params);
  } else if (custom) {
    const params: ModuleStackParams["BirdSaleForm"] = { mode, row, propose };
    navigation.navigate(custom, params);
  } else if (isDocumentForm(resourceKey)) {
    const params: ModuleStackParams["DocumentForm"] = { resourceKey, mode, row, propose };
    navigation.navigate("DocumentForm", params);
  } else {
    const params: ModuleStackParams["Form"] = { resourceKey, mode, row, propose };
    navigation.navigate("Form", params);
  }
}

/**
 * Whether a correction to this resource can be *proposed* from the phone.
 *
 * Two conditions, and both matter. The module has to take edit requests at all
 * (mirroring the web register, see REQUEST_EDIT_MODULES), and there has to be
 * a form to fill in — a proposal is a payload, so a resource with no edit form
 * has nothing to propose and would offer a button that opens nothing.
 */
export function canProposeEdit(resourceKey: string): boolean {
  return editRequestModule(resourceKey) !== undefined && hasEditForm(resourceKey);
}
