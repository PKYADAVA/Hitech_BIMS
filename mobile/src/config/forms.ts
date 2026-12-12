/**
 * Form schemas for create/edit — the write-side companion to the read-side
 * `catalog.ts`. Each CRUD resource lists its editable fields; the generic
 * FormScreen renders them by type and POSTs/PATCHes through `resources.ts`.
 *
 * `select` fields load their options from a master endpoint (`optionsPath`) and
 * build each option's label from `optionLabelKeys` — the same reference data
 * now exposed for FK pickers (broiler masters, hatchery masters, and the shared
 * items/warehouses/customers/suppliers/accounts endpoints).
 */
import { http } from "@/api/client";
// Re-exported so the screens that already import them from here keep working;
// they live in api/lookups so config/documents can use them without a cycle.
export { farmBatches, stockTransferItem, stockTransferStock } from "@/api/lookups";
import { Envelope } from "@/api/types";
import { isDocumentForm } from "@/config/documents";
import { composeAddress, parseComposedAddress } from "@/domain/shippingAddress";
import { Advice, adviseDailyEntry, DailyEntryLookup } from "@/domain/dailyEntry";

/** What the Daily Entry form's advisories are computed from. */
interface DailyEntryContext {
  lookup: DailyEntryLookup;
  /** Opening feed stock keyed by slot ("feed_1" / "feed_2"). */
  opening: Record<string, string>;
}

export type FieldType =
  | "text"
  | "textarea"
  | "number"
  | "decimal"
  | "date"
  /** HH:MM, 24-hour. */
  | "time"
  | "boolean"
  | "select"
  /** Several choices; the value is their ids joined by commas. */
  | "multiselect"
  /** An address typed in a pop-up, kept as the one line the web composes. */
  | "address"
  /** A party's delivery addresses (see components/AddressControls). */
  | "addresses"
  /** Camera / gallery capture; the value is a local file URI or a stored URL. */
  | "photo"
  /** One-tap GPS stamp; writes the pair of lat/long fields named in `geoFields`. */
  | "geo";

export interface FormField {
  /** What the empty choice of a select is called — "All" on a report filter. */
  clearLabel?: string;
  name: string;
  label: string;
  type: FieldType;
  /**
   * "app_label.Model.field" of a field the web binds to an admin-defined pick list. When the server
   * says the binding is a pick list this field is drawn as a drop-down of those choices; otherwise
   * it stays as declared. See config/picklists.ts.
   */
  binding?: string;
  /** Value a NEW record starts with (the model's own default). Edits keep the saved value. */
  defaultValue?: string;
  required?: boolean;
  optionsPath?: string;
  optionLabelKeys?: string[];
  /**
   * Options supplied by the caller instead of fetched from `optionsPath`.
   * For choices the server cannot express as a list endpoint — a farm's open
   * batches, or farms narrowed to one supervisor, which the list API has no
   * field filter for.
   */
  options?: { value: string; label: string; disabled?: boolean }[];
  /**
   * Replaces the default "Select <label>" prompt on an empty `select`.
   *
   * For a field whose options depend on an earlier one: an empty Farm picker
   * is not "no farms", it is "pick a supervisor first", and saying so is the
   * difference between a form that guides and one that looks broken.
   */
  placeholder?: string;
  /** Computed/derived — rendered but not editable (value comes from `compute`). */
  readOnly?: boolean;
  /**
   * What this figure means, borrowed from the summary panels above the row so
   * a field and the number it feeds are the same colour: mortality reads
   * danger, culls read info, a balance reads success until it goes short.
   * Purely presentational — nothing validates on it.
   */
  tone?: "danger" | "info" | "success" | "warning";
  /**
   * Shown, greyed, and not yet openable — a `select` waiting on an earlier
   * answer. Distinct from `readOnly`, which means "this is never yours to
   * set": Shed / Unit becomes pickable the moment a farm is chosen, and its
   * placeholder says so.
   */
  disabled?: boolean;
  /** Display-only helper (e.g. a running total) — shown but never sent to the API. */
  transient?: boolean;
  /** Not drawn at all: a value the form works out from other boxes and sends. */
  hidden?: boolean;
  /** For `geo`: the [latitude, longitude] field names this control fills. */
  geoFields?: [string, string];
  /**
   * For `photo`: render as a narrow tile rather than a full-width button, so
   * several shots fit side by side. Daily Entry carries three (mortality,
   * culls, feed) and stacking them would push the fields they evidence off
   * the screen.
   *
   * Camera only — the tile has no gallery route, because these shots are
   * evidence of what was in the shed today.
   */
  compact?: boolean;
  /** A date or select drawn as a short box with its label inside, for a filter grid. */
  filter?: boolean;
  /**
   * Lay consecutive fields sharing this key out on one row, as columns.
   *
   * The ERP shows Medicine/Vaccine, Unit, Qty and Stock as four columns of one
   * line, and reading them together is the point: what you are giving, in what
   * unit, how much, and how much is left. Stacked, the quantity and the stock
   * it has to fit within end up screens apart.
   */
  group?: string;
  /** For "addresses": where a saved record's own are kept, and what names the record there. */
  listPath?: string;
  ownerParam?: string;
}

export interface FormSchema {
  fields: FormField[];
  /**
   * Client-side derivation, mirroring the web forms' calc functions: given the
   * current input values, return the derived values for `readOnly` fields
   * (amounts, totals, derived quantities). Re-runs on every keystroke.
   */
  compute?: (values: Record<string, string>) => Record<string, string>;
  /** Starting values for boxes with no field on the record, worked out from a saved row (an address split into its parts). */
  seed?: (row: Record<string, unknown>) => Record<string, string>;
  /**
   * Async auto-fill: when the `on` field changes, derive related values and
   * merge them into the form (e.g. Farm → active Batch + Age), exactly like the
   * web forms' lookup handlers. Receives the new value and the current form
   * values (so it can avoid clobbering fields the user already set).
   */
  autofill?: AutoFill | AutoFill[];
  /**
   * Server context behind a form's advisory hints, reloaded whenever one of
   * `on` changes. Separate from `autofill` because it doesn't write any field —
   * it's reference data the form reasons about (breed standards, feed phase,
   * bird counts), and it must survive the user editing the fields it advises on.
   */
  context?: {
    on: string[];
    load: (values: Record<string, string>) => Promise<unknown>;
  };
  /**
   * Turns that context plus the current values into hints. Advisory only —
   * `FormScreen` surfaces them and asks for confirmation, never blocks a save.
   */
  advise?: (ctx: unknown, values: Record<string, string>) => Advice;
}

/**
 * One async derivation. `on` may name several fields: Available Stock depends
 * on farm, item and date together, so it has to re-run whenever any of them
 * moves — a single trigger would leave it stale and quietly wrong.
 */
interface AutoFill {
  on: string | string[];
  run: (value: string, values: Record<string, string>) => Promise<Record<string, string>>;
}

interface FarmLookup {
  batch: number | null;
  batch_name: string;
  age_days: number;
  next_date: string;
}

/** Item → its consumption unit (the ERP form's auto-filled Unit column). */
const medicineUnitLookup = async (itemId: string): Promise<string> =>
  itemId
    ? (await http.get<Envelope<{ unit: string }>>("/broiler/medicine-item-lookup",
        { params: { item: itemId } })).data.data.unit
    : "";

/** Farm + item + date → opening stock (the ERP's Stock column, server-owned). */
const medicineStockLookup = async (
  values: Record<string, string>
): Promise<string> => {
  const { farm, item, date } = values;
  if (!farm || !item || !date) return "";
  const resp = await http.get<Envelope<{ stock: string }>>(
    "/broiler/medicine-stock-lookup", { params: { farm, item, date } });
  return resp.data.data.stock;
};

/** Farm → active batch, age, and next entry date (shared by daily/medicine entry). */
const farmLookup = async (farmId: string): Promise<FarmLookup> =>
  (await http.get<Envelope<FarmLookup>>("/broiler/farm-lookup", { params: { farm: farmId } }))
    .data.data;

/**
 * Everything the Daily Entry form advises on: the above plus the feed phase for
 * the age, breed-standard feed/weight, live birds and feed to date. A separate
 * (heavier) endpoint from `farm-lookup`, which Bird Sale and Medicine Entry
 * share and have no use for this.
 *
 * The date matters: age, phase and bird count are all resolved as of the day
 * the row will be saved with, so backfilled entries are advised correctly.
 */
export const dailyEntryLookup = async (
  farmId: string,
  date?: string,
  /** Which flock, when the farm is running more than one. Left out, the server
   *  answers for the batch it picks itself — and the age, phase and standards
   *  that come back would then describe the other flock. */
  batchId?: string
): Promise<DailyEntryLookup> =>
  (await http.get<Envelope<DailyEntryLookup>>("/broiler/daily-entry-lookup", {
    params: {
      farm: farmId,
      ...(date ? { date } : {}),
      ...(batchId ? { batch: batchId } : {}),
    },
  })).data.data;

/** Opening feed stock for a farm+item on a date — the running-stock preview. */
export const dailyEntryStock = async (
  farmId: string,
  itemId: string,
  date: string
): Promise<string> =>
  (await http.get<Envelope<{ stock: string }>>("/broiler/daily-entry-stock", {
    params: { farm: farmId, item: itemId, date },
  })).data.data.stock;

/** A transfer row's item: its UOM and the price effective on the row's date. */
interface TraySettingLookup {
  setting_date: string | null;
  hatch_date: string | null;
  eggs_total: string;
  egg_rate: string;
  eggs_amount: string;
  eggs_set: string;
}

/** Tray setting → its dates + source purchase figures (Hatch Entry form). */
const traySettingLookup = async (id: string): Promise<TraySettingLookup> =>
  (await http.get<Envelope<TraySettingLookup>>("/hatchery/tray-setting-lookup", {
    params: { tray_setting: id },
  })).data.data;

/** Add `days` to an ISO date string (YYYY-MM-DD); "" if the date is unparseable. */
const addDays = (iso: string, days: number): string => {
  const p = iso.split("-").map(Number);
  if (p.length !== 3 || p.some(isNaN)) return "";
  const d = new Date(Date.UTC(p[0], p[1] - 1, p[2]));
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
};

/** Parse a form string to a number (blank/garbage → 0), for `compute`. */
const toNum = (s?: string): number => Number(s) || 0;
/** Mark a field as computed/read-only. */
const ro = (f: FormField): FormField => ({ ...f, readOnly: true });
/** A display-only computed field (shown, never persisted). */
const calc = (name: string, label: string): FormField => ({
  name, label, type: "decimal", readOnly: true, transient: true,
});

/* Concise field builders. */
const text = (name: string, label: string, required = false): FormField => ({ name, label, type: "text", required });
const area = (name: string, label: string, required = false): FormField => ({ name, label, type: "textarea", required });
const num = (name: string, label: string, required = false): FormField => ({ name, label, type: "number", required });
const dec = (name: string, label: string, required = false): FormField => ({ name, label, type: "decimal", required });
const date = (name: string, label: string, required = false): FormField => ({ name, label, type: "date", required });
/** Camera / gallery capture. */
const photo = (name: string, label: string): FormField => ({ name, label, type: "photo" });
/** GPS stamp writing a [latitude, longitude] pair; holds no value of its own. */
const geo = (name: string, label: string, fields: [string, string]): FormField => ({
  name, label, type: "geo", transient: true, geoFields: fields,
});
const bool = (name: string, label: string): FormField => ({ name, label, type: "boolean" });
const sel = (
  name: string,
  label: string,
  optionsPath: string,
  optionLabelKeys: string[],
  required = false
): FormField => ({ name, label, type: "select", optionsPath, optionLabelKeys, required });

/** A fixed set of choices ([value, label] pairs). */
const pick = (
  name: string,
  label: string,
  choices: [string, string][],
  required = false
): FormField => ({
  name, label, type: "select", required,
  options: choices.map(([value, text]) => ({ value, label: text })),
});
/** Mark a field as one the web binds to an admin-defined pick list ("app.Model.field"). */
const bind = (f: FormField, binding: string): FormField => ({ ...f, binding });

/** The states and union territories the web Hatchery master offers. */
const HATCHERY_STATES = ["Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh", "Goa", "Gujarat", "Haryana", "Himachal Pradesh", "Jharkhand", "Karnataka", "Kerala", "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya", "Mizoram", "Nagaland", "Odisha", "Punjab", "Rajasthan", "Sikkim", "Tamil Nadu", "Telangana", "Tripura", "Uttar Pradesh", "Uttarakhand", "West Bengal", "Andaman and Nicobar Islands", "Chandigarh", "Dadra and Nagar Haveli and Daman and Diu", "Delhi", "Jammu and Kashmir", "Ladakh", "Lakshadweep", "Puducherry"];

/**
 * The web's shipping address modal: Street, State, Pincode, City, Contact Person,
 * Mobile and the default tick. The address is saved as one line, so the boxes are
 * helpers and the line is worked out from them; a saved address is split back.
 */
const ADDRESS_FIELDS: FormField[] = [
  { ...area("address_street", "Street Address", true), transient: true },
  { ...pick("address_state", "State", HATCHERY_STATES.map((x): [string, string] => [x, x])), transient: true, group: "state" },
  { ...text("address_pincode", "Pincode"), transient: true, group: "state" },
  { ...text("address_city", "City"), transient: true },
  { ...text("address", "Address"), hidden: true },
  text("contact_person", "Contact Person"),
  text("mobile", "Mobile"),
  bool("is_default", "Set as default shipping address"),
];
const addressCompute = (v: Record<string, string>) => ({
  address: composeAddress(v.address_street ?? "", v.address_city ?? "", v.address_state ?? "", v.address_pincode ?? ""),
});
const addressSeed = (row: Record<string, unknown>) => {
  const p = parseComposedAddress(String(row.address ?? ""), HATCHERY_STATES);
  return { address_street: p.street, address_city: p.city, address_state: p.state, address_pincode: p.pincode };
};

/** Puts a field on the same line as the others given the same name. */
const beside = (group: string, f: FormField): FormField => ({ ...f, group });
const STATE_OPTIONS = HATCHERY_STATES.map((x) => ({ value: x, label: x }));

// Reusable picker sources.
const SUPERVISOR = (r = false) => sel("supervisor", "Supervisor", "/broiler/supervisors/", ["name"], r);
const FARM = (r = false) => sel("farm", "Farm", "/broiler/farms/", ["farm_name", "farm_code"], r);
const BATCH = (r = false) => sel("batch", "Batch", "/broiler/batches/", ["batch_name", "lot_no"], r);
const FARMER = (r = false) => sel("farmer", "Farmer", "/broiler/farmers/", ["farmer_name"], r);
const ITEM = (name: string, label: string, r = false) => sel(name, label, "/items/", ["description", "item_code"], r);
/** A Daily Entry's Feed columns take feed, not the whole Item master — which
 *  offered Day Old Chicks as something to feed a flock. */
const FEED_ITEM = (name: string, label: string) =>
  sel(name, label, "/broiler/feed-items", ["description", "item_code"]);
const CUSTOMER = (r = false) => sel("customer", "Customer", "/customers/", ["name", "code"], r);
const SUPPLIER = (r = false) => sel("supplier", "Supplier", "/suppliers/", ["name", "code"], r);
const WAREHOUSE = (name: string, label: string, r = false) =>
  sel(name, label, "/warehouses/", ["name", "code"], r);
const ACCOUNT = (name: string, label: string, r = false) =>
  sel(name, label, "/accounts/", ["description", "code"], r);
const REGION = (r = false) => sel("region", "Region", "/broiler/regions/", ["code", "description"], r);
const BRANCH = (r = false) => sel("branch", "Branch", "/broiler/branches/", ["branch_name", "code"], r);
const BREED = (r = false) => sel("breed", "Breed", "/broiler/breeds/", ["code", "description"], r);
const FARMER_GROUP = (r = false) =>
  sel("farmer_group", "Farmer Group", "/broiler/farmer-groups/", ["code", "description"], r);
const HATCHERY = (r = false) => sel("hatchery", "Hatchery", "/hatchery/hatcheries/", ["hatchery_name"], r);
// The models default to active, so a new record starts switched on (the web does the same).
const active = (): FormField => ({ ...bool("is_active", "Active"), defaultValue: "true" });

export const FORMS: Record<string, FormSchema> = {
  /* ------------------------------- Broiler ------------------------------ */
  "broiler-daily-entries": {
    fields: [
      // Derived, not typed: the day after this farm's last entry, filled by
      // the autofill below. The web form does not let this be picked either —
      // a hand-typed day is how entries land on the wrong date or repeat one.
      { ...date("date", "Date", true), readOnly: true },
      SUPERVISOR(true),
      FARM(true),
      BATCH(true),
      num("age_days", "Age (days)"),
      num("mortality", "Mortality"),
      num("culls", "Culls"),
      FEED_ITEM("feed_1", "Feed 1"),
      dec("feed_1_qty", "Feed 1 Qty"),
      FEED_ITEM("feed_2", "Feed 2"),
      dec("feed_2_qty", "Feed 2 Qty"),
      dec("avg_weight_gms", "Avg Weight (g)"),
      text("diseases", "Disease"),
      text("disease_remarks", "Disease Remarks"),
      text("remarks", "Remarks"),
      // Field capture — the model reserves these for the mobile app; the web
      // form has no equivalent. All optional: a refused camera/GPS prompt must
      // still leave the entry saveable.
      photo("mort_image", "Mortality Photo"),
      photo("cull_image", "Culls Photo"),
      photo("feed_image", "Feed Photo"),
      geo("entry_location", "Geo Positioning", ["entry_latitude", "entry_longitude"]),
    ],
    // Farm → active batch, age, and next entry date (web daily_entry_farm_lookup).
    autofill: {
      on: "farm",
      run: async (farmId): Promise<Record<string, string>> => {
        if (!farmId) return { batch: "", age_days: "" };
        const d = await farmLookup(farmId);
        return {
          batch: d.batch != null ? String(d.batch) : "",
          age_days: String(d.age_days ?? ""),
          date: d.next_date,
        };
      },
    },
    // Reloaded on farm/date, because the breed standard, feed phase and
    // live-bird count are all resolved as of the entry date — backfilling a
    // week-old row must advise on that day, not today — and on either feed,
    // whose opening stock is per farm+item.
    context: {
      on: ["farm", "date", "feed_1", "feed_2"],
      load: async (values): Promise<DailyEntryContext | null> => {
        if (!values.farm) return null;
        const lookup = await dailyEntryLookup(values.farm, values.date);
        const date = values.date || lookup.next_date;
        // Opening balances are independent per slot; a missing one just drops
        // that line rather than failing the whole advisory load.
        const opening: Record<string, string> = {};
        await Promise.all(
          (["feed_1", "feed_2"] as const).map(async (slot) => {
            if (!values[slot]) return;
            try {
              opening[slot] = await dailyEntryStock(values.farm, values[slot], date);
            } catch {
              /* leave it out */
            }
          })
        );
        return { lookup, opening };
      },
    },
    advise: (ctx, values) => {
      const c = ctx as DailyEntryContext | null;
      return adviseDailyEntry(c?.lookup ?? null, values, c?.opening, undefined, values.date || undefined);
    },
  },
  /**
   * A vehicle is registered once and picked on every trip afterwards, so this
   * is a short form deliberately: the number, what the driver calls it, and
   * whether it is the usual one.
   */
  "hr-vehicles": {
    fields: [
      // Whose vehicle. A driver leaves it alone — the server fills in their
      // own — but a back-office login maps to no employee and has to say.
      {
        name: "employee", label: "Employee (leave blank if it is yours)",
        type: "select", optionsPath: "/hr/employees/",
        optionLabelKeys: ["full_name", "employee_id"],
      },
      {
        name: "vehicle_type", label: "Vehicle Type", type: "select", required: true,
        options: [
          { value: "Two Wheeler", label: "Two Wheeler" },
          { value: "Four Wheeler", label: "Four Wheeler" },
          { value: "Public Transport", label: "Public Transport" },
          { value: "Other", label: "Other" },
        ],
      },
      { ...text("registration", "Registration"), required: true },
      text("nickname", "Nickname (optional)"),
      { name: "is_default", label: "My usual vehicle", type: "boolean" },
      { name: "is_retired", label: "Sold or off the road", type: "boolean" },
    ],
  },
  "broiler-medicine-vaccine": {
    // Ordered and paired as on the ERP form: who, then where and when, then
    // what was given, then the note. Supervisor leads because it is the one
    // field that governs the whole entry rather than describing it.
    fields: [
      SUPERVISOR(true),
      // Where: farm and its batch, read together.
      { ...FARM(true), group: "where" },
      { ...BATCH(true), group: "where" },
      // When: the age the farm implies, beside the date it applies to.
      { ...num("age_days", "Age (days)"), readOnly: true, group: "when" },
      { ...date("date", "Date", true), group: "when" },
      // The item picker takes the full width: at phone width, four controls on
      // one line crushed it to "Selec..." and wrapped its label. The three that
      // follow are short — a unit, a number, a read-only balance — and read as
      // the ERP's row without squeezing the one control that needs room.
      ITEM("item", "Medicine / Vaccine", true),
      { ...text("unit", "Unit"), readOnly: true, group: "consumption" },
      { ...dec("qty", "Quantity"), group: "consumption" },
      { ...text("stock", "Available Stock"), readOnly: true, group: "consumption" },
      text("remarks", "Remarks"),
    ],
    autofill: [
      // Farm → active batch + age (web medicine_entry_farm_lookup).
      {
        on: "farm",
        run: async (farmId) => {
          if (!farmId) return { batch: "", age_days: "" };
          const d = await farmLookup(farmId);
          return {
            batch: d.batch != null ? String(d.batch) : "",
            age_days: String(d.age_days ?? ""),
          };
        },
      },
      // Item → Unit.
      { on: "item", run: async (itemId) => ({ unit: await medicineUnitLookup(itemId) }) },
      // Farm, item or date → Stock. All three feed the answer, so all three
      // re-read it; the balance is the server's, never computed here.
      {
        on: ["farm", "item", "date"],
        run: async (_v, values) => ({ stock: await medicineStockLookup(values) }),
      },
    ],
  },
  "broiler-bird-sales": {
    fields: [
      date("date", "Date", true),
      text("doc_no", "Doc No."),
      text("sale_type", "Sale Type"),
      CUSTOMER(),
      FARMER(),
      FARM(true),
      BATCH(),
      num("birds", "Birds"),
      dec("net_weight", "Net Weight"),
      dec("avg_weight", "Avg Weight"),
      dec("rate", "Rate"),
      dec("amount", "Amount"),
      text("vehicle", "Vehicle"),
      text("driver", "Driver"),
      text("remarks", "Remarks"),
    ],
  },
  "broiler-sale-receipts": {
    // Mirrors the web Receipt form (customer receipt): Location + Customer, no
    // sale-type field. sale_type defaults to "customer" server-side.
    fields: [
      date("date", "Date", true),
      sel("location", "Location", "/warehouses/", ["name", "code"], true),
      sel("customer", "Customer", "/customers/", ["name", "code"], true),
      text("mode", "Mode"),
      sel("receipt_account", "Receipt Account", "/accounts/", ["description", "code"], true),
      dec("amount", "Amount", true),
      text("reference_no", "Reference No."),
      text("remarks", "Remarks"),
    ],
  },

  /* ------------------------------ Hatchery ------------------------------ */
  "hatchery-egg-purchases": {
    fields: [
      date("date", "Date", true),
      SUPPLIER(true),
      WAREHOUSE("warehouse", "Warehouse", true),
      text("dc_no", "DC No."),
      text("vehicle", "Vehicle"),
      text("driver", "Driver"),
      bind(pick("freight_type", "Freight Type", [["Include", "Include"], ["Exclude", "Exclude"]]), "hatchery.EggPurchase.freight_type"),
      ACCOUNT("freight_account", "Freight Account"),
      bind(text("payment_mode", "Payment Status"), "hatchery.EggPurchase.payment_mode"),
      ACCOUNT("pay_account", "Payment Account"),
      dec("freight_amount", "Freight Amount"),
      bool("tcs_applicable", "TCS applicable"),
      dec("tcs_percent", "TCS %"),
      area("remarks", "Remarks"),
    ],
  },
  "hatchery-hatch-entries": {
    fields: [
      ro(text("transaction_no", "Transaction No.")),
      sel("tray_setting", "Tray Setting", "/hatchery/tray-settings/", ["setting_no"], true),
      date("hatch_date", "Hatch Date", true),
      dec("eggs_total", "Eggs Total"),
      dec("egg_rate", "Egg Rate"),
      dec("chicks_total", "Chicks Total"),
      dec("chick_rate", "Chick Rate"),
      dec("net_amount", "Net Amount"),
      area("remarks", "Remarks"),
    ],
    // Tray Setting → hatch date + source purchase eggs/rate (web applySetting()).
    autofill: {
      on: "tray_setting",
      run: async (id) => {
        if (!id) return { hatch_date: "", eggs_total: "", egg_rate: "" };
        const d = await traySettingLookup(id);
        return {
          hatch_date: d.hatch_date ?? "",
          eggs_total: d.eggs_total ?? "",
          egg_rate: d.egg_rate ?? "",
        };
      },
    },
  },
  "hatchery-chick-sales": {
    fields: [
      date("date", "Date", true),
      ro(text("bill_no", "Bill No.")),
      CUSTOMER(true),
      sel("delivery_challan", "Delivery Challan", "/hatchery/delivery-challans/", ["challan_no"]),
      WAREHOUSE("warehouse", "Warehouse", true),
      area("shipping_address", "Shipping Address"),
      text("vehicle", "Vehicle"),
      text("driver", "Driver"),
      bind(pick("freight_type", "Freight Type", [["Paid by Customer", "Paid by Customer"], ["Include in Bill", "Include in Bill"]]), "hatchery.ChickSale.freight_type"),
      ACCOUNT("freight_account", "Freight Account"),
      bind(text("payment_mode", "Payment"), "hatchery.ChickSale.payment_mode"),
      ACCOUNT("pay_account", "Pay Account"),
      dec("freight_amount", "Freight Amount"),
      dec("final_amount", "Final Amount"),
      area("terms", "Terms"),
      area("remarks", "Remarks"),
    ],
  },
  "hatchery-delivery-challans": {
    fields: [
      date("date", "Date", true),
      CUSTOMER(true),
      WAREHOUSE("warehouse", "Stock Point"),
      text("place_of_supply", "Place of Supply"),
      area("shipping_address", "Shipping Address"),
      bind(text("transport_mode", "Transport Mode"), "hatchery.DeliveryChallan.transport_mode"),
      text("transporter_name", "Transporter Name"),
      text("transport_document_no", "Transport Document No."),
      date("transport_document_date", "Transport Document Date"),
      text("vehicle_no", "Vehicle No."),
      text("driver_name", "Driver Name"),
      text("driver_mobile", "Driver Mobile"),
      text("eway_bill_no", "E-way Bill No."),
      date("eway_bill_date", "E-Way Bill Date"),
      dec("overall_discount", "Overall Discount"),
      bool("print_price_details", "Print price and amount details"),
      area("terms", "Terms"),
    ],
  },
  "hatchery-expenses": {
    fields: [
      date("date", "Date", true),
      sel("hatchery", "Hatchery", "/hatchery/hatcheries/", ["hatchery_name"], true),
      text("stage", "Stage"),
      sel("expense_type", "Expense Type", "/hatchery/expense-types/", ["name"], true),
      dec("amount", "Amount", true),
    ],
  },

  /* ---------------------- Hatchery line items --------------------------- */
  // Parent FK (egg_purchase / sale / challan) is injected via the form `preset`.
  "hatchery-egg-purchase-items": {
    fields: [
      ITEM("item", "Item", true),
      dec("sent_qty", "Sent Qty"),
      dec("rcv_qty", "Received Qty"),
      dec("free_qty", "Free Qty"),
      dec("no_of_boxes", "No. of Boxes"),
      dec("rate", "Rate"),
      dec("discount_percent", "Discount %"),
      dec("discount_amount", "Discount Amount"),
      ro(dec("amount", "Amount")),
      ro(dec("total_amount", "Total Amount")),
    ],
    // Mirrors egg_purchase_form.js calcRow: amount = rate × (received|sent),
    // less percentage and flat discount.
    compute: (v) => {
      const basis = toNum(v.rcv_qty) || toNum(v.sent_qty);
      const amount = toNum(v.rate) * basis;
      const total = amount - (amount * toNum(v.discount_percent)) / 100 - toNum(v.discount_amount);
      return { amount: amount.toFixed(2), total_amount: total.toFixed(2) };
    },
  },
  "hatchery-chick-sale-items": {
    fields: [
      ITEM("item", "Item", true),
      text("farm", "Farm"),
      dec("total_qty", "Total Qty"),
      dec("mortality", "Mortality"),
      dec("culls", "Culls"),
      ro(dec("sale_qty", "Sale Qty")),
      dec("free_qty", "Free Qty"),
      ro(dec("net_qty", "Net Qty")),
      dec("sale_rate", "Sale Rate"),
      dec("discount_percent", "Discount %"),
      dec("discount_amount", "Discount Amount"),
      pick("discount_basis", "Discount ₹ is", [["line", "On the line"], ["unit", "Per unit"]]),
      dec("tax_percent", "GST %"),
      ro(dec("amount", "Amount")),
    ],
    // ChickSaleItem.save(): Discount % is free chicks on top of what is billed;
    // the flat discount comes off first, then GST goes on what is left.
    compute: (v) => {
      const saleQty = Math.max(0, Math.round(toNum(v.total_qty) - toNum(v.mortality) - toNum(v.culls)));
      const percent = toNum(v.discount_percent);
      const net = percent ? Math.round(saleQty / (1 + percent / 100)) : Math.max(0, saleQty - toNum(v.free_qty));
      const flat = toNum(v.discount_amount) * (v.discount_basis === "unit" ? net : 1);
      const amount = (net * toNum(v.sale_rate) - flat) * (1 + toNum(v.tax_percent) / 100);
      return {
        sale_qty: String(saleQty),
        net_qty: String(net),
        ...(percent ? { free_qty: String(saleQty - net) } : {}),
        amount: amount.toFixed(2),
      };
    },
  },
  "hatchery-delivery-challan-items": {
    fields: [
      ITEM("item", "Item", true),
      dec("packing_size", "Packing Size"),
      dec("units", "Units"),
      dec("quantity", "Quantity"),
      text("unit", "Unit"),
      dec("price", "Price"),
      dec("discount_percent", "Discount %"),
      dec("discount_amount", "Discount Amount"),
      pick("discount_basis", "Discount ₹ is", [["line", "On the line"], ["unit", "Per unit"]]),
      dec("tax_percent", "Tax %"),
      ro(dec("amount", "Amount")),
    ],
    // Mirrors DeliveryChallanItem: both discounts come off, then tax goes on.
    compute: (v) => {
      const quantity = toNum(v.quantity);
      const flat = toNum(v.discount_amount) * (v.discount_basis === "unit" ? quantity : 1);
      const taxable = Math.max(
        quantity * toNum(v.price) * (1 - toNum(v.discount_percent) / 100) - flat, 0);
      const amount = taxable * (1 + toNum(v.tax_percent) / 100);
      return { amount: amount.toFixed(2) };
    },
  },

  /* ------------------------- Broiler master data ------------------------ */
  "broiler-regions": { fields: [ro(text("code", "Code")), text("description", "Description", true), active()] },
  "broiler-branches": {
    fields: [ro(text("code", "Code")), text("branch_name", "Branch Name", true), REGION(true), text("prefix", "Prefix", true), active()],
  },
  "broiler-lines": {
    fields: [ro(text("code", "Code")), text("description", "Description", true), REGION(true), BRANCH(true), active()],
  },
  "broiler-supervisors": {
    fields: [BRANCH(true),
      sel("employee", "Supervisor (Employee)", "/hr/employees/?relieve=false", ["full_name"]),
      // Filled from the employee when one is chosen, as on the website.
      text("name", "Name"), text("phone_no", "Phone"), text("email", "Email"), area("address", "Address")],
  },
  "broiler-farmer-groups": {
    fields: [
      ro(text("code", "Code")),
      text("description", "Description", true),
      ACCOUNT("pay_account", "Payable Account", true),
      ACCOUNT("advance_account", "Advance Account", true),
      active(),
    ],
  },
  "broiler-farmers": {
    fields: [
      text("farmer_name", "Farmer Name", true),
      text("mobile_no", "Mobile"),
      text("mobile_2", "Mobile No 2"),
      text("phone_no", "Phone"),
      FARMER_GROUP(),
      pick("status", "Status", [["active", "Active"], ["inactive", "Inactive"]]),
      photo("farmer_photo", "Farmer Photo"),
      text("national_id", "National ID"),
      text("pan_no", "PAN"),
      photo("pan_upload", "PAN Upload"),
      text("aadhar_no", "Aadhar"),
      photo("aadhar_upload_front", "Aadhar Front"),
      photo("aadhar_upload_back", "Aadhar Back"),
      text("usc", "USC"),
      text("service_no", "Service No."),
      dec("tds_percent", "TDS %"),
      text("account_holder_name", "A/C Holder"),
      text("acc_no", "Account No."),
      text("ifsc_code", "IFSC"),
      text("bank_name", "Bank"),
      text("bank_branch", "Bank Branch"),
      area("address", "Address"),
    ],
  },
  "broiler-farms": {
    fields: [
      ro(text("farm_code", "Farm Code")),
      text("farm_name", "Farm Name", true),
      BRANCH(true),
      SUPERVISOR(true),
      sel("farmer", "Farmer", "/broiler/farmers/", ["farmer_name"], true),
      text("region", "Region", true),
      text("line", "Line", true),
      num("farm_capacity", "Capacity"),
      text("farm_sqft", "Farm Sq.ft"),
      text("farm_type", "Farm Type"),
      text("state", "State"),
      text("district", "District"),
      text("area", "Area"),
      text("farm_pincode", "Pincode"),
      area("farm_address", "Address"),
      geo("farm_geo", "Farm Geo Positioning", ["farm_latitude", "farm_longitude"]),
      bool("location_verified", "Location verified"),
      pick("visit_priority", "Visit Priority", [["normal", "Normal"], ["high", "High"], ["critical", "Critical"]]),
      date("agreement_start_date", "Agreement Start Date"),
      date("agreement_end_date", "Agreement End Date"),
      num("agreement_months", "Agreement Months"),
      photo("agreement_copy", "Agreement Copy"),
      photo("other_documents", "Other Documents"),
      photo("farm_picture", "Farm Picture"),
      text("cheque_1_no", "Security Cheque 1"),
      photo("cheque_1_file", "Security Cheque 1 Image"),
      text("cheque_2_no", "Security Cheque 2"),
      photo("cheque_2_file", "Security Cheque 2 Image"),
      text("cheque_3_no", "Security Cheque 3"),
      photo("cheque_3_file", "Security Cheque 3 Image"),
      text("cheque_4_no", "Security Cheque 4"),
      photo("cheque_4_file", "Security Cheque 4 Image"),
      area("remarks", "Remarks"),
    ],
  },
  // A customer's delivery address, added from the customer's detail (which supplies the
  // customer). The label is made from the address, as the web page does.
  "sales-shipping-addresses": {
    fields: ADDRESS_FIELDS,
    compute: addressCompute,
    seed: addressSeed,
  },
  // A supplier's dispatch address, added from the supplier's detail (which supplies the supplier).
  "purchase-shipping-addresses": {
    fields: ADDRESS_FIELDS,
    compute: addressCompute,
    seed: addressSeed,
  },
  "broiler-sheds": {
    fields: [
      sel("farm", "Farm", "/broiler/farms/", ["farm_name", "farm_code"], true),
      ro(text("shed_code", "Shed Code")),
      text("shed_name", "Shed Name"),
      text("shed_type", "Shed Type"),
      text("shed_no", "Shed No."),
      ro(num("unit_no", "Unit No.")),
      dec("length", "Length"),
      dec("width", "Width"),
      ro(text("sq_feet", "Sq Feet")),
      num("capacity", "Capacity"),
      active(),
    ],
    // Sq Feet = length × width (web broiler_farm_shed calcSqFeet).
    compute: (v) => {
      const area = toNum(v.length) * toNum(v.width);
      return { sq_feet: area ? (Number.isInteger(area) ? String(area) : area.toFixed(2)) : "" };
    },
  },
  // Batch Creation is a bespoke screen (BatchFormScreen) — it needs the farm's
  // sheds with the occupied ones greyed out, which no generic field can do.
  //
  // The generic form that used to be here had drifted a long way from the ERP:
  // no Shed at all, though the model and the desktop form both carry one; a
  // *typed* Batch No., which the ERP mints on save and never accepts from a
  // form; and Start Date, End Date and Closed, none of which the ERP's form
  // has — `is_closed` is set by a growing-charge settlement, so a phone ticking
  // it would close a flock without settling it.
  "broiler-breeds": { fields: [ro(text("code", "Code")), text("description", "Description", true), sel("bird_category", "Bird Category", "/broiler/bird-categories/", ["name"]), active()] },
  "broiler-breed-standards": {
    fields: [
      ro(text("code", "Code")),
      BREED(true),
      num("age", "Age (days)", true),
      dec("body_weight", "Body Weight"),
      dec("feed_intake", "Feed Intake"),
      dec("avg_daily_gain", "Avg Daily Gain"),
      dec("fcr", "FCR"),
      dec("cum_feed", "Cum. Feed"),
      active(),
    ],
  },
  "broiler-diseases": {
    fields: [
      text("disease_code", "Disease Code", true),
      text("disease_name", "Disease Name", true),
      area("symptoms", "Symptoms", true),
      area("diagnosis", "Diagnosis", true),
      photo("image", "Image"),
    ],
  },
  "broiler-bird-categories": {
    fields: [text("name", "Category Name", true), active()],
  },
  "broiler-feed-phases": {
    fields: [
      text("program", "Program", true),
      sel("bird_category", "Bird Category", "/broiler/bird-categories/", ["name"]),
      BREED(),
      date("effective_from", "Effective From"),
      date("effective_to", "Effective To"),
      pick("status", "Status", [["active", "Active"], ["inactive", "Inactive"]]),
      area("description", "Description"),
    ],
  },
  "broiler-feed-phase-lines": {
    fields: [
      num("from_age", "From Age (days)", true),
      num("to_age", "To Age (days) — blank means & above"),
      { ...FEED_ITEM("feed_item", "Feed Item"), required: true },
      sel("category", "Category", "/inventory/item-categories/", ["code", "name"]),
      text("phase_code", "Phase Code"),
      dec("max_feed_qty", "Max Feed Qty"),
      num("priority", "Priority"),
      pick("status", "Status", [["active", "Active"], ["inactive", "Inactive"]]),
    ],
  },
  "hr-salary-components": {
    fields: [
      ro(text("code", "Code")),
      text("name", "Name", true),
      { ...pick("component_type", "Type", [["Earning", "Earning"], ["Deduction", "Deduction"]], true), defaultValue: "Earning" },
      { ...pick("calculation", "Calculation", [["Fixed", "Fixed Amount"], ["Percent of Basic", "Percent of Basic"]], true), defaultValue: "Fixed" },
      active(),
    ],
  },
  "broiler-growing-charges": {
    fields: [
      ro(text("scheme_code", "Scheme Code")),
      text("schema_name", "Scheme Name", true),
      REGION(true),
      BRANCH(),
      date("from_date", "From Date", true),
      date("to_date", "To Date", true),
      dec("chick_cost", "Chick Cost"),
      dec("feed_cost", "Feed Cost"),
      dec("medicine_cost", "Medicine Cost"),
      dec("farmer_admin_cost", "Farmer Admin Cost"),
      dec("management_admin_cost", "Mgmt Admin Cost"),
      dec("standard_fcr", "Standard FCR"),
      dec("standard_mortality", "Standard Mortality"),
      active(),
    ],
  },

  /* ------------------------ Hatchery master data ------------------------ */
  "hatchery-hatcheries": {
    fields: [
      text("hatchery_name", "Hatchery", true),
      pick("operation_type", "Operation Type", [["own", "Own"], ["contract", "Contract"], ["lease", "Lease"]], true),
      text("owner_name", "Owner Name"),
      text("contact", "Contact"),
      text("email", "Email Id"),
      pick("state", "State", HATCHERY_STATES.map((x): [string, string] => [x, x])),
      num("agreement_months", "Agreement Months"),
      photo("document", "Upload Document"),
      active(),
    ],
  },
  "hatchery-setters": {
    fields: [HATCHERY(true), text("setter_no", "Setter No.", true), num("capacity", "Capacity", true), active()],
  },
  "hatchery-hatchers": {
    fields: [HATCHERY(true), text("hatcher_no", "Hatcher No.", true), num("capacity", "Capacity", true), active()],
  },
  "hatchery-expense-types": { fields: [text("name", "Expense Type", true), active()] },

  /* --------------------------- SMS module ------------------------------- */
  "sms-templates": {
    fields: [
      text("key", "Key", true),
      text("name", "Name", true),
      { name: "body", label: "Message Body", type: "textarea", required: true },
      text("module", "Module", true),
      text("transaction", "Transaction"),
      text("category", "Category"),
      text("sms_type", "SMS Type"),
      text("sender_id", "Sender ID"),
      text("dlt_template_id", "DLT Template ID"),
      text("description", "Description"),
      active(),
    ],
  },
  "sms-settings": {
    fields: [
      bool("enabled", "Enabled"),
      bool("mock", "Mock mode (no real SMS)"),
      text("sender_id", "Sender ID"),
      text("entity_id", "Entity ID"),
      text("api_key", "API Key (leave blank to keep)"),
      text("default_country_code", "Default Country Code"),
    ],
  },

  /* -------------------------- Account masters --------------------------- */
  "account-financial-years": {
    fields: [
      date("start_date", "Start Date", true),
      date("end_date", "End Date", true),
      { ...active(), label: "Active Financial Year" },
    ],
  },
  "account-terms": {
    // The web's modal: Type, For (Supplier / Customer) and Condition, all required.
    fields: [
      text("type", "Type", true),
      { ...pick("party_type", "For", [["Supplier", "Supplier"], ["Customer", "Customer"]], true), defaultValue: "Customer" },
      area("condition", "Condition", true),
    ],
  },

  /* ------------------------- Inventory masters -------------------------- */
  "inventory-item-categories": { fields: [text("name", "Name", true)] },
  "inventory-uom": {
    fields: [text("name", "Name", true), text("symbol", "Symbol")],
  },
  "inventory-sectors": { fields: [text("name", "Name", true)] },
  "inventory-warehouses": {
    fields: [
      text("name", "Name", true),
      sel("sector", "Sector", "/inventory/sectors/", ["name"]),
      area("address", "Address"),
      text("location", "Location"),
      sel("company", "Company", "/account/company-profiles/", ["name"]),
    ],
  },
  "inventory-price-list": {
    fields: [
      // Active items only: an inactive item is not offered on a new entry.
      sel("item", "Item", "/inventory/items/?is_active=true", ["description", "item_code"], true),
      dec("price", "Price", true),
      date("effective_date", "Effective Date", true),
    ],
  },

  /* ------------------------------- Sales -------------------------------- */
  "sales-customer-groups": {
    fields: [
      text("code", "Code", true),
      text("description", "Description"),
      text("currency", "Currency"),
      ACCOUNT("control_account", "Control Account"),
      ACCOUNT("advance_account", "Advance Account"),
    ],
  },
  // The web Add Customer page's fields, labels, order and starting values, the short ones two to a
  // line. Phone is left off as the web leaves it off: it only mirrors the mobile number.
  "sales-customers": {
    fields: [
      beside("name", { ...ro(text("code", "Code")), placeholder: "Given on save" }),
      beside("name", text("name", "Name", true)),
      beside("mobile", text("mobile", "SMS/WhatsApp No", true)),
      beside("mobile", text("mobile_2", "Mobile No 2")),
      text("email", "Email"),
      beside("ids", text("pan_tin", "PAN")),
      beside("ids", text("aadhar", "Aadhar")),
      beside("party", bind(text("contact_type", "Party Type", true), "sales.Customer.contact_type")),
      beside("party", bind(text("party_category", "Party Category", true), "sales.Customer.party_category")),
      beside("group", sel("customer_group", "Customer Group", "/sales/customer-groups/", ["code", "description"])),
      beside("group", text("gstin", "GSTIN")),
      beside("place", bind(text("state", "State of Supply"), "sales.Customer.state")),
      beside("place", text("place", "Place")),
      { name: "address", label: "Billing Address", type: "address", required: true, options: STATE_OPTIONS },
      { name: "shipping_addresses_json", label: "Shipping Address", type: "addresses", options: STATE_OPTIONS,
        listPath: "/sales/shipping-addresses/", ownerParam: "customer" },
      beside("opening", dec("opening_balance", "Opening Balance")),
      beside("opening", pick("to_pay_to_receive", "To Pay / To Receive", [["To Pay", "To Pay"], ["To Receive", "To Receive"]])),
      beside("ason", { ...date("as_on_date", "As on Date"), defaultValue: "today" }),
      beside("ason", text("note", "Remarks")),
      beside("credit", num("credit_period", "Credit Period")),
      beside("credit", { ...dec("credit_limit", "Credit Limit"), defaultValue: "0" }),
      beside("country", { ...text("country", "Country"), defaultValue: "India" }),
      beside("country", { ...text("currency", "Currency"), defaultValue: "INR" }),
      beside("bank", text("account_no", "Account No")),
      beside("bank", text("ifsc_code", "IFSC Code")),
      area("bank_details", "Bank Details"),
      area("terms", "Terms"),
      beside("agreement", { ...date("agreement_start_date", "Agreement Start Date"), defaultValue: "today" }),
      beside("agreement", num("agreement_months", "Agreement Months")),
      beside("files", photo("agreement_copy", "Agreement Copy")),
      beside("files", photo("other_documents", "Other Documents")),
    ],
  },
  "sales-prices": {
    fields: [
      sel("item_category", "Item Category", "/inventory/item-categories/", ["code", "name"]),
      ITEM("item", "Item"),
      dec("price", "Price", true),
    ],
  },

  /* ------------------------------ Purchase ------------------------------ */
  "purchase-vendor-groups": {
    fields: [
      text("code", "Code", true),
      text("description", "Description"),
      text("currency", "Currency"),
      ACCOUNT("control_account", "Control Account"),
      ACCOUNT("prepayment_account", "Prepayment Account"),
    ],
  },
  // The web Add Supplier page's fields, labels, order and starting values, the short ones two to a line.
  "purchase-suppliers": {
    fields: [
      beside("name", { ...ro(text("code", "Code")), placeholder: "Given on save" }),
      beside("name", text("name", "Name", true)),
      beside("mobile", text("mobile", "SMS/WhatsApp No", true)),
      beside("mobile", text("mobile_2", "Mobile No 2")),
      text("email", "Email"),
      beside("ids", text("pan", "PAN")),
      beside("ids", text("aadhar", "Aadhar")),
      beside("party", bind(text("contact_type", "Party Type", true), "purchase.Supplier.contact_type")),
      beside("party", bind(text("party_category", "Party Category", true), "purchase.Supplier.party_category")),
      beside("group", bind(text("supplier_group", "Supplier Group"), "purchase.Supplier.supplier_group")),
      beside("group", text("gstin", "GSTIN")),
      beside("place", bind(text("state", "State of Supply"), "purchase.Supplier.state")),
      beside("place", text("place", "Place")),
      { name: "address", label: "Billing Address", type: "address", required: true, options: STATE_OPTIONS },
      { name: "shipping_addresses_json", label: "Shipping Address", type: "addresses", options: STATE_OPTIONS,
        listPath: "/purchase/shipping-addresses/", ownerParam: "supplier" },
      beside("opening", dec("opening_balance", "Opening Balance")),
      beside("opening", pick("to_pay_to_receive", "To Pay / To Receive", [["To Pay", "To Pay"], ["To Receive", "To Receive"]])),
      beside("ason", { ...date("as_on_date", "As on Date"), defaultValue: "today" }),
      beside("ason", text("note", "Remarks")),
      beside("credit", num("credit_term", "Credit Period")),
      beside("credit", { ...dec("credit_limit", "Credit Limit"), defaultValue: "0" }),
      beside("country", { ...text("country", "Country"), defaultValue: "India" }),
      beside("country", { ...text("currency", "Currency"), defaultValue: "INR" }),
      beside("bank", text("account_no", "Account No")),
      beside("bank", text("ifsc_code", "IFSC Code")),
      area("bank_details", "Bank Details"),
      area("terms", "Terms"),
      beside("agreement", { ...date("agreement_start_date", "Agreement Start Date"), defaultValue: "today" }),
      beside("agreement", num("agreement_months", "Agreement Months")),
      beside("files", photo("agreement_copy", "Agreement Copy")),
      beside("files", photo("other_documents", "Other Documents")),
    ],
  },
  "purchase-tax-masters": {
    fields: [
      text("tax_code", "Tax Code", true),
      text("description", "Description"),
      dec("tax_percentage", "Tax %"),
      text("rule", "Rule"),
      text("coa", "COA"),
    ],
  },
  "purchase-debit-notes": {
    fields: [
      ro(text("note_no", "Note No.")),
      date("date", "Date", true),
      SUPPLIER(true),
      text("against_bill", "Against Bill"),
      dec("amount", "Amount", true),
      ACCOUNT("account", "Account"),
      WAREHOUSE("sector", "Sector"),
      text("remarks", "Remarks"),
    ],
  },
  "purchase-credit-notes": {
    fields: [
      ro(text("note_no", "Note No.")),
      date("date", "Date", true),
      SUPPLIER(true),
      text("against_bill", "Against Bill"),
      dec("amount", "Amount", true),
      ACCOUNT("account", "Account"),
      WAREHOUSE("sector", "Sector"),
      text("remarks", "Remarks"),
    ],
  },

  /* -------------------------------- HR ---------------------------------- */
  "hr-designations": {
    fields: [
      ro(text("code", "Code")),
      text("title", "Title", true),
      text("description", "Description"),
      dec("base_salary", "Base Salary"),
    ],
  },
  // The web's Add/Edit Employee, in its order: personal, official, documents, then money.
  "hr-employees": {
    fields: [
      pick("title", "Title", [["Mr.", "Mr."], ["Ms.", "Ms."], ["Dr.", "Dr."]]),
      text("full_name", "Full Name", true),
      text("father_name", "Father Name"),
      pick("marital_status", "Marital Status", [["Married", "Married"], ["Single", "Single"], ["Divorced", "Divorced"]]),
      pick("gender", "Gender", [["Male", "Male"], ["Female", "Female"]]),
      date("date_of_birth", "Date of Birth"),
      sel("designation", "Designation", "/hr/designations/", ["title"]),
      dec("salary", "Salary"),
      text("qualification", "Qualification"),
      text("country", "Country"),
      num("personal_contact", "Personal Contact"),
      WAREHOUSE("warehouse", "Warehouse", true),
      sel("group", "Group", "/hr/groups/", ["name"]),
      sel("department", "Department", "/hr/departments/", ["name"]),
      sel("shift", "Shift", "/hr/shifts/", ["name"]),
      pick("salary_type", "Salary Type", [["Monthly", "Monthly"], ["Hourly", "Hourly"]]),
      sel("user", "User Login", "/hr/employee-logins", ["username"]),
      date("date_of_joining", "Date of Joining"),
      text("report_to", "Report To"),
      photo("image", "Profile Photo"),
      text("pan_card", "PAN Card"),
      text("aadhar_number", "Aadhar Number"),
      text("blood_group", "Blood Group"),
      num("emergency_contact", "Emergency Contact"),
      area("correspondence_address", "Correspondence Address"),
      bool("driving_license", "Driving License"),
      text("driving_license_no", "Driving License No."),
      dec("advance", "Advance Salary"),
      dec("savings", "Savings Amount"),
      text("bank_name", "Bank Name"),
      text("branch_name", "Branch Name"),
      text("salary_account", "Salary Account Number"),
      text("ifsc_code", "IFSC Code"),
    ],
  },
  "hr-groups": {
    fields: [
      WAREHOUSE("warehouse", "Branch", true),
      text("name", "Group Name", true),
      { name: "employees", label: "Employees (of the branch)", type: "multiselect",
        optionsPath: "/hr/employees/?relieve=false", optionLabelKeys: ["full_name"] },
    ],
  },
};

/** Whether a resource can be *created* on mobile (flat form or document form). */
export function isEditable(resourceKey: string): boolean {
  return resourceKey in FORMS || isDocumentForm(resourceKey);
}

/**
 * Whether a resource supports *edit* on mobile — the generic flat forms plus
 * the transaction documents (which now prefill header + line items).
 */
export function isRecordEditable(resourceKey: string): boolean {
  return resourceKey in FORMS || isDocumentForm(resourceKey);
}
