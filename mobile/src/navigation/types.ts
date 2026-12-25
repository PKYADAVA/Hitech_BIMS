import { NavigatorScreenParams } from "@react-navigation/native";

import { Row } from "@/api/types";
import { ModuleKey } from "@/config/catalog";

/** Screens inside a single module's stack (Broiler / Hatchery share this shape). */
export type ModuleStackParams = {
  /** `reports`: the module's own Reports menu alone, from its bottom bar. */
  Hub: { reports?: boolean } | undefined;
  List: { resourceKey: string };
  Detail: { resourceKey: string; row: Row };
  Form: {
    resourceKey: string;
    mode: "create" | "edit";
    row?: Row;
  /**
   * Fill the form to say what the record *should* say, and queue that for
   * approval rather than writing it. Set when the signed-in user has no edit
   * right on the module but the web offers "Request modification" on it.
   */
  propose?: boolean;
    /** Values merged into the payload (e.g. a parent FK for line items). */
    preset?: Record<string, string>;
    /** Return to the previous screen after save/delete instead of the List. */
    onDoneGoBack?: boolean;
  };
  SmsSend: { row: Row };
  /** The web's Transaction Messaging page: documents, a template, SMS or WhatsApp. */
  SmsTransaction: undefined;
  /** The web's SMS History and SMS Settings pages. */
  SmsHistory: undefined;
  SmsSettings: undefined;
  /** Add an SMS template, or edit the one in `row`. */
  SmsTemplateForm: { row?: Row } | undefined;
  /** The web's WhatsApp History, Settings and Conversations pages. */
  WhatsappHistory: undefined;
  WhatsappSettings: undefined;
  WhatsappConversations: undefined;
  /** One number's messages. */
  WhatsappThread: { phone: string; name: string; partyType: string };
  /** Add a WhatsApp template, or edit the one in `row`; and send the one in `row`. */
  WhatsappTemplateForm: { row?: Row } | undefined;
  WhatsappTemplateSend: { row: Row };
  Report: { title: string; path: string };
  /** The same report's full web page, opened in-app — see ReportWebViewScreen. */
  ReportWebView: { title: string; webReportName: string };
  /**
   * The supervisor's own round for today: the visit order, and the check-in
   * and check-out at each farm. This is the driving half; see FarmRouteScreen.
   */
  FarmRoute: undefined;
  /** The Farm Map & Route Planner: laying a round out. */
  FarmPlanner: undefined;
  FarmFinder: undefined;
  /** The rounds that have been saved, and the nine route and visit reports. */
  RouteHistory: undefined;
  RouteReports: undefined;
  VisitAnalytics: undefined;
  ManageAccess: undefined;
  /** The web's Security & Access tabs, and one device opened from the first. */
  SecurityDevices: undefined;
  SecurityDevice: { id: number };
  SecurityRules: undefined;
  SecurityPolicy: undefined;
  /** Bespoke Bird Sale form (sale-type toggle, farm-derived batch/farmer). */
  BirdSaleForm: {
    mode: "create" | "edit"; row?: Row; propose?: boolean;
    /** The invoice a posted Lifting Challan prefills (see LiftingChallan.invoice_prefill). */
    prefill?: Record<string, unknown>;
  };
  /** Ready Bird Lifting: dashboard, register, the three-step lifting, and the success screen. */
  LiftingDashboard: undefined;
  LiftingRegister: { tab?: string } | undefined;
  /** A new lifting (no params), one on this phone (`uuid`), or one only the server holds (`serverRow`). */
  LiftingWizard: { uuid?: string; serverRow?: Row };
  LiftingCompleted: { uuid: string; row?: Row };
  /** Add photo evidence to a lifting that is already filed — adds only. */
  BirdSalePhotos: { row: Row };
  SendWhatsapp: { module: string; row: Row };
  /** Files on one record: what is filed, and add more. */
  RecordFiles: { path: string; listPath: string; title: string; hint: string };
  TransactionHistory: { path: string; title: string };
  /** Bespoke Bird Receipt form (customer/farmer toggle). */
  BirdSaleReceiptForm: { mode: "create" | "edit"; row?: Row; propose?: boolean };
  /**
   * Daily Entry. Without params it is the multi-farm round — several farms,
   * one save (web grid form). With `row` it edits that one saved entry, on the
   * same layout so a correction is judged against the same standards the
   * original was.
   */
  DailyEntryGrid: { row?: Row } | undefined;
  MedicineEntryForm: undefined;
  /**
   * Petty Expenses — the register, read the way a phone is read: the figures
   * first, then the filters that narrow them, then the rows.
   */
  /** The journal register: the figures, the filters, and the rows. */
  VoucherList: undefined;
  /** One voucher, with the lines that make it balance. */
  VoucherDetail: { id: number };
  /** Writing an entry. `id` reopens a draft on the same screen. */
  VoucherForm: { id?: number } | undefined;
  PettyExpenseList: undefined;
  MarkAttendance: undefined;
  MyAttendance: undefined;
  /**
   * The entry screen. `id` opens a saved expense instead of a blank one;
   * `copy` opens the same spend again as a new one.
   */
  PettyExpenseForm: { id?: number; copy?: number } | undefined;
  /**
   * Transfer Charges — the register, read the same way: the figures, the
   * filters, then the rows. Posting and cancelling happen from a row's own
   * menu rather than the entry screen.
   */
  TransferChargeList: undefined;
  /** The entry screen. `id` opens a saved charge instead of a blank one;
   *  it also doubles as the detail view, exactly as Petty Expense's does. */
  TransferChargeForm: { id?: number } | undefined;
  /** Batch Creation. `row` corrects a saved batch; the farm is fixed then. */
  BatchForm: { row?: Row } | undefined;
  RearingChargesForm: { row?: Row } | undefined;
  FarmCaptureForm: { row?: Row; propose?: boolean } | undefined;
  /** Fill only what a capture is still missing — the register's "+". */
  FarmCaptureFill: { row: Row };
  /** `row` reopens a saved request — a draft stays editable, anything past
   *  it (pending/approved/rejected) opens read-only with its review note. */
  FarmerFarmSetupRequestForm: { row?: Row } | undefined;
  /** `ending` opens the trip at the closing evidence it still needs. */
  SupervisorTripForm: { row?: Row; ending?: boolean } | undefined;
  /** `row` corrects a saved egg purchase, loaded fresh (its list row is only
   *  a summary — item_names, not the full item rows this form edits). */
  EggPurchaseForm: { row?: Row; propose?: boolean } | undefined;
  /** `row` corrects a saved delivery challan, loaded fresh with its items. */
  DeliveryChallanForm: { row?: Row; propose?: boolean } | undefined;
  /** `row` corrects a saved sales invoice, loaded fresh with its items. */
  SalesInvoiceForm: { row?: Row; propose?: boolean } | undefined;
  /** `row` corrects one saved receipt; a new one takes any number of payments. */
  SalesReceiptForm: { row?: Row; propose?: boolean } | undefined;
  ChickReceiptForm: { row?: Row; propose?: boolean } | undefined;
  /** Each row is a note of its own on the web grid; `row` corrects one saved note. */
  CustomerDebitNoteForm: { row?: Row; propose?: boolean } | undefined;
  CustomerCreditNoteForm: { row?: Row; propose?: boolean } | undefined;
  DebitNoteForm: { row?: Row; propose?: boolean } | undefined;
  CreditNoteForm: { row?: Row; propose?: boolean } | undefined;
  /** `row` reopens a saved payment with all its lines. */
  SupplierPaymentForm: { row?: Row; propose?: boolean } | undefined;
  EmployeePaymentForm: { row?: Row; propose?: boolean } | undefined;
  EmployeeAdvanceForm: { row?: Row; propose?: boolean } | undefined;
  /** `row` corrects a saved chick sale, loaded fresh with its items;
   *  `fromChallan` starts one from a delivery challan. */
  ChickSaleForm: { row?: Row; propose?: boolean; fromChallan?: number } | undefined;
  /** A document as the ERP prints it; `path` is its print address. */
  /** A saved document fetched from `path`, or a page already built here (`html`), such as an unsaved invoice's preview. */
  DocumentPrint: { path?: string; html?: string; title: string; action: "print" | "share" | "preview" };
  /** `row` corrects a saved general purchase, loaded fresh — same reason as
   *  EggPurchaseForm, plus the destination toggle and TDS/bag fields the
   *  list's summary row doesn't carry. */
  GeneralPurchaseForm: { row?: Row; propose?: boolean; copy?: boolean } | undefined;
  /** `row` corrects a saved hatch setting, loaded fresh — its list row is only
   *  a summary, not the full egg-intake/hatcher-output/sales-line rows this
   *  form edits. `completing` opens the same form with every already-filled
   *  field/row locked read-only — the register's "+", for the pending data
   *  (transfer/hatch date, candling, environment, sales) that lands on a
   *  later visit than the one that set the batch up. */
  HatchSettingForm: { row?: Row; completing?: boolean; propose?: boolean } | undefined;
  /** Transaction document form (header + line items) — inventory/purchase/sales. */
  DocumentForm: { resourceKey: string; mode: "create" | "edit"; row?: Row; propose?: boolean };
};

export type TabParams = {
  Home: undefined;
  Broiler: NavigatorScreenParams<ModuleStackParams>;
  Hatchery: NavigatorScreenParams<ModuleStackParams>;
  Inventory: NavigatorScreenParams<ModuleStackParams>;
  /**
   * Opens the side navigation rather than showing a screen — the tab press is
   * intercepted, so nothing is ever rendered here. It is a tab because that is
   * where a thumb already is, which is what let the header hamburger go.
   */
  Menu: undefined;
};

export type ModuleTab = Extract<keyof TabParams, ModuleKey>;
