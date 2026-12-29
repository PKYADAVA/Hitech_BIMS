/**
 * Transaction *document* forms (header + line items) — the mobile counterpart
 * to the web's multi-row transaction forms. Unlike the flat `FORMS` schemas,
 * these submit a whole document to a `/save` endpoint that reuses the web
 * posting logic (stock movement, running-balance recompute, validation).
 *
 * A `location` field expands to three form keys — `<name>_type` (warehouse/farm),
 * `<name>_id`, and `<name>_batch` — and the per-document `build()` folds the
 * header + items into the exact payload each web API expects.
 */
import { http } from "@/api/client";
import { accountsForMode, PaymentChoices } from "@/domain/gcPayment";
import { queryClient } from "@/query/queryClient";
import { Envelope } from "@/api/types";
import { adjustmentStock, farmBatches, stockTransferFarmNeed, stockTransferItem, stockTransferStock } from "@/api/lookups";
import { overNeedNote } from "@/domain/overNeed";
import type { RowInfoSpec } from "./rowInfo";

export type DocFieldType =
  | "text" | "date" | "time" | "decimal" | "number" | "select" | "toggle" | "location"
  /** Multi-line, with a character budget shown as you type. */
  | "textarea"
  /** Derived and not editable — shown so the row reads complete. */
  | "readonly";

export interface DocField {
  name: string;
  label: string;
  type: DocFieldType;
  required?: boolean;
  optionsPath?: string;
  optionLabelKeys?: string[];
  /** A select whose choices are asked for when the form opens. */
  loadOptions?: () => Promise<{ value: string; label: string }[]>;
  /** What a new row starts with, for a select that always has a choice. */
  initial?: string;
  /** toggle options */
  options?: { value: string; label: string }[];
  /** location: allow a Farm (+ batch) as well as a Warehouse */
  allowFarm?: boolean;
  withBatch?: boolean;
  /** Show only while another field on the same card holds this value. */
  showIf?: { key: string; equals: string };
  /** date: start empty — for a date that is optional, like an expiry. */
  blank?: boolean;
  /** textarea: character budget, shown as a counter. */
  maxLength?: number;
  /** Placeholder for a field the user does not fill in. */
  placeholder?: string;
  /** Lay this field beside the previous one instead of under it. */
  half?: boolean;
  /** Three across, for short numeric fields that read as one line — a stock
   *  figure, the quantity taken from it, and the rate. A run of three is laid
   *  out together; a leftover pair falls back to half width. */
  third?: boolean;
  /**
   * Options that depend on another field of the same row.
   *
   * A farm's batches are not a list endpoint the picker can be pointed at —
   * they only exist once a farm is chosen. `on` names the field that decides
   * them; the screen reloads and clears the value whenever it moves, so a
   * batch can never be left over from the farm before it.
   */
  dynamicOptions?: {
    on: string;
    load: (value: string) => Promise<{ value: string; label: string }[]>;
    /** Prompt while `on` is still empty. */
    emptyHint?: string;
  };
}

/**
 * A titled group inside an item card.
 *
 * A stock transfer row carries three unrelated things — what is moving, where
 * it is going, and who is driving it — and read as one flat list of ten fields
 * they blur together. `tone` picks the heading colour so the groups are
 * distinguishable at a glance rather than by reading each label.
 */
export interface DocSection {
  title: string;
  tone: DocTone;
  fields: DocField[];
  /** MaterialCommunityIcons name shown in the heading's chip. Sections are
   *  numbered wherever one is given, so a long card can be talked about. */
  icon?: string;
}

export type DocTone = "item" | "location" | "logistics" | "source" | "quantity" | "pricing";

type Dict = Record<string, string>;

export interface DocConfig {
  resourceKey: string;
  title: string;
  savePath: string;
  itemTitle: string;
  /** Heading above the header card; omitted leaves it untitled. */
  headerTitle?: string;
  /** Singular noun for the row counter — "1 Row", "2 Rows". */
  itemNoun?: string;
  header: DocField[];
  itemFields: DocField[];
  /**
   * Item fields grouped under titled headings. When present the card renders
   * these instead of `itemFields`, which stays the flat fallback every other
   * document still uses.
   */
  itemSections?: DocSection[];
  /**
   * Derived values for a row, recomputed on every edit to it.
   *
   * The web forms carry the same arithmetic in a `recalc` handler — placement
   * quantity from what was ordered less what did not arrive, amount from
   * quantity by rate. Returning the fields rather than mutating keeps a
   * readonly box and the figure that will be saved the same number.
   */
  compute?: (row: Dict, header: Dict) => Dict;
  /**
   * Server-side fill for a row: what an item costs, what is in stock.
   *
   * `on` names the fields that invalidate it, so a document says what its own
   * lookups depend on instead of the screen hard-coding a resourceKey — which
   * is what it did, and meant a second document with lookups could not have
   * them. Advisory: a failure leaves the row usable and the save re-checks.
   */
  derive?: {
    on: string[];
    run: (row: Dict, header: Dict) => Promise<Dict>;
  };
  /**
   * A note that follows the row's figures as they are typed — kept apart from
   * `derive` because it changes on every keystroke of a quantity, and `derive`
   * asks the server for price and stock. Same contract: advisory, fills boxes the
   * person has not typed in, and a failure leaves the row usable.
   */
  advise?: {
    on: string[];
    run: (row: Dict, header: Dict) => Promise<Dict>;
  };
  /** Laid out as the website's page: centred headings and compact boxes. See WebDocumentBody. */
  webLook?: { headerTitle: string; nextNo?: () => Promise<string>; totals?: [string, string][] };
  /**
   * A read-only box that follows one field of its row, worked out by the server.
   * Recomputed whenever `key` changes, whatever changed it.
   */
  follow?: {
    key: string;
    into: string;
    empty: string;
    run: (value: string, editId?: number) => Promise<string>;
  };
  /** The read-only Unit and Stock boxes the web grid shows beside each item. See rowInfo.ts. */
  rowInfo?: RowInfoSpec;
  /** The rows may be left empty (an egg grading with no hatch items). */
  linesOptional?: boolean;
  build: (header: Dict, items: Dict[]) => Record<string, unknown>;
  /**
   * Payload for *edit* (PUT), when it differs from create. The row-based
   * transactions (stock transfer, sales receipt) create many via `{rows:[…]}`
   * but edit one flat record — this returns that flat shape.
   */
  buildEdit?: (header: Dict, items: Dict[]) => Record<string, unknown>;
}

/* ------------------------------- helpers -------------------------------- */

/** Kept for working without signal: an earlier answer serves while a fresh one is fetched. */
const gcPaymentChoices = async (): Promise<PaymentChoices> => {
  const ask = {
    queryKey: ["picker", "gc-payment-choices"],
    queryFn: async () => (await http.get<Envelope<PaymentChoices>>(
      "/broiler/gc-payments/form/choices")).data.data,
    staleTime: 5 * 60 * 1000,
  };
  const kept = queryClient.getQueryData<PaymentChoices>(ask.queryKey);
  if (!kept) return queryClient.fetchQuery(ask);
  void queryClient.prefetchQuery(ask);
  return kept;
};

const gcPaymentBatches = async (farm: string) =>
  (await http.get<Envelope<{ id: number; batch_name: string }[]>>(
    "/broiler/gc-payments/form/batches", { params: { farm } })).data.data;

/** The next Trans No, and what is still owed on a batch (not counting the payment being edited). */
const gcPaymentForm = async (batch?: string, exclude?: number) =>
  (await http.get<Envelope<{ next_no: string; outstanding: string }>>(
    "/broiler/gc-payments/form",
    { params: { ...(batch ? { batch } : {}), ...(exclude ? { exclude: String(exclude) } : {}) } },
  )).data.data;

const has = (v: unknown) => v !== undefined && v !== null && String(v).trim() !== "";
/** The item's unit and the stock at a place, shown but never typed. */
const fUnit = (): DocField => ({ name: "uom_label", label: "Unit", type: "readonly", placeholder: "auto" });
const fStock = (): DocField => ({ name: "stock_label", label: "Stock", type: "readonly", placeholder: "auto" });
const itemUnit = async (item: string, date: string) => (await stockTransferItem(item, date)).unit || "";
/** Add puts stock in, Deduct takes it out — the two values the server stores. */
const adjustmentEffect = (r: Dict) => (r.adjustment_type === "Deduct" ? -1 : 1) * (Number(r.quantity) || 0);
/** Read a `location` field's three keys off a values dict. */
const loc = (v: Dict, name: string) => ({
  type: v[`${name}_type`] || "warehouse",
  id: v[`${name}_id`] || null,
  batch: v[`${name}_batch`] || null,
});

const WAREHOUSE_PATH = "/inventory/warehouses/";
const FARM_PATH = "/broiler/farms/";
const BATCH_PATH = "/broiler/batches/";
// Active items only: an inactive item drops out of the pickers on new
// entries. A document that already uses one keeps its value.
const ITEM_PATH = "/items/?is_active=true";
const ACCOUNT_PATH = "/accounts/";

const fLoc = (name: string, label: string, opts?: { withBatch?: boolean }): DocField => ({
  name, label, type: "location", allowFarm: true, withBatch: opts?.withBatch ?? true, required: true,
});
const fItem = (): DocField => ({
  name: "item", label: "Item", type: "select", optionsPath: ITEM_PATH,
  optionLabelKeys: ["description", "item_code"], required: true,
});
const fQty = (): DocField => ({ name: "quantity", label: "Quantity", type: "decimal", required: true });
const fRate = (): DocField => ({ name: "rate", label: "Rate", type: "decimal" });
const fRateRequired = (): DocField => ({ ...fRate(), required: true });
/** The web grid's Amount column: quantity x rate, shown and never sent. */
const fAmountShown = (): DocField => ({ name: "amount_label", label: "Amount", type: "readonly" });
const amountOf = (row: Record<string, string>) => ({
  amount_label: ((Number(row.quantity) || 0) * (Number(row.rate) || 0)).toFixed(2),
});
const fRemarks = (): DocField => ({ name: "remarks", label: "Remarks", type: "text" });
const fDate = (): DocField => ({ name: "date", label: "Date", type: "date", required: true });
const fAccount = (name = "chart_of_account", label = "Account", required = false): DocField => ({
  name, label, type: "select", optionsPath: ACCOUNT_PATH, optionLabelKeys: ["description", "code"], required,
});
// Pay / Receipt Account: the web offers only the Bank/Cash master ledgers, never
// a group head such as "Assets" -- so the phone asks the server for the same short list.
const fBankCash = (name: string, label: string, required = false): DocField => ({
  name, label, type: "select", optionsPath: "/accounts/?bank_cash=1",
  optionLabelKeys: ["description", "code"], required,
});
const fSupplier = (required = false): DocField => ({
  name: "supplier", label: "Supplier", type: "select",
  optionsPath: "/suppliers/", optionLabelKeys: ["name", "code"], required,
});
const fWarehouse = (name: string, label: string, required = false): DocField => ({
  name, label, type: "select", optionsPath: WAREHOUSE_PATH, optionLabelKeys: ["name", "code"], required,
});
const fEmployee = (required = false): DocField => ({
  name: "employee", label: "Employee", type: "select",
  optionsPath: "/hr/employees/?relieve=false", optionLabelKeys: ["full_name"], required,
});
const fCustomer = (required = false): DocField => ({
  name: "customer", label: "Customer", type: "select",
  optionsPath: "/customers/", optionLabelKeys: ["name", "code"], required,
});
/** The five payment modes the money screens offer. */
const PAY_MODES: { value: string; label: string }[] = [
  { value: "Cash", label: "Cash" },
  { value: "Bank Transfer", label: "Bank Transfer" },
  { value: "Cheque", label: "Cheque" },
  { value: "UPI", label: "UPI" },
  { value: "Card", label: "Card" },
];
const fMode = (): DocField => ({ name: "mode", label: "Mode", type: "toggle", options: PAY_MODES });
// Three states now, so a toggle no longer covers it. The values are the ones
// the server stores: "Extra" and "Included in Bill" were retired, and a form
// still posting either is rejected rather than quietly filed under a freight
// arrangement nobody chose.
const fFreightType = (): DocField => ({
  name: "freight_type", label: "Freight Type", type: "select",
  options: [
    { value: "No Freight", label: "No Freight" },
    { value: "Freight Included", label: "Freight Included" },
    { value: "Freight Extra", label: "Freight Extra" },
  ],
});
// Which bill the carriage lands on. Only meaningful for freight charged on
// top — the server forces it back for the other two, so a phone that sends
// the default does no harm.
const fFreightSettlement = (): DocField => ({
  name: "freight_settlement", label: "Freight Settlement", type: "select",
  options: [
    { value: "In Purchase Bill", label: "Included in Purchase Bill" },
    { value: "Separate Bill", label: "Separate Freight Bill" },
  ],
});
const fText = (name: string, label: string): DocField => ({ name, label, type: "text" });
const fLater = (name: string, label: string): DocField => ({ name, label, type: "date", blank: true });
const NO_YES = [{ value: "", label: "No" }, { value: "on", label: "Yes" }];
const fYesNo = (name: string, label: string): DocField => ({ name, label, type: "toggle", options: NO_YES });
const fDec = (name: string, label: string, required = false): DocField => ({ name, label, type: "decimal", required });

/* ------------------------------ documents ------------------------------- */

/** Whole chicks, floored at zero — a placement cannot be negative, and the
 *  web form clamps the same way. */
const chicksInt = (v: string) => Math.max(Math.trunc(Number(v) || 0), 0);

export const DOCUMENTS: Record<string, DocConfig> = {
  /**
   * Chicks Placement — day-old chicks arriving from a hatchery or supplier and
   * going onto a farm.
   *
   * Saved as a Stock Transfer, which is what it is: stock leaving a warehouse
   * and landing on a flock. The dedicated form exists because the transfer
   * grid cannot ask the questions a placement needs — how many were ordered
   * against how many actually walked off the lorry — and because the four
   * shortfall columns are the whole point of recording a placement separately.
   *
   * Every record carries its own date and DC number, as the web grid's rows
   * do: one run of the form files several lorries, and they did not all arrive
   * on the same challan.
   */
  "broiler-chicks-placement": {
    resourceKey: "broiler-chicks-placement",
    title: "Chicks Placement",
    savePath: "/inventory/stock-transfers/save",
    itemTitle: "Chicks Placement Records",
    itemNoun: "Entry",
    header: [],
    itemSections: [
      {
        title: "Source & Destination",
        tone: "source",
        icon: "bird",
        fields: [
          { ...fDate(), half: true },
          { name: "dc_no", label: "DC No.", type: "text", placeholder: "Enter DC No.", half: true },
          { name: "source", label: "Source Hatchery / Supplier", type: "select",
            optionsPath: "/broiler/chicks-sources", optionLabelKeys: ["name"], required: true,
            placeholder: "Select Supplier / Hatchery" },
          { ...fWarehouse("from_id", "From Warehouse", true), placeholder: "Select Warehouse" },
          { name: "to_id", label: "To Farm", type: "select", optionsPath: FARM_PATH,
            optionLabelKeys: ["farm_name", "farm_code"], required: true,
            placeholder: "Select Farm", half: true },
          { name: "to_batch", label: "Batch", type: "select", half: true,
            placeholder: "Select Batch",
            dynamicOptions: {
              on: "to_id",
              emptyHint: "Select a farm first",
              load: async (farmId) => (await farmBatches(farmId)).map((b) => ({
                value: String(b.id),
                label: b.is_active ? `${b.batch_name} (Active)` : b.batch_name,
              })),
            } },
        ],
      },
      {
        title: "Chicks & Quantities",
        tone: "quantity",
        icon: "package-variant-closed",
        fields: [
          { name: "item", label: "Chicks Item", type: "select",
            optionsPath: "/broiler/chick-items", optionLabelKeys: ["description", "item_code"],
            required: true, placeholder: "Select Item", half: true },
          { name: "stock_label", label: "Item Stock", type: "readonly",
            placeholder: "—", half: true },
          { name: "chicks_ordered", label: "Chicks Ordered", type: "number",
            required: true, half: true },
          { name: "transit_mortality", label: "Transit Mortality", type: "number", half: true },
          { name: "shortage", label: "Shortage", type: "number", half: true },
          { name: "culls", label: "Culls", type: "number", half: true },
          { name: "quantity", label: "Placement Qty (Auto)", type: "readonly", placeholder: "0" },
        ],
      },
      {
        title: "Pricing & Logistics",
        tone: "pricing",
        icon: "currency-inr",
        fields: [
          { name: "rate", label: "Rate (₹ per Chick)", type: "decimal",
            placeholder: "Rate per Chick", half: true },
          { name: "amount_label", label: "Amount (Auto)", type: "readonly",
            placeholder: "0.00", half: true },
          { name: "vehicle_no", label: "Vehicle No.", type: "text",
            placeholder: "Vehicle No.", half: true },
          { name: "driver_name", label: "Driver Name", type: "text",
            placeholder: "Driver Name", half: true },
          { name: "remarks", label: "Remarks", type: "textarea", maxLength: 200,
            placeholder: "Add placement / chick notes…" },
        ],
      },
    ],
    itemFields: [fDate(), fItem(), fQty(), fRate(), fRemarks()],

    // Placement Qty is the only figure that reaches stock: what was ordered,
    // less what died in transit, went missing, or was culled on arrival. The
    // other three are recorded for the claim against the hatchery, never
    // posted. Mirrors the web form's recalcPlacementQty/recalcAmount.
    compute: (row) => {
      const qty = Math.max(
        chicksInt(row.chicks_ordered) - chicksInt(row.transit_mortality)
          - chicksInt(row.shortage) - chicksInt(row.culls),
        0
      );
      return {
        quantity: String(qty),
        amount_label: (qty * (Number(row.rate) || 0)).toFixed(2),
      };
    },

    derive: {
      on: ["item", "from_id", "date"],
      run: async (row) => {
        const out: Dict = {};
        if (!row.item) return out;
        try {
          const info = await stockTransferItem(row.item, row.date);
          // The price master's rate for that date, as the web form fills it —
          // left editable, because a lorry is sometimes billed differently.
          if (!row.rate && !info.price_missing) out.rate = info.rate || "";
        } catch {
          /* advisory */
        }
        if (row.from_id && row.date) {
          try {
            out.stock_label = await stockTransferStock("warehouse", row.from_id, row.item, row.date);
          } catch {
            /* advisory */
          }
        }
        return out;
      },
    },

    build: (_h, items) => ({
      rows: items
        .filter((it) => has(it.item) && has(it.source) && has(it.from_id) && has(it.to_id))
        .map((it) => ({
          date: it.date,
          dc_no: it.dc_no || "",
          source: it.source,
          item: it.item,
          chicks_ordered: it.chicks_ordered || "0",
          transit_mortality: it.transit_mortality || "0",
          shortage: it.shortage || "0",
          culls: it.culls || "0",
          quantity: it.quantity || "0",
          rate: it.rate || "0",
          purchase_rate: it.rate || "0",
          from_location_type: "warehouse",
          from_location_id: it.from_id,
          to_location_type: "farm",
          to_location_id: it.to_id,
          to_batch: it.to_batch || null,
          vehicle_no: it.vehicle_no || "",
          driver_name: it.driver_name || "",
          remarks: it.remarks || "",
        })),
    }),
  },

  // Stock Transfer — every row carries its own locations and logistics, as the
  // ERP grid does: one sheet can move different items between different pairs
  // of stores on the same day. Only the date and DC number are shared.
  "inventory-stock-transfers": {
    resourceKey: "inventory-stock-transfers",
    title: "Stock Transfer",
    savePath: "/inventory/stock-transfers/save",
    itemTitle: "Transfer Items",
    itemNoun: "Row",
    // Nothing is shared: the web grid gives every row its own Date and DC
    // number, so one sheet can carry transfers made on different days, and a
    // single header could not express that.
    header: [],
    itemSections: [
      {
        title: "Transaction",
        tone: "source",
        fields: [
          { ...fDate(), half: true },
          { name: "dc_no", label: "DC No.", type: "text", placeholder: "Enter DC#", half: true },
        ],
      },
      {
        title: "Item Details",
        tone: "item",
        // Two lines, in the web row's order: what is moving and its unit, then
        // the three figures that decide the movement — what is there, how much
        // of it, at what rate — which read as one line because they are read
        // together.
        fields: [
          { ...fItem(), half: true },
          { name: "uom_label", label: "UOM", type: "readonly", placeholder: "auto", half: true },
          { name: "stock_label", label: "Available Stock", type: "readonly", placeholder: "auto", third: true },
          { ...fQty(), third: true },
          { ...fRate(), third: true },
          // Feed going to a farm: whether the quantity fits what the farm still needs.
          { name: "need_note", label: "Farm Need", type: "readonly", placeholder: "—" },
        ],
      },
      {
        title: "Location & Movement",
        tone: "location",
        fields: [fLoc("from", "From Location"), fLoc("to", "To Location")],
      },
      {
        title: "Logistics & Remarks",
        tone: "logistics",
        fields: [
          { name: "vehicle_no", label: "Vehicle No.", type: "text",
            placeholder: "UP53 XX 1234", half: true },
          { name: "driver_name", label: "Driver Name", type: "text",
            placeholder: "Driver Name", half: true },
          { name: "remarks", label: "Remarks", type: "textarea", maxLength: 200,
            placeholder: "Add transport / transfer notes" },
        ],
      },
    ],
    itemFields: [fItem(), fQty(), fRate(), fRemarks()],

    /**
     * UOM and Available Stock, which this form declared and never filled.
     *
     * Both boxes sat on their "auto" placeholder however the row was completed,
     * so the one figure that decides whether a transfer can be made — what is
     * actually at the source — was never on screen. Medicine Transfer has had
     * this since it was written; Stock Transfer simply never got it.
     *
     * The source may be a farm as well as a warehouse, so the stock is asked
     * for by the location's own type rather than assuming a warehouse.
     */
    advise: {
      // The same note the website shows under a row: feed sent to a farm past what
      // it still needs. Each row is judged on its own here; the server judges the
      // rows of a sheet in order when it saves, and raises the alert.
      on: ["item", "date", "quantity", "to_type", "to_id", "to_batch"],
      run: async (row, header) => {
        const blank = { need_note: "" };
        const on = row.date || header?.date || "";
        if (!row.item || !on || (row.to_type || "warehouse") !== "farm" || !row.to_id) return blank;
        try {
          const need = await stockTransferFarmNeed(row.to_id, on, row.to_batch || null);
          return { need_note: overNeedNote(need.items?.[row.item], Number(need.margin_percent) || 0,
                                           Number(row.quantity) || 0) };
        } catch {
          return blank;               // advisory; the save and the alert do not depend on it
        }
      },
    },
    derive: {
      // The date belongs here as much as the item does: the rate is the Item
      // Price Master entry effective on the row's date, and the stock is what
      // was at the source *on that date*. Without it, moving a row's date left
      // both figures answering the date before it — and a backdated sheet
      // showed today's price against yesterday's movement, with nothing to say
      // so. The save re-checks the stock; it does not re-check the rate.
      on: ["item", "from_type", "from_id", "date"],
      run: async (row, header) => {
        const out: Dict = {};
        if (!row.item) return out;
        // The row's own date, which is where this form keeps it. The header
        // fallback is left for the documents that still share one.
        const on = row.date || header?.date || "";
        try {
          const info = await stockTransferItem(row.item, on);
          out.uom_label = info.unit || "";
          // Offered every time, including as an empty string when this date has
          // no price. Whether it is taken is the screen's call: it refreshes a
          // rate the form filled in and leaves a typed one alone. Deciding here
          // on "is the box empty" was what froze a rate at the first date the
          // row happened to have.
          out.rate = info.price_missing ? "" : (info.rate || "");
        } catch {
          /* advisory — a missing price must not block the row */
        }
        if (row.from_id && on) {
          try {
            out.stock_label = await stockTransferStock(
              row.from_type || "warehouse", row.from_id, row.item, on);
          } catch {
            /* advisory */
          }
        }
        return out;
      },
    },

    build: (h, items) => ({
      rows: items
        .filter((it) => has(it.item))
        .map((it) => {
          const from = loc(it, "from");
          const to = loc(it, "to");
          return {
            date: it.date,
            dc_no: it.dc_no || "",
            item: it.item,
            quantity: it.quantity || "0",
            rate: it.rate || "0",
            purchase_rate: it.rate || "0",
            from_location_type: from.type,
            from_location_id: from.id,
            from_batch: from.batch,
            to_location_type: to.type,
            to_location_id: to.id,
            to_batch: to.batch,
            vehicle_no: it.vehicle_no || "",
            driver_name: it.driver_name || "",
            remarks: it.remarks || "",
          };
        }),
    }),
    // Edit updates one transfer record — flat row, not `{rows:[…]}`.
    buildEdit: (h, items) => {
      // Editing touches one transfer, and its locations and logistics now live
      // on the row like they do on create — reading them off the header would
      // silently blank them.
      const it = items[0] ?? {};
      const from = loc(it, "from");
      const to = loc(it, "to");
      return {
        date: it.date,
        dc_no: it.dc_no || "",
        item: it.item,
        quantity: it.quantity || "0",
        rate: it.rate || "0",
        purchase_rate: it.rate || "0",
        from_location_type: from.type,
        from_location_id: from.id,
        from_batch: from.batch,
        to_location_type: to.type,
        to_location_id: to.id,
        to_batch: to.batch,
        vehicle_no: it.vehicle_no || "",
        driver_name: it.driver_name || "",
        remarks: it.remarks || "",
      };
    },
  },

  // Medicine Transfer — From/To header + simple item lines.
  "inventory-medicine-transfers": {
    resourceKey: "inventory-medicine-transfers",
    title: "Medicine Transfer",
    savePath: "/inventory/medicine-transfers/save",
    itemTitle: "Items",
    header: [
      fDate(),
      { name: "dc_no", label: "DC No.", type: "text" },
      fLoc("from", "From Location"),
      fLoc("to", "To Location"),
      { name: "vehicle_no", label: "Vehicle", type: "text" },
      { name: "driver_name", label: "Driver", type: "text" },
      { name: "transport_cost", label: "Transport Cost", type: "decimal" },
      fAccount("paid_by", "Paid By"),
    ],
    itemFields: [fItem(), fQty(), fRate(), fRemarks(), fStock()],
    // What is at the From location, less each line already taken from it.
    rowInfo: {
      stock: {
        at: (h) => { const l = loc(h, "from"); return l.id ? { type: l.type, id: String(l.id) } : null; },
        opening: stockTransferStock,
        effect: (r) => -(Number(r.quantity) || 0),
      },
    },
    build: (h, items) => {
      const from = loc(h, "from");
      const to = loc(h, "to");
      return {
        date: h.date,
        dc_no: h.dc_no || "",
        from_location_type: from.type,
        from_location_id: from.id,
        from_batch: from.batch,
        to_location_type: to.type,
        to_location_id: to.id,
        to_batch: to.batch,
        vehicle_no: h.vehicle_no || "",
        driver_name: h.driver_name || "",
        transport_cost: h.transport_cost || "0",
        paid_by: h.paid_by || null,
        items: items
          .filter((it) => has(it.item))
          .map((it) => ({ item: it.item, quantity: it.quantity || "0", rate: it.rate || "0", remarks: it.remarks || "" })),
      };
    },
  },

  // Inventory Adjustment — single location header + Add/Deduct item lines.
  "inventory-adjustments": {
    resourceKey: "inventory-adjustments",
    title: "Inventory Adjustment",
    savePath: "/inventory/adjustments/save",
    itemTitle: "Adjustment Lines",
    header: [
      fDate(),
      { name: "bill_no", label: "Bill No.", type: "text" },
      fLoc("loc", "Location/Warehouse"),
      fAccount("chart_of_account", "Chart of Account", true),
    ],
    itemFields: [
      fItem(),
      fUnit(),
      {
        name: "adjustment_type", label: "Add/Deduct", type: "toggle", required: true,
        options: [{ value: "Add", label: "Add" }, { value: "Deduct", label: "Deduct" }],
      },
      fQty(),
      fRateRequired(),
      fAmountShown(),
      fRemarks(),
      fStock(),
    ],
    rowInfo: {
      unit: true,
      stock: {
        at: (h) => { const l = loc(h, "loc"); return l.id ? { type: l.type, id: String(l.id) } : null; },
        opening: adjustmentStock,
        effect: adjustmentEffect,
      },
    },
    compute: amountOf,
    build: (h, items) => {
      const l = loc(h, "loc");
      return {
        date: h.date,
        bill_no: h.bill_no || "",
        location_type: l.type,
        location_id: l.id,
        batch: l.batch,
        chart_of_account: h.chart_of_account || null,
        items: items
          .filter((it) => has(it.item) && has(it.adjustment_type))
          .map((it) => ({
            item: it.item,
            adjustment_type: it.adjustment_type,
            quantity: it.quantity || "0",
            rate: it.rate || "0",
            remarks: it.remarks || "",
          })),
      };
    },
  },

  // Stock Issue — per-line location (consumed from warehouse/farm).
  "inventory-stock-issues": {
    resourceKey: "inventory-stock-issues",
    title: "Stock Issue",
    savePath: "/inventory/stock-issues/save",
    itemTitle: "Issued Items",
    header: [fDate(), fAccount("chart_of_account", "Chart of Account", true)],
    itemFields: [fItem(), fUnit(), fQty(), fRateRequired(), fAmountShown(), fLoc("loc", "Location"), fRemarks()],
    rowInfo: { unit: true },
    compute: amountOf,
    build: (h, items) => ({
      date: h.date,
      chart_of_account: h.chart_of_account || null,
      items: items
        .filter((it) => has(it.item) && has(it.loc_id))
        .map((it) => {
          const l = loc(it, "loc");
          return {
            item: it.item,
            location_type: l.type,
            location_id: l.id,
            batch: l.batch,
            quantity: it.quantity || "0",
            rate: it.rate || "0",
            remarks: it.remarks || "",
          };
        }),
    }),
  },

  // General Purchase — supplier bill with per-warehouse item lines.
  "purchase-general-purchases": {
    resourceKey: "purchase-general-purchases",
    title: "General Purchase",
    savePath: "/purchase/general-purchases/save",
    itemTitle: "Items",
    header: [
      fDate(),
      fSupplier(true),
      fText("bill_no", "Bill No."),
      fText("dc_no", "DC No."),
      {
        name: "calculation_based_on", label: "Calculate On", type: "toggle",
        options: [
          { value: "Sent Quantity", label: "Sent Qty" },
          { value: "Received Quantity", label: "Received Qty" },
        ],
      },
      fFreightType(),
      fFreightSettlement(),
      fText("freight_transporter", "Transporter"),
      fDec("freight_amount", "Freight Amount"),
      fText("remarks", "Remarks"),
    ],
    itemFields: [
      fItem(),
      fWarehouse("farm_warehouse", "Store", true),
      fText("unit", "Unit"),
      fDec("sent_qty", "Sent Qty"),
      fDec("rcv_qty", "Received Qty"),
      fDec("free_qty", "Free Qty"),
      fDec("rate", "Rate"),
      fDec("discount_percent", "Discount %"),
      fDec("gst_percent", "GST %"),
    ],
    build: (h, items) => ({
      date: h.date,
      supplier: h.supplier || null,
      bill_no: h.bill_no || "",
      dc_no: h.dc_no || "",
      calculation_based_on: h.calculation_based_on || "Received Quantity",
      // No Freight, not the old "Extra": a header that never had the field
      // filled in is one where nobody said there was any carriage.
      freight_type: h.freight_type || "No Freight",
      freight_settlement: h.freight_settlement || "In Purchase Bill",
      freight_transporter: h.freight_transporter || "",
      freight_amount: h.freight_amount || "0",
      remarks: h.remarks || "",
      items: items
        .filter((it) => has(it.item) && has(it.farm_warehouse))
        .map((it) => ({
          item: it.item,
          farm_warehouse: it.farm_warehouse,
          unit: it.unit || "",
          sent_qty: it.sent_qty || "0",
          rcv_qty: it.rcv_qty || "0",
          free_qty: it.free_qty || "0",
          rate: it.rate || "0",
          discount_percent: it.discount_percent || "0",
          discount_amount: "0",
          gst_percent: it.gst_percent || "0",
        })),
    }),
  },

  // Chicks Purchase — one chick item per bill; each line goes to a warehouse,
  // or straight onto a farm's flock through a warehouse.  Field for field the
  // web form: a box the phone did not carry used to be blanked by its edit.
  "purchase-chicks-purchases": {
    resourceKey: "purchase-chicks-purchases",
    title: "Chicks Purchase",
    savePath: "/purchase/chicks-purchases/save",
    itemTitle: "Receiving Lines",
    itemNoun: "Line",
    header: [
      fDate(),
      fSupplier(true),
      fText("bill_no", "Bill No."),
      { name: "item", label: "Item", type: "select", optionsPath: "/broiler/chick-items",
        optionLabelKeys: ["description", "item_code"], required: true },
      { ...fText("vehicle_no", "Vehicle"), half: true },
      { ...fText("driver_name", "Driver"), half: true },
      fFreightType(),
      fFreightSettlement(),
      fText("freight_transporter", "Transporter"),
      {
        name: "payment_mode", label: "Payment", type: "toggle",
        options: [{ value: "pay_later", label: "Credit" }, { value: "pay_in_bill", label: "Paid" }],
      },
      { ...fBankCash("pay_account", "Payment Account"), showIf: { key: "payment_mode", equals: "pay_in_bill" } },
      fAccount("freight_account", "Freight Account"),
      fDec("freight_amount", "Freight Amount"),
      {
        name: "bag_type", label: "Bag Type", type: "select",
        options: ["Jute Bag", "HDPE Bag", "Loose"].map((v) => ({ value: v, label: v })),
      },
      { ...fDec("no_of_bags", "No. of Bags"), half: true },
      { ...fText("batch_no", "Batch No."), half: true },
      fLater("expiry_date", "Expiry Date"),
      fYesNo("tds_applicable", "TDS Applicable"),
      { ...fText("tds_code", "TDS Code"), half: true },
      { ...fDec("tds_amount", "TDS Amount"), half: true },
      fAccount("other_charges_account", "Other Charges Account"),
      {
        name: "other_charges_type", label: "Other Charges Type", type: "toggle",
        options: [{ value: "Add", label: "Add" }, { value: "Deduct", label: "Deduct" }],
      },
      fDec("other_charges_amount", "Other Charges Amount"),
      fText("remarks", "Remarks"),
    ],
    itemFields: [
      { ...fDec("sent_qty", "Sent Qty", true), half: true },
      { ...fDec("free_percent", "Free %"), half: true },
      { ...fDec("mortality", "Mortality"), third: true },
      { ...fDec("shortage", "Shortage"), third: true },
      { ...fDec("weaks", "Weaks"), third: true },
      { ...fDec("excess_qty", "Excess Qty"), half: true },
      { ...fDec("rate", "Rate", true), half: true },
      { name: "received_qty", label: "Received Qty", type: "readonly", third: true },
      { name: "free_qty", label: "Free Qty", type: "readonly", third: true },
      { name: "total_qty", label: "Total Qty", type: "readonly", third: true },
      { name: "amount_label", label: "Amount", type: "readonly" },
      { ...fLoc("dest", "Sector / Farm") },
      { ...fWarehouse("via", "Via Warehouse", true), showIf: { key: "dest_type", equals: "farm" } },
    ],
    // ChicksPurchaseItem.recalculate(): the free chicks are not charged.
    compute: (row) => {
      const n = (k: string) => Number(row[k]) || 0;
      const factor = 1 + n("free_percent") / 100;
      const arrived = n("sent_qty") * factor - n("mortality") - n("shortage") - n("weaks") + n("excess_qty");
      const received = Math.round(arrived / factor);
      const free = Math.round((received * n("free_percent")) / 100);
      return {
        received_qty: String(received),
        free_qty: String(free),
        total_qty: String(received + free),
        amount_label: (received * n("rate")).toFixed(2),
      };
    },
    build: (h, items) => ({
      date: h.date,
      supplier: h.supplier || null,
      item: h.item || null,
      bill_no: h.bill_no || "",
      vehicle_no: h.vehicle_no || "",
      driver_name: h.driver_name || "",
      // No Freight, not the old "Extra": a header that never had the field
      // filled in is one where nobody said there was any carriage.
      freight_type: h.freight_type || "No Freight",
      freight_settlement: h.freight_settlement || "In Purchase Bill",
      freight_transporter: h.freight_transporter || "",
      payment_mode: h.payment_mode || "pay_later",
      pay_account: h.payment_mode === "pay_in_bill" ? h.pay_account || null : null,
      freight_account: h.freight_account || null,
      freight_amount: h.freight_amount || "0",
      bag_type: h.bag_type || "",
      no_of_bags: h.no_of_bags || "0",
      batch_no: h.batch_no || "",
      expiry_date: h.expiry_date || null,
      tds_applicable: h.tds_applicable || "",
      tds_code: h.tds_code || "",
      tds_amount: h.tds_amount || "0",
      other_charges_account: h.other_charges_account || null,
      other_charges_type: h.other_charges_type || "Add",
      other_charges_amount: h.other_charges_amount || "0",
      remarks: h.remarks || "",
      items: items
        .filter((it) => has(it.dest_id))
        .map((it) => {
          const dest = loc(it, "dest");
          const where = dest.type === "farm"
            ? { farm: dest.id, farm_warehouse: it.via || null, farm_batch: dest.batch }
            : { farm_warehouse: dest.id };
          return {
            sent_qty: it.sent_qty || "0",
            free_percent: it.free_percent || "0",
            mortality: it.mortality || "0",
            shortage: it.shortage || "0",
            weaks: it.weaks || "0",
            excess_qty: it.excess_qty || "0",
            rate: it.rate || "0",
            // A lot label saved earlier stays with its line.
            batch: it.batch || "",
            ...where,
          };
        }),
    }),
  },

  // Supplier Payment — a voucher with one or more allocation lines.
  "purchase-supplier-payments": {
    resourceKey: "purchase-supplier-payments",
    title: "Supplier Payment",
    savePath: "/purchase/supplier-payments/save",
    itemTitle: "Payment Lines",
    header: [fDate(), fWarehouse("location", "Location", true)],
    itemFields: [
      fSupplier(true),
      {
        name: "mode", label: "Mode", type: "toggle",
        options: [
          { value: "Cash", label: "Cash" },
          { value: "Bank Transfer", label: "Bank Transfer" },
          { value: "Cheque", label: "Cheque" },
          { value: "UPI", label: "UPI" },
          { value: "Card", label: "Card" },
        ],
      },
      fBankCash("pay_account", "Pay Account", true),
      fDec("amount", "Amount", true),
      fDec("bank_charges", "Bank Charges"),
      fText("reference_no", "Reference No."),
      fText("remarks", "Remarks"),
    ],
    build: (h, items) => ({
      date: h.date,
      location: h.location || null,
      lines: items
        .filter((it) => has(it.supplier) && has(it.pay_account) && has(it.amount))
        .map((it) => ({
          supplier: it.supplier,
          mode: it.mode || "Cash",
          pay_account: it.pay_account,
          amount: it.amount || "0",
          bank_charges: it.bank_charges || "0",
          reference_no: it.reference_no || "",
          remarks: it.remarks || "",
        })),
    }),
  },

  // Sales Invoice — customer bill with taxable item lines (GST computed server-side).
  "sales-invoices": {
    resourceKey: "sales-invoices",
    title: "Sales Invoice",
    savePath: "/sales/invoices/save",
    itemTitle: "Items",
    header: [
      {
        name: "transaction_type", label: "Transaction Type", type: "select",
        options: ["Sales Invoice", "Delivery Challan", "Quotation"].map((v) => ({ value: v, label: v })),
      },
      fDate(),
      { name: "customer", label: "Customer", type: "select", optionsPath: "/customers/", optionLabelKeys: ["name", "code"], required: true },
      { ...fText("reference_no", "Reference No."), half: true },
      { ...fLater("reference_date", "Reference Date"), half: true },
      fText("gstin", "GSTIN"),
      { name: "shipping_address", label: "Shipping Address", type: "textarea",
        placeholder: "Left empty: the customer's address" },
      { ...fText("transportation", "Transportation"), half: true },
      { ...fText("vehicle_no", "Vehicle No."), half: true },
      { ...fText("place_of_supply", "Place of Supply"), half: true },
      { ...fText("eway_bill_no", "E-Way Bill No."), half: true },
      fWarehouse("branch", "Branch"),
      { name: "organization_centre", label: "Organization Centre", type: "select",
        optionsPath: "/account/organization-centres/", optionLabelKeys: ["name"] },
      fText("sales_person", "Sales Person"),
      { ...fText("payment_terms", "Payment Terms"), half: true },
      { ...fLater("due_date", "Due Date"), half: true },
      fDec("other_charges_amount", "Other Charges"),
      { name: "terms_conditions", label: "Terms & Conditions", type: "select",
        optionsPath: "/account/terms/", optionLabelKeys: ["type", "condition"] },
      fYesNo("print_bank_details", "Print Bank Details"),
      fText("remarks", "Remarks"),
    ],
    itemFields: [
      fItem(),
      fText("uom", "UOM"),
      fDec("quantity", "Quantity"),
      fDec("free_qty", "Free Qty"),
      fDec("rate", "Rate"),
      fDec("discount_percent", "Discount %"),
      fDec("gst_percent", "GST %"),
      fText("batch_no", "Batch No."),
      fText("hsn_sac", "HSN/SAC"),
    ],
    build: (h, items) => ({
      transaction_type: h.transaction_type || "Sales Invoice",
      date: h.date,
      customer: h.customer || null,
      reference_no: h.reference_no || "",
      reference_date: h.reference_date || null,
      gstin: h.gstin || "",
      shipping_address: h.shipping_address || "",
      transportation: h.transportation || "",
      vehicle_no: h.vehicle_no || "",
      place_of_supply: h.place_of_supply || "",
      eway_bill_no: h.eway_bill_no || "",
      branch: h.branch || null,
      organization_centre: h.organization_centre || null,
      sales_person: h.sales_person || "",
      payment_terms: h.payment_terms || "",
      due_date: h.due_date || null,
      other_charges_amount: h.other_charges_amount || "0",
      terms_conditions: h.terms_conditions || null,
      print_bank_details: h.print_bank_details || "",
      remarks: h.remarks || "",
      items: items
        .filter((it) => has(it.item))
        .map((it) => ({
          item: it.item,
          uom: it.uom || "",
          quantity: it.quantity || "0",
          free_qty: it.free_qty || "0",
          rate: it.rate || "0",
          discount_percent: it.discount_percent || "0",
          gst_percent: it.gst_percent || "0",
          batch_no: it.batch_no || "",
          hsn_sac: it.hsn_sac || "",
        })),
    }),
  },

  // Sales Receipt — money received; each line is its own receipt voucher.
  "sales-receipts": {
    resourceKey: "sales-receipts",
    title: "Sales Receipt",
    savePath: "/sales/receipts/save",
    itemTitle: "Receipts",
    header: [fDate(), fWarehouse("location", "Location", true)],
    itemFields: [
      { name: "customer", label: "Customer", type: "select", optionsPath: "/customers/", optionLabelKeys: ["name", "code"], required: true },
      {
        name: "mode", label: "Mode", type: "toggle",
        options: [
          { value: "Cash", label: "Cash" },
          { value: "Bank Transfer", label: "Bank Transfer" },
          { value: "Cheque", label: "Cheque" },
          { value: "UPI", label: "UPI" },
          { value: "Card", label: "Card" },
        ],
      },
      fBankCash("receipt_account", "Receipt Account", true),
      fDec("amount", "Amount", true),
      fText("reference_no", "Reference No."),
      fText("remarks", "Remarks"),
    ],
    build: (h, items) => ({
      rows: items
        .filter((it) => has(it.customer))
        .map((it) => ({
          date: h.date,
          location: h.location || null,
          customer: it.customer,
          mode: it.mode || "Cash",
          receipt_account: it.receipt_account || null,
          amount: it.amount || "0",
          reference_no: it.reference_no || "",
          remarks: it.remarks || "",
        })),
    }),
    // Edit updates one receipt — flat, not `{rows:[…]}`.
    buildEdit: (h, items) => {
      const it = items[0] ?? {};
      return {
        date: h.date,
        location: h.location || null,
        customer: it.customer,
        mode: it.mode || "Cash",
        receipt_account: it.receipt_account || null,
        amount: it.amount || "0",
        reference_no: it.reference_no || "",
        remarks: it.remarks || "",
      };
    },
  },

  // Stock Receive — per-line location (received into warehouse/farm).
  "inventory-stock-receives": {
    resourceKey: "inventory-stock-receives",
    title: "Stock Receive",
    savePath: "/inventory/stock-receives/save",
    itemTitle: "Received Items",
    header: [fDate(), fAccount("chart_of_account", "Chart of Account", true)],
    itemFields: [fItem(), fUnit(), fQty(), fRateRequired(), fAmountShown(), fLoc("loc", "Location"), fRemarks()],
    rowInfo: { unit: true },
    compute: amountOf,
    build: (h, items) => ({
      date: h.date,
      chart_of_account: h.chart_of_account || null,
      items: items
        .filter((it) => has(it.item) && has(it.loc_id))
        .map((it) => {
          const l = loc(it, "loc");
          return {
            item: it.item,
            location_type: l.type,
            location_id: l.id,
            batch: l.batch,
            quantity: it.quantity || "0",
            rate: it.rate || "0",
            remarks: it.remarks || "",
          };
        }),
    }),
  },
  // Employee Payment — a voucher paying one or more employees. The web books it to the ledger
  // inside the same save when payroll posting is on; the server does the same.
  "hr-employee-payments": {
    resourceKey: "hr-employee-payments",
    title: "Employee Payment",
    savePath: "/hr/employee-payments/save",
    itemTitle: "Payment Lines",
    header: [fDate(), fWarehouse("location", "Location", true), fText("narration", "Narration")],
    itemFields: [
      fEmployee(true),
      fMode(),
      fBankCash("pay_account", "Pay Account", true),
      fDec("amount", "Amount", true),
      fDec("bank_charges", "Bank Charges"),
      fText("reference_no", "Reference No."),
      fText("remarks", "Remarks"),
    ],
    build: (h, items) => ({
      date: h.date,
      location: h.location || null,
      narration: h.narration || "",
      lines: items
        .filter((it) => has(it.employee) && has(it.pay_account) && has(it.amount))
        .map((it) => ({
          employee: it.employee,
          mode: it.mode || "Cash",
          pay_account: it.pay_account,
          amount: it.amount || "0",
          bank_charges: it.bank_charges || "0",
          reference_no: it.reference_no || "",
          remarks: it.remarks || "",
        })),
    }),
  },

  // Employee Advance — money handed over ahead of wages; each row is its own advance.
  "hr-employee-advances": {
    resourceKey: "hr-employee-advances",
    title: "Employee Advance",
    savePath: "/hr/employee-advances/save",
    itemTitle: "Advances",
    header: [fDate(), fWarehouse("location", "Location", true)],
    itemFields: [
      fEmployee(true),
      fMode(),
      fBankCash("pay_account", "Pay Account", true),
      fDec("amount", "Amount", true),
      fText("reference_no", "Reference No."),
      fText("remarks", "Remarks"),
    ],
    build: (h, items) => ({
      rows: items
        .filter((it) => has(it.employee))
        .map((it) => ({
          date: h.date,
          location: h.location || null,
          employee: it.employee,
          mode: it.mode || "Cash",
          pay_account: it.pay_account || null,
          amount: it.amount || "0",
          reference_no: it.reference_no || "",
          remarks: it.remarks || "",
        })),
    }),
    // Edit changes one advance — flat, not `{rows:[…]}`.
    buildEdit: (h, items) => {
      const it = items[0] ?? {};
      return {
        date: h.date,
        location: h.location || null,
        employee: it.employee,
        mode: it.mode || "Cash",
        pay_account: it.pay_account || null,
        amount: it.amount || "0",
        reference_no: it.reference_no || "",
        remarks: it.remarks || "",
      };
    },
  },

  // Customer Debit / Credit Notes — the web's grid: one note per row, saved together.
  ...(Object.fromEntries(
    [
      ["sales-customer-debit-notes", "Customer Debit Note", "customer-debit-notes"],
      ["sales-customer-credit-notes", "Customer Credit Note", "customer-credit-notes"],
    ].map(([key, title, slug]): [string, DocConfig] => [
      key,
      {
        resourceKey: key,
        title,
        savePath: `/sales/${slug}/save`,
        itemTitle: "Notes",
        header: [fDate(), fWarehouse("sector", "Sector (Office / Branch)")],
        itemFields: [
          fCustomer(true),
          fText("against_bill", "Against Bill"),
          fAccount("account", "Account"),
          fDec("amount", "Amount", true),
          fText("remarks", "Remarks"),
        ],
        build: (h, items) => ({
          rows: items
            .filter((it) => has(it.customer) || has(it.amount))
            .map((it) => ({
              date: h.date,
              sector: h.sector || null,
              customer: it.customer || null,
              against_bill: it.against_bill || "",
              account: it.account || null,
              amount: it.amount || "0",
              remarks: it.remarks || "",
            })),
        }),
        buildEdit: (h, items) => {
          const it = items[0] ?? {};
          return {
            date: h.date,
            sector: h.sector || null,
            customer: it.customer || null,
            against_bill: it.against_bill || "",
            account: it.account || null,
            amount: it.amount || "0",
            remarks: it.remarks || "",
          };
        },
      },
    ])
  )),

  // Chick Receipt — money received from a chick customer; each row is its own receipt.
  "hatchery-chick-sale-receipts": {
    resourceKey: "hatchery-chick-sale-receipts",
    title: "Chick Receipt",
    savePath: "/hatchery/chick-sale-receipts/save",
    itemTitle: "Receipts",
    header: [fDate(), fWarehouse("location", "Location", true)],
    itemFields: [
      fCustomer(true),
      fMode(),
      fBankCash("receipt_account", "Receipt Account", true),
      fDec("amount", "Amount", true),
      fText("reference_no", "Reference No."),
      fText("remarks", "Remarks"),
    ],
    build: (h, items) => ({
      rows: items
        .filter((it) => has(it.customer))
        .map((it) => ({
          date: h.date,
          location: h.location || null,
          customer: it.customer,
          mode: it.mode || "Cash",
          receipt_account: it.receipt_account || null,
          amount: it.amount || "0",
          reference_no: it.reference_no || "",
          remarks: it.remarks || "",
        })),
    }),
    buildEdit: (h, items) => {
      const it = items[0] ?? {};
      return {
        date: h.date,
        location: h.location || null,
        customer: it.customer,
        mode: it.mode || "Cash",
        receipt_account: it.receipt_account || null,
        amount: it.amount || "0",
        reference_no: it.reference_no || "",
        remarks: it.remarks || "",
      };
    },
  },

  // GC Payment — money paid to a farmer against their growing charge. The web saves each row as a
  // payment of its own (its own number) and books it; the server runs that same save.
  "broiler-gc-payments": {
    resourceKey: "broiler-gc-payments",
    title: "Farmer Payment",
    savePath: "/broiler/gc-payments/save",
    itemTitle: "Payments",
    header: [fDate()],
    webLook: {
      headerTitle: "Voucher",
      nextNo: async () => (await gcPaymentForm()).next_no,
      totals: [["amount", "Total Amount"], ["bank_charges", "Total Bank Charges"]],
    },
    follow: {
      key: "batch", into: "gc_amount", empty: "0.00",
      run: async (batch, editId) => (await gcPaymentForm(batch, editId)).outstanding,
    },
    itemFields: [
      { name: "farm", label: "Farm", type: "select", optionsPath: FARM_PATH,
        optionLabelKeys: ["farm_name"], required: true, placeholder: "Select Farm" },
      { name: "batch", label: "Batch", type: "select", placeholder: "Select Batch",
        dynamicOptions: {
          on: "farm",
          emptyHint: "Select a farm first",
          // Every batch, as on the web: a charge is paid after its batch has closed.
          load: async (farmId) => (await gcPaymentBatches(farmId)).map((b) => ({
            value: String(b.id), label: b.batch_name,
          })),
        } },
      {
        name: "pay_type", label: "Pay Type", type: "select", required: true, initial: "GC Pay",
        options: [
          { value: "GC Pay", label: "GC Pay" },
          { value: "Advance Pay", label: "Advance Pay" },
          { value: "Additional Pay", label: "Additional Pay" },
        ],
      },
      // Mode and Code as on the web: modes from the Payment Mode master, and the
      // accounts narrowed to the ones the chosen mode may pay from.
      { name: "mode", label: "Mode", type: "select", required: true,
        loadOptions: async () => (await gcPaymentChoices()).modes.map((m) => ({ value: m, label: m })) },
      { name: "pay_account", label: "Code", type: "select", required: true,
        dynamicOptions: {
          on: "mode",
          emptyHint: "Select a mode first",
          load: async (mode) => accountsForMode(await gcPaymentChoices(), mode),
        } },
      { name: "gc_amount", label: "GC Amount", type: "readonly", half: true },
      { ...fDec("amount", "Amount", true), half: true },
      { ...fDec("bank_charges", "Bank Charges"), half: true },
      { ...fText("reference_no", "Reference No"), half: true },
      fText("remarks", "Remarks"),
      { name: "narration", label: "Narration", type: "text", placeholder: "Written from this row if blank" },
    ],
    build: (h, items) => ({
      date: h.date,
      lines: items
        .filter((it) => has(it.farm) && has(it.pay_account) && has(it.amount))
        .map((it) => ({
          farm: it.farm,
          batch: it.batch || null,
          pay_type: it.pay_type || "GC Pay",
          mode: it.mode || "Cash",
          pay_account: it.pay_account,
          amount: it.amount || "0",
          bank_charges: it.bank_charges || "0",
          reference_no: it.reference_no || "",
          remarks: it.remarks || "",
          narration: it.narration || "",
          // What the form showed as owed, stored with the payment as the web does.
          gc_amount: it.gc_amount || "0",
        })),
    }),
    // Editing a payment changes its one line; extra rows would become payments of their own.
    buildEdit: (h, items) => {
      const it = items[0] ?? {};
      return {
        date: h.date,
        lines: [{
          farm: it.farm,
          batch: it.batch || null,
          pay_type: it.pay_type || "GC Pay",
          mode: it.mode || "Cash",
          pay_account: it.pay_account,
          amount: it.amount || "0",
          bank_charges: it.bank_charges || "0",
          reference_no: it.reference_no || "",
          remarks: it.remarks || "",
          narration: it.narration || "",
          // What was settled against the charge stays with the payment.
          gc_amount: it.gc_amount || "0",
        }],
      };
    },
  },

};

Object.assign(DOCUMENTS, {
  // Egg Grading — the lot being graded, then what it was graded into.
  "hatchery-egg-gradings": {
    resourceKey: "hatchery-egg-gradings",
    title: "Egg Grading",
    savePath: "/hatchery/egg-gradings/save",
    itemTitle: "Hatch Items",
    itemNoun: "Item",
    linesOptional: true,
    header: [
      fDate(),
      fWarehouse("storage_location", "Storage Location", true),
      fSupplier(true),
      { ...fItem(), required: true },
      { name: "purchase_invoice", label: "Purchase Invoice", type: "select", required: true,
        optionsPath: "/hatchery/egg-purchases/", optionLabelKeys: ["transaction_no"] },
      fDec("quantity", "Quantity"),
      { ...fDec("broken_eggs", "Broken Eggs"), half: true },
      { ...fDec("damage_eggs", "Damage Eggs"), half: true },
      { ...fDec("misshapped_eggs", "Misshapped Eggs"), half: true },
      { ...fDec("dirty_eggs", "Dirty Eggs"), half: true },
    ],
    itemFields: [
      { ...fItem(), name: "hatch_item", label: "Hatch Item", required: false },
      fDec("quantity", "Quantity"),
    ],
    build: (h, items) => ({
      date: h.date,
      storage_location: h.storage_location || null,
      supplier: h.supplier || null,
      item: h.item || null,
      purchase_invoice: h.purchase_invoice || null,
      quantity: h.quantity || "0",
      broken_eggs: h.broken_eggs || "0",
      damage_eggs: h.damage_eggs || "0",
      misshapped_eggs: h.misshapped_eggs || "0",
      dirty_eggs: h.dirty_eggs || "0",
      hatch_items: items
        .filter((it) => has(it.hatch_item))
        .map((it) => ({ hatch_item: it.hatch_item, quantity: it.quantity || "0" })),
    }),
  },

  // Tray Setting — one line per setter loaded; the website refuses one with none.
  "hatchery-tray-settings": {
    resourceKey: "hatchery-tray-settings",
    title: "Tray Setting",
    savePath: "/hatchery/tray-settings/save",
    itemTitle: "Setter Lines",
    itemNoun: "Line",
    header: [
      { name: "hatchery", label: "Hatchery", type: "select", required: true,
        optionsPath: "/hatchery/hatcheries/", optionLabelKeys: ["hatchery_name"] },
      { ...fDate(), name: "setting_date", label: "Setting Date" },
      { ...fLater("transfer_date", "Transfer Date"), half: true },
      { ...fLater("hatch_date", "Hatch Date"), half: true },
      { name: "setting_time", label: "Setting Time", type: "time" },
      fText("loaded_by", "Loaded By"),
      { name: "grading", label: "Grading No.", type: "select", required: true,
        optionsPath: "/hatchery/egg-gradings/", optionLabelKeys: ["transaction_no"] },
    ],
    itemFields: [
      { ...fSupplier(false), label: "Supplier / Batch" },
      { name: "setter", label: "Setter No.", type: "select", required: true,
        optionsPath: "/hatchery/setters/", optionLabelKeys: ["setter_no", "hatchery_label"] },
      { ...fItem(), required: false },
      { ...fDec("no_trays", "No. of Trays"), half: true },
      { ...fDec("tray_size", "Tray Size"), half: true },
      fDec("eggs_set", "No. of Eggs Set"),
      { ...fDec("avg_weight", "Avg. Wt."), half: true },
      { ...fDec("expected_chicks", "Expected Chicks"), half: true },
    ],
    // Trays x tray size, until somebody types their own figure.
    compute: (row): Record<string, string> => {
      const auto = String((Number(row.no_trays) || 0) * (Number(row.tray_size) || 0) || "");
      const untouched = !row.eggs_set || row.eggs_set === row.eggs_auto;
      return untouched ? { eggs_set: auto, eggs_auto: auto } : { eggs_auto: auto };
    },
    build: (h, items) => ({
      hatchery: h.hatchery || null,
      grading: h.grading || null,
      setting_date: h.setting_date,
      // Left empty, the server counts 18 and 21 days on, as the website does.
      transfer_date: h.transfer_date || null,
      hatch_date: h.hatch_date || null,
      setting_time: h.setting_time || null,
      loaded_by: h.loaded_by || "",
      lines: items
        .filter((it) => has(it.setter))
        .map((it) => ({
          supplier: it.supplier || null,
          setter: it.setter,
          item: it.item || null,
          no_trays: it.no_trays || "",
          tray_size: it.tray_size || "",
          total_eggs: String((Number(it.no_trays) || 0) * (Number(it.tray_size) || 0)),
          broken: it.broken || "0",
          damaged: it.damaged || "0",
          eggs_set: it.eggs_set || "0",
          avg_weight: it.avg_weight || "0",
          expected_chicks: it.expected_chicks || "0",
        })),
    }),
  },
} satisfies Record<string, DocConfig>);

export const WAREHOUSE_OPTIONS_PATH = WAREHOUSE_PATH;
export const FARM_OPTIONS_PATH = FARM_PATH;
export const BATCH_OPTIONS_PATH = BATCH_PATH;

/** Whether a resource is authored via the document (header+items) form. */
export function isDocumentForm(resourceKey: string): boolean {
  return resourceKey in DOCUMENTS;
}
