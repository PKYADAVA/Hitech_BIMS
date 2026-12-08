import { http } from "./client";
import { Envelope } from "./types";

export interface ModuleActions {
  add: boolean;
  edit: boolean;
  delete: boolean;
}

/** Per-screen actions: what may be done inside one hub tile. */
export interface TabActions {
  view: boolean;
  add: boolean;
  edit: boolean;
  delete: boolean;
  /** Attaching a file (a photo). Absent from an older server, which still
   *  refuses the upload itself; treat absent as "ask the server". */
  upload?: boolean;
}

import type { WebScreen } from "@/config/webScreens";

export interface Permissions {
  unrestricted: boolean;
  nav_groups: string[];
  /** Module keys in home-hub order — administrator order where one is set,
   *  registry order otherwise. Never alphabetical. */
  nav_order: string[];
  tabs: string[];
  module_actions: Record<string, ModuleActions>;
  /** tab_code -> the four actions, already narrowed by Mobile Access. */
  tab_actions: Record<string, TabActions>;
  /** Web pages the phone opens in its browser, already narrowed to this user. Absent from an older server. */
  web_screens?: WebScreen[];
  /** Documents this user may send on WhatsApp ("bird_sale", ...). Absent from an older server. */
  whatsapp_modules?: string[];
}

export type ActionKind = keyof ModuleActions;

export async function fetchPermissions(): Promise<Permissions> {
  const resp = await http.get<Envelope<Permissions>>("/auth/permissions");
  return resp.data.data;
}

/**
 * Mobile resource key → backend tab_code, for finer per-tab view gating of hub
 * tiles. Resources without an entry fall back to module-level access (shown
 * whenever the module itself is accessible). Line-item children aren't listed
 * (they render inside a parent, not the hub).
 */
export const RESOURCE_TABS: Record<string, string> = {
  // Broiler
  "broiler-daily-entries": "daily_entry_list",
  "broiler-medicine-vaccine": "medicine_entry_list",
  "broiler-farm-location-capture": "farm_location_capture_list",
  "broiler-farmer-farm-setup-request": "farmer_farm_setup_request_list",
  "broiler-bird-sales": "bird_sale_list",
  "broiler-sale-receipts": "bird_sale_receipt_list",
  "broiler-chicks-placement": "chicks_placement_list",
  "broiler-farms": "branch_farm",
  "broiler-sheds": "broiler_farm_shed",
  "broiler-batches": "broiler_batch",
  "broiler-farmer-groups": "farmer_group",
  "broiler-regions": "region",
  "broiler-branches": "branch_template",
  "broiler-lines": "broiler_line",
  "broiler-supervisors": "supervisor_template",
  "broiler-breeds": "breed",
  "broiler-breed-standards": "breed_standard",
  "broiler-diseases": "broiler_disease",
  "broiler-bird-categories": "bird_category",
  "broiler-feed-phases": "feed_phase_master_list",
  "broiler-growing-charges": "growing_charge",
  "broiler-gc-settlements": "gc_settlement",
  "broiler-gc-payments": "farmer_gc_payment",
  // Hatchery
  "hatchery-egg-purchases": "egg_purchase_list",
  "hatchery-egg-gradings": "egg_grading_list",
  "hatchery-hatch-settings": "hatchery_list",
  "hatchery-tray-settings": "tray_set_list",
  "hatchery-hatch-entries": "hatch_entry_list",
  "hatchery-chick-sales": "chick_sale_list",
  "hatchery-chick-sale-receipts": "chick_sale_receipt_list",
  "hatchery-delivery-challans": "delivery_challan_list",
  "hatchery-expenses": "hatchery_expense_list",
  "hatchery-expense-types": "expense_type_list",
  "hatchery-hatcheries": "hatchery_master_list",
  "hatchery-setters": "setter_list",
  "hatchery-hatchers": "hatcher_list",
  "hatchery-change-requests": "change_requests",
  // Inventory
  "inventory-item-categories": "item_category",
  "inventory-items": "items",
  "inventory-price-list": "item_price_list",
  "inventory-sectors": "sector",
  "inventory-uom": "unit_of_measurement",
  "inventory-warehouses": "warehouse",
  "inventory-stock-transfers": "stock_transfer_list",
  "inventory-transfer-charges": "transfer_charge_list",
  "inventory-medicine-transfers": "medicine_transfer_list",
  "inventory-adjustments": "inventory_adjustment_list",
  "inventory-stock-issues": "stock_issue_list",
  "inventory-stock-receives": "stock_receive_list",
  // Account
  "account-financial-years": "fin_year",
  "account-chart-of-accounts": "coa",
  "account-bank-cash": "bank_cash",
  "account-organization-centres": "organization_centre",
  "account-company-profiles": "company_profile",
  "account-terms": "terms",
  "account-vouchers": "vouchers",
  "account-petty-expenses": "petty_expense_list",
  // Sales
  "sales-invoices": "sales_invoice_list",
  "sales-receipts": "sales_receipt_list",
  "sales-customer-debit-notes": "customer_debit_note_list",
  "sales-customer-credit-notes": "customer_credit_note_list",
  "sales-customers": "customer",
  "sales-customer-groups": "customer_groups",
  "sales-prices": "sales_price_master",
  // Purchase
  "purchase-general-purchases": "general_purchase_list",
  "purchase-chicks-purchases": "chicks_purchase_list",
  "purchase-supplier-payments": "payment_list",
  "purchase-debit-notes": "debit_note_list",
  "purchase-credit-notes": "credit_note_list",
  "purchase-suppliers": "supplier",
  "purchase-vendor-groups": "vendor_groups",
  "purchase-tax-masters": "tax_master",
  // HR
  "hr-supervisor-trips": "supervisor_trip_report",
  "hr-employees": "employee_list",
  "hr-attendance": "employee_attendance",
  "hr-my-attendance": "self_attendance",
  "hr-mark-attendance": "mark_attendance",
  "hr-leaves": "leave_employee",
  "hr-leave-dates": "employee_leave_details",
  "hr-payroll": "payroll",
  "hr-employee-payments": "employee_payment_list",
  "hr-employee-advances": "employee_advance_list",
  "hr-designations": "designation",
  "hr-groups": "employee_group",
  "hr-salary-components": "salary_component",
  // Users
  "user-users": "create_user",
  "user-groups": "user_groups",
  "user-group-permissions": "assign_groups",
  // SMS
  "sms-templates": "sms_templates",
  "sms-messages": "sms_history",
  "sms-settings": "sms_settings",
  "env-hubs": "env_hub_list",
  "env-sensors": "env_sensor_list",
  "env-alerts": "env_alert_list",
  "whatsapp-templates": "whatsapp_templates",
  "whatsapp-messages": "whatsapp_history",
  "alert-rules": "alert_rule_list",
};

/**
 * Report tile key → backend tab code.
 *
 * The hub's report tiles used to render unconditionally: every user saw every
 * report their module allowed, whatever the web matrix said about the report
 * itself. These are view-only, so they are gated on `canTab` rather than given
 * rows in the Mobile Access matrix — a report has no Add/Edit/Delete to tick,
 * and columns that control nothing are the thing that matrix exists to avoid.
 *
 * `mortality-trend` has no web report behind it, so it stays ungated and is
 * deliberately absent rather than pointed at an approximate tab.
 */
export const REPORT_TABS: Record<string, string> = {
  "live-flock": "live_flock_summary_report",
  "batch-summary": "broiler_batch_report",
  "chicks-placement": "chicks_placement_report",
  "day-record": "day_record_report",
  "feed-dispatch": "feed_dispatch_stock_report",
  "lifting": "lifting_report",
  "hatch-performance": "hatchery_report",
  "egg-intake": "egg_purchase_report",
  "incubation": "incubation_report",
  "delivery-challan": "delivery_challan_report",
  "chick-sale": "chick_sale_report",
  "customer-list": "customer_list_report",
  "supplier-list": "supplier_list_report",
  "customer-receipt": "customer_receipt_report",
  "farmer-ledger": "farmer_ledger_report",
  "farmer-reconciliation": "farmer_reconciliation_report",
  "transfer-charges": "transfer_charges_report",
  "petty-expense": "petty_expense_report",
  "petty-cash": "petty_cash_statement",
  "team-attendance": "team_attendance",
  "daily-attendance": "daily_attendance",
  "attendance-register": "hr_attendance_report",
  "leave-register": "hr_leave_report",
  "payroll-register": "hr_payroll_report",
  "employee-master": "hr_employee_report",
};

/** Mobile module key → backend nav group key (SMS lives under "notifications"). */
export const MODULE_NAV: Record<string, string> = {
  broiler: "broiler",
  hatchery: "hatchery",
  layer: "layer",
  sms: "notifications",
  account: "account",
  inventory: "inventory",
  sales: "sales",
  purchase: "purchase",
  hr: "hr",
  user: "user",
};
