import { Row } from "@/api/types";
import { formatDate, formatMoney, formatNumber, isEmpty } from "@/utils/format";
import type { CardView } from "./catalog";

/**
 * The hatchery registers: each card carries the web list's columns that were
 * filled in, under the web's headings.
 */

const text = (value: unknown) => (isEmpty(value) ? "" : String(value));
const date = (value: unknown) => (isEmpty(value) ? "" : formatDate(value));
const count = (value: unknown) => (isEmpty(value) ? "" : formatNumber(value));
const money = (value: unknown) => (isEmpty(value) ? "" : formatMoney(value));

function card(
  r: Row,
  title: string,
  on: unknown,
  headline: { value: string; caption: string },
  fields: [label: string, value: string][],
): CardView {
  const files = (Array.isArray(r.files) ? r.files : []) as { url?: string; label?: string }[];
  return {
    title,
    subtitle: date(on) || undefined,
    trailing: headline.value === "" ? undefined : headline,
    fields: fields.filter(([, value]) => value !== "").map(([label, value]) => ({ label, value })),
    pictures: files.filter((f) => f.url).map((f) => ({ url: String(f.url), label: f.label || "Attachment" })),
  };
}

export const eggPurchaseCard = (r: Row) =>
  card(r, text(r.transaction_no) || `Purchase #${r.id}`, r.date,
    { value: money(r.net_amount), caption: "Amount" }, [
      ["DC.No.", text(r.dc_no)],
      ["Supplier", text(r.supplier_label)],
      ["Item", text(r.item_names)],
      ["Quantity", count(r.net_quantity)],
      ["Price", money(r.net_rate)],
      ["Farm/Warehouse", text(r.warehouse_label)],
    ]);

export const eggGradingCard = (r: Row) =>
  card(r, text(r.transaction_no) || `Grading #${r.id}`, r.date,
    { value: count(r.quantity), caption: "Quantity" }, [
      ["Item", text(r.item_code)],
      ["Hatch Egg", text(r.hatch_egg_summary)],
      ["Sector", text(r.storage_location_label)],
    ]);

export const traySettingCard = (r: Row) =>
  card(r, text(r.setting_no) || `Tray #${r.id}`, r.setting_date,
    { value: count(r.total_eggs_set), caption: "Egg Set" }, [
      ["Hatchery", text(r.hatchery_name)],
      ["Hatch Date", date(r.hatch_date)],
      ["Supplier", text(r.supplier_names)],
      ["Grading No", text(r.grading_no)],
      ["Total Eggs", count(r.total_eggs)],
      ["Expected Chicks", count(r.total_expected_chicks)],
      ["Loaded Time", text(r.setting_time).slice(0, 5)],
      ["Loaded by", text(r.loaded_by)],
    ]);

export const hatchEntryCard = (r: Row) =>
  card(r, text(r.transaction_no) || `Hatch #${r.id}`, r.shown_hatch_date,
    { value: money(r.net_amount), caption: "Amount" }, [
      ["Setting Date", date(r.setting_date)],
      ["TSE No", text(r.tray_setting)],
      ["Hatchery", text(r.hatchery_name)],
      ["Setting No", text(r.setting_no)],
      ["Nof Egg Set", count(r.eggs_total)],
      ["Saleable Chicks", count(r.chicks_total)],
    ]);

export const deliveryChallanCard = (r: Row) =>
  card(r, text(r.challan_no) || `Challan #${r.id}`, r.date,
    { value: money(r.total_amount), caption: "Amount" }, [
      ["Customer", text(r.customer_label)],
      ["Balance", text(r.balance)],
      ["Vehicle", text(r.vehicle_no)],
      ["Quantity", count(r.total_quantity)],
    ]);

export const chickSaleCard = (r: Row) =>
  card(r, text(r.bill_no) || `Bill #${r.id}`, r.date,
    { value: money(r.final_amount), caption: "Amount" }, [
      ["Customer", text(r.customer_label)],
      ["Balance", text(r.balance)],
      ["DC No", text(r.dc_no)],
      ["Item", text(r.item_names)],
      ["Sale Qty", count(r.total_sale_qty)],
      ["Billed Qty", count(r.total_net_qty)],
      ["Free Qty", count(r.total_free_qty)],
      ["Price", money(r.avg_amount)],
      ["Farm/Warehouse", text(r.warehouse_label)],
    ]);

export const chickReceiptCard = (r: Row) =>
  card(r, text(r.receipt_no) || `Receipt #${r.id}`, r.date,
    { value: money(r.amount), caption: "Amount" }, [
      ["Customer", text(r.customer_label)],
      ["Balance", text(r.balance)],
      ["Mode", text(r.mode)],
      ["Method", text(r.receipt_account_label)],
      ["Reference", text(r.reference_no)],
    ]);
