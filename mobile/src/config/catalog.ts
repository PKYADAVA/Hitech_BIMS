/**
 * Resource catalog — the single source of truth that maps the web app's
 * broiler & hatchery modules onto the mobile API.
 *
 * Each entry declares how a resource is listed (icon, accent, the card view for
 * one row) and searched. List + detail screens are fully generic and read from
 * here, so adding a screen is a config entry — no new component.
 *
 * FKs come back from the `__all__` serializers as raw ids (no `_name` fields),
 * so cards lead with each record's own rich scalar data (numbers, dates,
 * amounts) — the meaningful, self-contained parts of a transaction.
 */
import { Row } from "@/api/types";
import { BadgeTone } from "@/components/ui";
import { colors } from "@/theme";
import { formatDate, formatDateTime, formatMoney, formatNumber, joinParts, pick } from "@/utils/format";
import { birdReceiptCard } from "./birdReceiptCard";
import { gcPaymentCard, gcSettlementCard } from "./gcCards";
import {
  chickReceiptCard, chickSaleCard, deliveryChallanCard, eggGradingCard, eggPurchaseCard,
  hatchEntryCard, traySettingCard,
} from "./hatcheryCards";
import {
  chicksPurchaseCard, generalPurchaseCard, supplierCard, supplierNoteCard, supplierPaymentCard,
} from "./purchaseCards";
import { customerCard, customerNoteCard, salesInvoiceCard, salesReceiptCard } from "./salesCards";
import { dailyEntryCard } from "./dailyEntryCard";
import { medicineCard } from "./medicineCard";
import { farmCaptureCard } from "./farmCaptureCard";
import { setupRequestCard } from "./setupRequestCard";
import { birdSaleCard } from "./birdSaleCard";
import { chicksPlacementCard } from "./chicksPlacementCard";

export type ModuleKey =
  | "broiler"
  | "hatchery"
  | "sms"
  | "account"
  | "inventory"
  | "sales"
  | "purchase"
  | "hr"
  | "user"
  | "change_requests";

export interface CardView {
  title: string;
  subtitle?: string;
  trailing?: { value: string; caption?: string };
  badge?: { label: string; tone: BadgeTone };
  /** Further filled-in values, each under its column header, two to a row. */
  fields?: CardField[];
  /** The record's numbers, side by side in one tinted strip. */
  figures?: [label: string, value: string][];
  /** Uploaded pictures, shown as thumbnails; anything else (a PDF) as a file to open. */
  pictures?: { url: string; label: string }[];
}

export interface PlaceFilter {
  param: "branch" | "farm" | "warehouse" | "status" | "category" | "module";
  label: string;
  all: string;
}

export interface CardField {
  label: string;
  value: string;
}

/** A child collection shown inside a parent's detail (line items), filtered by FK. */
export interface ChildConfig {
  resourceKey: string;
  fkParam: string; // e.g. "egg_purchase" → /child/?egg_purchase=<parentId>
}

export interface ResourceConfig {
  key: string;
  module: ModuleKey;
  path: string;
  /**
   * Open this screen instead of the generic list, for a register the generic
   * one cannot draw — figures above the rows, filters that are not a search
   * box. The tile, its place in the hub and its matrix gating are unchanged:
   * only what it opens differs.
   */
  nativeScreen?: string;
  /**
   * A register the phone only reads: the server refuses every write on it, so
   * no Add / Edit / Delete is offered whatever the user's permissions say.
   */
  readOnly?: boolean;
  /** The server takes no delete here, so none is offered. */
  noDelete?: boolean;
  title: string; // plural, e.g. "Daily Entries"
  singular: string;
  /**
   * Field to offer a From/To range on, above the list. Registers people look
   * up by *when* rather than by name — a day's trips, a month's — want this;
   * a list of masters does not.
   */
  dateField?: string;
  /**
   * What the create button says, when "New" is not the verb. A trip is
   * started, not added — the register's button is the instruction for how a
   * supervisor begins their day.
   */
  createLabel?: string;
  icon: string;
  accent: string;
  emptyMessage: string;
  searchKeys: string[];
  card: (row: Row) => CardView;
  /**
   * The register has the web's filter bar: the server answers from_date,
   * to_date, the place and search, and this names where the years and places
   * come from. Without it only the dates go to the server.
   */
  filterOptionsPath?: string;
  /** The places the web bar filters by: each one's query name and heading. */
  placeFilters?: PlaceFilter[];
  /** The WhatsApp document type behind the register's send button. */
  whatsappModule?: string;
  /** The web tab whose Print tick offers Print and Share on this list's cards. */
  printTab?: string;
  children?: ChildConfig[];
  /**
   * Collapse the list into groups instead of one card per record.
   *
   * For feeds where a row is one day of a longer thing — a flock's daily
   * entries — a flat list is a wall of near-identical cards. The web list
   * groups the same way and opens a group to reveal its days.
   */
  group?: {
    /** Rows sharing this key belong together. */
    key: (row: Row) => string;
    /** Heading for the group, taken from any one of its rows. */
    title: (row: Row) => string;
    /** Line under the heading, given the group's rows newest-last. */
    subtitle?: (rows: Row[]) => string;
  };
}

export interface ModuleSection {
  title: string;
  resourceKeys: string[];
}

/** A report the module exposes — a tile in the hub that opens a data report. */
export interface ReportLink {
  key: string;
  title: string;
  icon: string;
  /**
   * The mobile JSON API path (/reports/...), for the native card-summary
   * screen — ReportScreen. A handful of reports still carry this, kept from
   * before every report got a web page to link to instead, but it's unused
   * dead weight now: reportTarget() always prefers `webReportName` when both
   * are set. Only matters for a report with no web page of its own at all —
   * none currently exist (the one that was, Mortality Trend, was removed
   * from this list rather than left stuck on the native summary).
   */
  path?: string;
  /** A hub section to sit in instead of "Reports", by its title (e.g. "Attendance"). */
  section?: string;
  /**
   * The Django URL name of this report's full web page — what opening this
   * report sends to /api/v1/mobile-report-link (see reportTarget()). Matches
   * user.views.MOBILE_REPORT_URL_NAMES exactly. Every report in this list
   * has one; this is only optional to keep `path`-only entries type-valid if
   * a native-only report ever needs adding back.
   */
  webReportName?: string;
  /**
   * A native screen to open instead of a report. Used by Map & Route, which
   * is not a report at all: it is the round a supervisor is driving, and it
   * needs the phone's GPS for its check-ins, which a web page in the in-app
   * browser cannot reach.
   */
  nativeScreen?: string;
}

/** A tool the module exposes — a hub tile that opens a bespoke screen route. */
export interface HubTool {
  key: string;
  title: string;
  icon: string;
  screen: "ManageAccess" | "SmsTransaction" | "SecurityDevices" | "SecurityRules" | "SecurityPolicy";
  /** The section it sits in, and the web tab that opens it; without them, Tools. */
  section?: string;
  tab?: string;
  /** Other web tabs any one of which opens it too. */
  orTabs?: string[];
}

export interface ModuleConfig {
  key: ModuleKey;
  title: string;
  tagline: string;
  icon: string;
  color: string;
  colorLight: string;
  sections: ModuleSection[];
  reports?: ReportLink[];
  tools?: HubTool[];
}

/* ----------------------------- Broiler ---------------------------------- */

const B = colors.broiler;

/** The place boxes over the web's farm-entry registers. */
const FARM_ENTRY_FILTERS: PlaceFilter[] = [
  { param: "status", label: "Status", all: "All" },
  { param: "farm", label: "Farm", all: "All Farms" },
  { param: "branch", label: "Branch", all: "All Branches" },
];

const broilerResources: ResourceConfig[] = [
  {
    key: "broiler-daily-entries",
    module: "broiler",
    path: "/broiler/daily-entries/",
    title: "Daily Entries",
    singular: "Daily Entry",
    icon: "calendar-today",
    accent: B,
    emptyMessage: "No daily entries yet.",
    dateField: "date",
    searchKeys: ["entry_no", "remarks"],
    // Grouped by batch, falling back to the farm when a row has none — the
    // same key the web list groups on, so both read the same way.
    group: {
      key: (r) => (r.batch ? `batch-${r.batch}` : `farm-${r.farm}`),
      title: (r) =>
        joinParts([pick(r, ["farm_label"]), pick(r, ["batch_label"], "No Active Batch")]) ||
        `Entry #${r.id}`,
      subtitle: (rows) => {
        const last = rows[rows.length - 1];
        const days = `${rows.length} ${rows.length === 1 ? "day" : "days"}`;
        const mortality = rows.reduce((t, r) => t + (Number(r.mortality) || 0), 0);
        return joinParts([days, `to ${formatDate(last.date)}`,
          mortality ? `${mortality} mort` : ""]);
      },
    },
    filterOptionsPath: "/broiler/daily-entry-filters",
    placeFilters: FARM_ENTRY_FILTERS,
    card: dailyEntryCard,
  },
  {
    key: "broiler-farm-location-capture",
    module: "broiler",
    path: "/broiler/location-captures/",
    title: "Farm Geo Positioning & Photos",
    singular: "Farm Geo Positioning Capture",
    icon: "map-marker",
    accent: B,
    emptyMessage: "No geo positioning captures yet.",
    dateField: "date",
    searchKeys: ["capture_no", "state", "district", "area"],
    filterOptionsPath: "/broiler/location-capture-filters",
    placeFilters: [
      { param: "farm", label: "Farm", all: "All Farms" },
      { param: "branch", label: "Branch", all: "All Branches" },
    ],
    card: farmCaptureCard,
  },
  {
    key: "broiler-farmer-farm-setup-request",
    module: "broiler",
    path: "/broiler/farmer-farm-setup-requests/",
    title: "New Farm Setup Request",
    singular: "Farm Setup Request",
    createLabel: "New Request",
    icon: "account-plus",
    accent: B,
    emptyMessage: "No setup requests yet.",
    searchKeys: ["request_no", "farmer_name", "farm_name"],
    filterOptionsPath: "/broiler/setup-request-filters",
    placeFilters: [{ param: "branch", label: "Branch", all: "All Branches" }],
    card: setupRequestCard,
  },
  {
    key: "broiler-medicine-vaccine",
    module: "broiler",
    path: "/broiler/medicine-vaccine-entries/",
    title: "Medicine & Vaccine",
    singular: "Medicine / Vaccine Entry",
    icon: "needle",
    accent: B,
    emptyMessage: "No medicine / vaccine entries yet.",
    dateField: "date",
    searchKeys: ["entry_no", "remarks"],
    filterOptionsPath: "/broiler/medicine-entry-filters",
    placeFilters: FARM_ENTRY_FILTERS,
    card: medicineCard,
  },
  {
    key: "broiler-bird-sales",
    module: "broiler",
    path: "/broiler/bird-sales/",
    title: "Bird Sales",
    singular: "Bird Sale",
    icon: "truck-delivery",
    accent: B,
    emptyMessage: "No bird sales yet.",
    dateField: "date",
    searchKeys: ["sale_no", "doc_no", "vehicle", "driver"],
    filterOptionsPath: "/broiler/bird-sale-filters",
    placeFilters: [{ param: "branch", label: "Branch", all: "All Branches" }],
    whatsappModule: "bird_sale",
    card: birdSaleCard,
  },
  {
    // Chicks Placement is a Stock Transfer landing on a farm — the register is
    // that same list narrowed the way the web page narrows it, rather than a
    // second table saying the same thing.
    key: "broiler-chicks-placement",
    module: "broiler",
    // Farm-bound *and* chicks: a feed dispatch is also a stock transfer onto
    // a farm, so the destination alone put feed rows on this tab.
    path: "/inventory/stock-transfers/?to_location_type=farm&item_family=chicks",
    title: "Chicks Placement",
    singular: "Chicks Placement",
    icon: "bird",
    accent: B,
    emptyMessage: "No chicks placed yet.",
    dateField: "date",
    searchKeys: ["trnum", "dc_no", "vehicle_no", "driver_name"],
    filterOptionsPath: "/broiler/chicks-placement-filters",
    placeFilters: [
      { param: "branch", label: "Branch", all: "All Branches" },
      { param: "farm", label: "Farm", all: "All Farms" },
      { param: "warehouse", label: "Warehouse", all: "All Warehouses" },
    ],
    card: chicksPlacementCard,
  },
  {
    key: "broiler-sale-receipts",
    module: "broiler",
    path: "/broiler/bird-sale-receipts/",
    title: "Bird Receipt",
    singular: "Bird Receipt",
    createLabel: "Add Receipt",
    icon: "receipt",
    accent: B,
    emptyMessage: "No bird receipts yet.",
    dateField: "date",
    searchKeys: ["receipt_no", "reference_no", "customer_label", "farmer_label"],
    filterOptionsPath: "/broiler/bird-receipt-filters",
    placeFilters: [{ param: "warehouse", label: "Warehouse", all: "All Warehouses" }],
    whatsappModule: "bird_receipt",
    card: birdReceiptCard,
  },
  {
    key: "broiler-farms",
    module: "broiler",
    path: "/broiler/farms/",
    title: "Farms",
    singular: "Farm",
    icon: "tractor",
    accent: B,
    emptyMessage: "No farms found.",
    // The web adds sheds on the farm form; here they are added on the saved farm.
    children: [{ resourceKey: "broiler-sheds", fkParam: "farm" }],
    searchKeys: ["farm_name", "farm_code", "district", "area"],
    card: (r) => ({
      title: pick(r, ["farm_name", "farm_code"], `Farm #${r.id}`),
      subtitle: joinParts([pick(r, ["district"]), pick(r, ["area"]), pick(r, ["line"])]),
      trailing: !isBlank(r.farm_capacity)
        ? { value: formatNumber(r.farm_capacity), caption: "capacity" }
        : undefined,
    }),
  },
  {
    key: "broiler-batches",
    module: "broiler",
    path: "/broiler/batches/",
    // Named as the ERP names it, under Master where the ERP keeps it. The
    // dashboard shortcut still reads "Batch Creation" because that is what the
    // ERP dashboard's own quick action says.
    title: "Broiler Batch",
    singular: "Batch",
    createLabel: "Add New Batch",
    icon: "layers",
    accent: B,
    emptyMessage: "No batches found.",
    searchKeys: ["batch_name", "lot_no", "book_number"],
    card: (r) => ({
      title: pick(r, ["batch_name"], `Batch #${r.id}`),
      subtitle: joinParts([pick(r, ["broiler_farm_label"]), formatDate(r.start_date)]),
      badge: r.is_closed
        ? { label: "Closed", tone: "neutral" }
        : { label: "Active", tone: "success" },
    }),
  },
  {
    key: "broiler-farmers",
    module: "broiler",
    path: "/broiler/farmers/",
    title: "Farmers",
    singular: "Farmer",
    icon: "👨‍🌾",
    accent: B,
    emptyMessage: "No farmers found.",
    searchKeys: ["farmer_name", "mobile_no", "phone_no"],
    card: (r) => ({
      title: pick(r, ["farmer_name"], `Farmer #${r.id}`),
      subtitle: joinParts([pick(r, ["mobile_no", "phone_no"]), pick(r, ["usc"])]),
    }),
  },
  {
    key: "broiler-gc-settlements",
    module: "broiler",
    printTab: "gc_settlement",
    path: "/broiler/gc-settlements/",
    // Named as the website names it.
    title: "Farmer Rearing Charges",
    singular: "Rearing Charges",
    createLabel: "Add Rearing Charges",
    // Correcting and deleting a saved one stay on the website.
    noDelete: true,
    icon: "file-document-outline",
    accent: B,
    emptyMessage: "No settlements yet.",
    dateField: "gc_date",
    searchKeys: ["settlement_code", "farm_label", "batch_label", "grade"],
    filterOptionsPath: "/broiler/gc-settlement-filters",
    placeFilters: [{ param: "branch", label: "Branch", all: "All Branches" }],
    card: gcSettlementCard,
  },
  {
    key: "broiler-gc-payments",
    module: "broiler",
    path: "/broiler/gc-payments/",
    title: "GC Payment",
    singular: "GC Payment",
    icon: "cash-multiple",
    accent: B,
    emptyMessage: "No GC payments yet.",
    dateField: "date",
    searchKeys: ["payment_no", "narration", "farm_summary", "reference_summary"],
    filterOptionsPath: "/broiler/gc-payment-filters",
    placeFilters: [{ param: "branch", label: "Branch", all: "All Branches" }],
    card: gcPaymentCard,
    children: [{ resourceKey: "broiler-gc-payment-lines", fkParam: "payment" }],
  },
  {
    key: "broiler-gc-payment-lines",
    module: "broiler",
    path: "/broiler/gc-payment-lines/",
    title: "Payments to Farmers",
    singular: "Payment Line",
    icon: "cash",
    accent: B,
    emptyMessage: "No lines.",
    searchKeys: [],
    card: (r) => ({
      title: pick(r, ["farm_label"], `Line #${r.id}`),
      subtitle: joinParts([
        pick(r, ["pay_type"]),
        pick(r, ["mode"]),
        pick(r, ["batch_label"]),
      ]),
      trailing: !isBlank(r.amount) ? { value: formatMoney(r.amount) } : undefined,
    }),
  },
  {
    key: "broiler-farmer-groups",
    module: "broiler",
    path: "/broiler/farmer-groups/",
    title: "Farmer Groups",
    singular: "Farmer Group",
    icon: "account-group",
    accent: B,
    emptyMessage: "No farmer groups found.",
    searchKeys: ["code", "description"],
    card: (r) => ({
      title: pick(r, ["code", "description"], `Group #${r.id}`),
      subtitle: pick(r, ["description"]),
      badge: activeBadge(r),
    }),
  },
  {
    key: "broiler-sheds",
    module: "broiler",
    path: "/broiler/sheds/",
    title: "Farm Sheds",
    singular: "Farm Shed",
    icon: "warehouse",
    accent: B,
    emptyMessage: "No sheds found.",
    searchKeys: ["shed_code", "shed_name", "shed_type"],
    card: (r) => ({
      title: pick(r, ["shed_name", "shed_code"], `Shed #${r.id}`),
      subtitle: joinParts([pick(r, ["shed_type"]), pick(r, ["unit_no"]) && `Unit ${pick(r, ["unit_no"])}`]),
      trailing: !isBlank(r.sq_feet) ? { value: formatNumber(r.sq_feet), caption: "sq ft" } : undefined,
    }),
  },
  {
    key: "broiler-regions",
    module: "broiler",
    path: "/broiler/regions/",
    title: "Regions",
    singular: "Region",
    icon: "map-marker-radius",
    accent: B,
    emptyMessage: "No regions found.",
    searchKeys: ["code", "description"],
    card: (r) => ({
      title: pick(r, ["code", "description"], `Region #${r.id}`),
      subtitle: pick(r, ["description"]),
      badge: activeBadge(r),
    }),
  },
  {
    key: "broiler-branches",
    module: "broiler",
    path: "/broiler/branches/",
    title: "Branches",
    singular: "Branch",
    icon: "source-branch",
    accent: B,
    emptyMessage: "No branches found.",
    searchKeys: ["code", "branch_name", "prefix"],
    card: (r) => ({
      title: pick(r, ["branch_name", "code"], `Branch #${r.id}`),
      subtitle: joinParts([pick(r, ["code"]), pick(r, ["prefix"]) && `Prefix ${pick(r, ["prefix"])}`]),
      badge: activeBadge(r),
    }),
  },
  {
    key: "broiler-lines",
    module: "broiler",
    path: "/broiler/lines/",
    title: "Broiler Lines",
    singular: "Broiler Line",
    icon: "map-marker",
    accent: B,
    emptyMessage: "No lines found.",
    searchKeys: ["code", "description"],
    card: (r) => ({
      title: pick(r, ["code", "description"], `Line #${r.id}`),
      subtitle: pick(r, ["description"]),
      badge: activeBadge(r),
    }),
  },
  {
    key: "broiler-supervisors",
    module: "broiler",
    path: "/broiler/supervisors/",
    title: "Supervisors",
    singular: "Supervisor",
    icon: "account-tie",
    accent: B,
    emptyMessage: "No supervisors found.",
    searchKeys: ["name", "phone_no", "email"],
    card: (r) => ({
      title: pick(r, ["name"], `Supervisor #${r.id}`),
      subtitle: joinParts([pick(r, ["phone_no"]), pick(r, ["email"])]),
    }),
  },
  {
    key: "broiler-breeds",
    module: "broiler",
    path: "/broiler/breeds/",
    title: "Breeds",
    singular: "Breed",
    icon: "dna",
    accent: B,
    emptyMessage: "No breeds found.",
    searchKeys: ["code", "description"],
    card: (r) => ({
      title: pick(r, ["code", "description"], `Breed #${r.id}`),
      subtitle: pick(r, ["description"]),
      badge: activeBadge(r),
    }),
  },
  {
    key: "broiler-breed-standards",
    module: "broiler",
    path: "/broiler/breed-standards/",
    title: "Breed Standards",
    singular: "Breed Standard",
    icon: "chart-line",
    accent: B,
    emptyMessage: "No breed standards found.",
    searchKeys: ["code"],
    card: (r) => ({
      title: joinParts([pick(r, ["code"], `Standard #${r.id}`), !isBlank(r.age) ? `Age ${formatNumber(r.age)}` : ""]),
      subtitle: joinParts([
        !isBlank(r.body_weight) ? `${formatNumber(r.body_weight)} g` : "",
        !isBlank(r.feed_intake) ? `Feed ${formatNumber(r.feed_intake)}` : "",
      ]),
      trailing: !isBlank(r.fcr) ? { value: formatNumber(r.fcr), caption: "fcr" } : undefined,
    }),
  },
  {
    key: "broiler-diseases",
    module: "broiler",
    path: "/broiler/diseases/",
    title: "Diseases",
    singular: "Disease",
    icon: "virus",
    accent: B,
    emptyMessage: "No diseases found.",
    searchKeys: ["disease_code", "disease_name", "symptoms"],
    card: (r) => ({
      title: pick(r, ["disease_name", "disease_code"], `Disease #${r.id}`),
      subtitle: joinParts([pick(r, ["disease_code"]), formatDate(r.diagnosed_date)]),
    }),
  },
  {
    key: "broiler-bird-categories",
    module: "broiler",
    path: "/broiler/bird-categories/",
    title: "Bird Category",
    singular: "Bird Category",
    icon: "shape-outline",
    accent: B,
    emptyMessage: "No bird categories found.",
    searchKeys: ["name"],
    card: (r) => ({
      title: pick(r, ["name"], `Category #${r.id}`),
      badge: activeBadge(r),
    }),
  },
  {
    key: "broiler-feed-phases",
    module: "broiler",
    path: "/broiler/feed-phase-masters/",
    title: "Feed Phase Master",
    singular: "Feed Phase Program",
    icon: "silo",
    accent: B,
    emptyMessage: "No feed programs found.",
    searchKeys: ["program", "description"],
    card: (r) => ({
      title: pick(r, ["program"], `Program #${r.id}`),
      subtitle: joinParts([
        pick(r, ["bird_category_label"]),
        pick(r, ["breed_label"]),
        !isBlank(r.effective_from) ? `from ${formatDate(r.effective_from)}` : "",
        !isBlank(r.effective_to) ? `to ${formatDate(r.effective_to)}` : "",
      ]),
      badge:
        String(r.status ?? "") === "inactive"
          ? { label: "Inactive", tone: "neutral" }
          : { label: "Active", tone: "success" },
    }),
    children: [{ resourceKey: "broiler-feed-phase-lines", fkParam: "master" }],
  },
  // Phases of a feed program — rendered inside the program's detail.
  {
    key: "broiler-feed-phase-lines",
    module: "broiler",
    path: "/broiler/feed-phase-lines/",
    title: "Feed Phases",
    singular: "Feed Phase",
    icon: "silo",
    accent: B,
    emptyMessage: "No phases yet.",
    searchKeys: ["phase_code"],
    card: (r) => ({
      title: pick(r, ["feed_item_label", "phase_code"], `Phase #${r.id}`),
      subtitle: joinParts([
        !isBlank(r.from_age)
          ? isBlank(r.to_age) || Number(r.to_age) === 0
            ? `Day ${r.from_age} & above`
            : `Day ${r.from_age}–${r.to_age}`
          : "",
        pick(r, ["phase_code"]),
      ]),
      trailing: !isBlank(r.max_feed_qty)
        ? { value: formatNumber(r.max_feed_qty), caption: "max feed" }
        : undefined,
      badge:
        String(r.status ?? "") === "inactive" ? { label: "Inactive", tone: "neutral" } : undefined,
    }),
  },
  {
    key: "broiler-growing-charges",
    module: "broiler",
    path: "/broiler/growing-charges/",
    title: "Growing Charges",
    singular: "Growing Charge Scheme",
    icon: "hand-coin",
    accent: B,
    emptyMessage: "No growing charge schemes found.",
    searchKeys: ["scheme_code", "schema_name"],
    card: (r) => ({
      title: pick(r, ["schema_name", "scheme_code"], `Scheme #${r.id}`),
      subtitle: joinParts([pick(r, ["scheme_code"]), rangeText(r.from_date, r.to_date)]),
    }),
  },
];

/* ----------------------------- Hatchery --------------------------------- */

const H = colors.hatchery;

/** Environmental-monitoring alert codes, as the web's Alerts page words them. */
const ENV_ALERT_TYPES: Record<string, string> = {
  temp_high: "Temperature High",
  temp_low: "Temperature Low",
  humidity_high: "Humidity High",
  humidity_low: "Humidity Low",
  battery_low: "Battery Low",
  sensor_offline: "Sensor Offline",
  hub_offline: "Hub Offline",
};

/** Hub / sensor link state. An inactive device is polled by nobody, so say so first. */
const connectionBadge = (r: Row): { label: string; tone: BadgeTone } => {
  if (r.is_active === false) return { label: "Inactive", tone: "neutral" };
  const st = String(r.status ?? "").toLowerCase();
  if (st === "online") return { label: "Online", tone: "success" };
  if (st === "offline") return { label: "Offline", tone: "danger" };
  if (st === "error") return { label: "Error", tone: "danger" };
  return { label: "Unknown", tone: "neutral" };
};

const hatcheryResources: ResourceConfig[] = [
  {
    key: "hatchery-egg-purchases",
    module: "hatchery",
    path: "/hatchery/egg-purchases/",
    title: "Egg Purchases",
    singular: "Egg Purchase",
    icon: "basket",
    accent: H,
    emptyMessage: "No egg purchases yet.",
    dateField: "date",
    searchKeys: ["transaction_no", "dc_no", "supplier_label", "item_names", "vehicle", "driver"],
    card: eggPurchaseCard,
    children: [{ resourceKey: "hatchery-egg-purchase-items", fkParam: "egg_purchase" }],
  },
  {
    key: "hatchery-egg-gradings",
    module: "hatchery",
    path: "/hatchery/egg-gradings/",
    title: "Egg Grading",
    singular: "Egg Grading",
    icon: "layers",
    accent: H,
    emptyMessage: "No egg gradings yet.",
    dateField: "date",
    searchKeys: ["transaction_no", "item_code", "storage_location_label"],
    card: eggGradingCard,
  },
  {
    key: "hatchery-delivery-challans",
    module: "hatchery",
    whatsappModule: "dispatch",
    printTab: "delivery_challan_list",
    path: "/hatchery/delivery-challans/",
    title: "Delivery Challans",
    singular: "Delivery Challan",
    icon: "truck",
    accent: H,
    emptyMessage: "No delivery challans yet.",
    dateField: "date",
    searchKeys: ["challan_no", "customer_label", "vehicle_no", "driver_name", "eway_bill_no"],
    card: deliveryChallanCard,
    children: [{ resourceKey: "hatchery-delivery-challan-items", fkParam: "challan" }],
  },
  {
    key: "hatchery-hatch-entries",
    module: "hatchery",
    path: "/hatchery/hatch-entries/",
    title: "Hatch Entries",
    singular: "Hatch Entry",
    icon: "bird",
    accent: H,
    emptyMessage: "No hatch entries yet.",
    dateField: "hatch_date",
    searchKeys: ["transaction_no", "setting_no", "hatchery_name", "remarks"],
    card: hatchEntryCard,
  },
  {
    key: "hatchery-chick-sales",
    module: "hatchery",
    whatsappModule: "sales",
    printTab: "chick_sale_list",
    path: "/hatchery/chick-sales/",
    title: "Chick Sales",
    singular: "Chick Sale",
    icon: "cash-register",
    accent: H,
    emptyMessage: "No chick sales yet.",
    dateField: "date",
    searchKeys: ["bill_no", "dc_no", "customer_label", "item_names", "vehicle", "driver"],
    card: chickSaleCard,
    children: [{ resourceKey: "hatchery-chick-sale-items", fkParam: "sale" }],
  },
  {
    key: "hatchery-chick-sale-receipts",
    module: "hatchery",
    whatsappModule: "chick_receipt",
    path: "/hatchery/chick-sale-receipts/",
    title: "Chick Receipt",
    singular: "Chick Receipt",
    icon: "receipt",
    accent: H,
    emptyMessage: "No receipts yet.",
    dateField: "date",
    searchKeys: ["receipt_no", "reference_no", "customer_label"],
    card: chickReceiptCard,
  },
  {
    key: "hatchery-hatch-settings",
    module: "hatchery",
    path: "/hatchery/hatch-settings/",
    // Named "Hatch Register" to match the web's Transactions tab and page
    // title exactly — the model is HatchSetting, but nothing user-facing
    // should say "Settings" for what the ERP calls the Hatch Register.
    title: "Hatch Register",
    singular: "Hatch Register",
    icon: "egg",
    accent: H,
    emptyMessage: "No hatch registers yet.",
    dateField: "setting_date",
    searchKeys: ["setting_no", "batch_flock_no", "supplier_name"],
    card: (r) => ({
      title: pick(r, ["setting_no"], `Setting #${r.id}`),
      // Same columns the web register leads with, beyond Setting No and
      // Batch — who supplied the eggs and when they were set.
      subtitle: joinParts([
        pick(r, ["supplier_name"]),
        formatDate(r.setting_date),
        pick(r, ["batch_flock_no"]),
      ]),
      trailing: !isBlank(r.total_saleable_chicks)
        ? { value: formatNumber(r.total_saleable_chicks), caption: "saleable" }
        : undefined,
      // Hatch % is the one figure the web register's own colour scheme
      // singles out (its own column, no others toned) — green once it
      // clears the 65% floor the form's own target line quotes, amber short
      // of it.
      badge: !isBlank(r.hatch_percent)
        ? { label: `${r.hatch_percent}% hatch`, tone: Number(r.hatch_percent) >= 65 ? "success" : "warning" }
        : undefined,
    }),
  },
  {
    key: "hatchery-tray-settings",
    module: "hatchery",
    path: "/hatchery/tray-settings/",
    title: "Tray Settings",
    singular: "Tray Setting",
    icon: "grid",
    accent: H,
    emptyMessage: "No tray settings yet.",
    dateField: "setting_date",
    searchKeys: ["setting_no", "grading_no", "supplier_names", "loaded_by"],
    card: traySettingCard,
  },
  {
    key: "hatchery-expenses",
    module: "hatchery",
    path: "/hatchery/expenses/",
    title: "Hatchery Expenses",
    singular: "Hatchery Expense",
    icon: "file-document-outline",
    accent: H,
    emptyMessage: "No expenses yet.",
    dateField: "date",
    searchKeys: ["stage"],
    card: (r) => ({
      title: pick(r, ["expense_type_label", "stage"], `Expense #${r.id}`),
      subtitle: joinParts([pick(r, ["hatchery_label"]), pick(r, ["stage"]), formatDate(r.date)]),
      trailing: !isBlank(r.amount) ? { value: formatMoney(r.amount) } : undefined,
    }),
  },
  {
    key: "hatchery-hatcheries",
    module: "hatchery",
    path: "/hatchery/hatcheries/",
    title: "Hatcheries",
    singular: "Hatchery",
    icon: "bird",
    accent: H,
    emptyMessage: "No hatcheries found.",
    searchKeys: ["hatchery_name", "owner_name", "state"],
    card: (r) => ({
      title: pick(r, ["hatchery_name"], `Hatchery #${r.id}`),
      subtitle: joinParts([pick(r, ["owner_name"]), pick(r, ["operation_type"])]),
      badge: activeBadge(r),
    }),
  },
  {
    key: "hatchery-setters",
    module: "hatchery",
    path: "/hatchery/setters/",
    title: "Setters",
    singular: "Setter",
    icon: "layers",
    accent: H,
    emptyMessage: "No setters found.",
    searchKeys: ["setter_no"],
    card: (r) => ({
      title: pick(r, ["setter_no"], `Setter #${r.id}`),
      subtitle: pick(r, ["hatchery_label"]),
      trailing: !isBlank(r.capacity)
        ? { value: formatNumber(r.capacity), caption: "cap" }
        : undefined,
      badge: activeBadge(r),
    }),
  },
  {
    key: "hatchery-hatchers",
    module: "hatchery",
    path: "/hatchery/hatchers/",
    title: "Hatchers",
    singular: "Hatcher",
    icon: "thermometer-high",
    accent: H,
    emptyMessage: "No hatchers found.",
    searchKeys: ["hatcher_no"],
    card: (r) => ({
      title: pick(r, ["hatcher_no"], `Hatcher #${r.id}`),
      subtitle: pick(r, ["hatchery_label"]),
      trailing: !isBlank(r.capacity)
        ? { value: formatNumber(r.capacity), caption: "cap" }
        : undefined,
      badge: activeBadge(r),
    }),
  },
  {
    key: "env-hubs",
    module: "hatchery",
    readOnly: true,
    path: "/environmental/hubs/",
    title: "Hubs",
    singular: "Hub",
    icon: "router-wireless",
    accent: H,
    emptyMessage: "No hubs found.",
    searchKeys: ["name", "alias", "ip_address", "device_id"],
    card: (r) => ({
      title: pick(r, ["name", "alias"], `Hub #${r.id}`),
      subtitle: joinParts([pick(r, ["ip_address"]), pick(r, ["model"])]),
      badge: connectionBadge(r),
    }),
  },
  {
    key: "env-sensors",
    module: "hatchery",
    readOnly: true,
    path: "/environmental/sensors/",
    title: "Sensors",
    singular: "Sensor",
    icon: "thermometer",
    accent: H,
    emptyMessage: "No sensors found.",
    searchKeys: ["alias", "device_id", "serial_number"],
    card: (r) => ({
      title: pick(r, ["alias", "device_id"], `Sensor #${r.id}`),
      subtitle: joinParts([
        pick(r, ["hub_label"]),
        pick(r, ["setter_label"]),
        !isBlank(r.humidity_pct) ? `${formatNumber(r.humidity_pct)}% humidity` : "",
        !isBlank(r.battery_pct) ? `${formatNumber(r.battery_pct)}% battery` : "",
      ]),
      trailing: !isBlank(r.temperature_c)
        ? { value: `${formatNumber(r.temperature_c)} °C`, caption: "now" }
        : undefined,
      badge: connectionBadge(r),
    }),
  },
  {
    key: "env-alerts",
    module: "hatchery",
    readOnly: true,
    path: "/environmental/alerts/",
    title: "Alerts",
    singular: "Alert",
    icon: "bell-alert",
    accent: H,
    emptyMessage: "No alerts. Every room is within its limits.",
    searchKeys: ["message", "alert_type"],
    card: (r) => ({
      title: pick(r, ["message"], `Alert #${r.id}`),
      subtitle: joinParts([
        ENV_ALERT_TYPES[String(r.alert_type)] ?? pick(r, ["alert_type"]),
        formatDateTime(r.triggered_at),
      ]),
      badge: r.resolved_at
        ? { label: "Resolved", tone: "success" }
        : r.is_acknowledged
        ? { label: "Acknowledged", tone: "warning" }
        : { label: "Open", tone: "danger" },
    }),
  },
  {
    key: "hatchery-expense-types",
    module: "hatchery",
    path: "/hatchery/expense-types/",
    title: "Expense Types",
    singular: "Expense Type",
    icon: "tag-multiple",
    accent: H,
    emptyMessage: "No expense types found.",
    searchKeys: ["name"],
    card: (r) => ({
      title: pick(r, ["name"], `Type #${r.id}`),
      badge: activeBadge(r),
    }),
  },
  {
    key: "hatchery-change-requests",
    // Filed under its own module, not Hatchery: a request is raised against
    // any transaction, and the resource key keeps the "hatchery-" prefix only
    // because the API path does.
    module: "change_requests",
    path: "/hatchery/change-requests/",
    title: "Change Requests",
    singular: "Change Request",
    icon: "📝",
    accent: H,
    emptyMessage: "No change requests.",
    searchKeys: ["object_label", "module"],
    card: (r) => ({
      title: pick(r, ["object_label"], `Request #${r.id}`),
      subtitle: joinParts([pick(r, ["module"]), pick(r, ["action"])]),
      badge: changeStatusBadge(r),
    }),
  },
  // --- Line items (rendered inside their parent's detail, not in the hub) ---
  {
    key: "hatchery-egg-purchase-items",
    module: "hatchery",
    path: "/hatchery/egg-purchase-items/",
    title: "Purchase Items",
    singular: "Purchase Item",
    icon: "🥚",
    accent: H,
    emptyMessage: "No line items.",
    searchKeys: [],
    card: (r) => ({
      title: pick(r, ["item_label"], `Item #${r.id}`),
      subtitle: joinParts([
        !isBlank(r.rcv_qty) ? `Rcv ${formatNumber(r.rcv_qty)}` : "",
        !isBlank(r.rate) ? `@ ${formatMoney(r.rate)}` : "",
      ]),
      trailing: !isBlank(r.total_amount) ? { value: formatMoney(r.total_amount) } : undefined,
    }),
  },
  {
    key: "hatchery-chick-sale-items",
    module: "hatchery",
    path: "/hatchery/chick-sale-items/",
    title: "Sale Items",
    singular: "Sale Item",
    icon: "🐥",
    accent: H,
    emptyMessage: "No line items.",
    searchKeys: [],
    card: (r) => ({
      title: pick(r, ["item_label"], `Item #${r.id}`),
      subtitle: joinParts([
        !isBlank(r.sale_qty) ? `Qty ${formatNumber(r.sale_qty)}` : "",
        !isBlank(r.sale_rate) ? `@ ${formatMoney(r.sale_rate)}` : "",
      ]),
      trailing: !isBlank(r.amount) ? { value: formatMoney(r.amount) } : undefined,
    }),
  },
  {
    key: "hatchery-delivery-challan-items",
    module: "hatchery",
    path: "/hatchery/delivery-challan-items/",
    title: "Challan Items",
    singular: "Challan Item",
    icon: "📦",
    accent: H,
    emptyMessage: "No line items.",
    searchKeys: [],
    card: (r) => ({
      title: pick(r, ["item_label"], `Item #${r.id}`),
      subtitle: joinParts([
        !isBlank(r.quantity) ? `Qty ${formatNumber(r.quantity)}` : "",
        !isBlank(r.price) ? `@ ${formatMoney(r.price)}` : "",
      ]),
      trailing: !isBlank(r.amount) ? { value: formatMoney(r.amount) } : undefined,
    }),
  },
];

/* ------------------------------- SMS ------------------------------------ */

const S = colors.sms;

/** Map an SMS message status to a badge tone. */
function whatsappStatusBadge(r: Row): CardView["badge"] {
  const status = String(r.status ?? "").toLowerCase();
  if (!status) return undefined;
  const tone: BadgeTone = /deliver|read|sent/.test(status)
    ? "success"
    : /fail|invalid/.test(status)
    ? "danger"
    : /queue|unknown/.test(status)
    ? "warning"
    : "neutral";
  return { label: status.charAt(0).toUpperCase() + status.slice(1), tone };
}

function smsStatusBadge(r: Row): CardView["badge"] {
  const status = String(r.status ?? "").toLowerCase();
  if (!status) return undefined;
  const tone: BadgeTone = /deliver|sent|success/.test(status)
    ? "success"
    : /fail|error|reject/.test(status)
    ? "danger"
    : /pending|queue|submit/.test(status)
    ? "warning"
    : "neutral";
  return { label: String(r.status), tone };
}

/** The names a template fills, as one line. */
const nameList = (names: unknown) =>
  Array.isArray(names) && names.length ? names.join(", ") : "none";

const smsResources: ResourceConfig[] = [
  {
    key: "sms-templates",
    module: "sms",
    path: "/sms/templates/",
    title: "SMS Templates",
    singular: "SMS Template",
    icon: "message-text",
    accent: S,
    emptyMessage: "No SMS templates found.",
    searchKeys: ["key", "name", "module", "transaction"],
    // The web list's Module filter.
    filterOptionsPath: "/sms/template-options",
    placeFilters: [{ param: "module", label: "Module", all: "All modules" }],
    card: (r) => ({
      title: pick(r, ["name", "key"], `Template #${r.id}`),
      subtitle: pick(r, ["key"]),
      badge: activeBadge(r),
      // The web list's columns.
      fields: [
        { label: "Module", value: pick(r, ["module_label", "module"]) },
        { label: "Transaction", value: pick(r, ["transaction_label"]) || "All / Generic" },
        { label: "Placeholders", value: nameList(r.placeholders) },
        { label: "DLT ID", value: pick(r, ["dlt_template_id"]) || "-" },
        { label: "Updated", value: formatDateTime(r.updated_at) },
      ],
    }),
  },
  {
    key: "sms-messages",
    module: "sms",
    path: "/sms/messages/",
    title: "SMS History",
    singular: "SMS Message",
    nativeScreen: "SmsHistory",
    icon: "history",
    accent: S,
    emptyMessage: "No SMS sent yet.",
    searchKeys: ["party_name", "mobile", "document_no", "template_name"],
    card: (r) => ({
      title: pick(r, ["party_name", "mobile"], `Message #${r.id}`),
      subtitle: joinParts([pick(r, ["mobile"]), pick(r, ["document_no"]), pick(r, ["module"])]),
      badge: smsStatusBadge(r),
    }),
  },
  {
    key: "whatsapp-templates",
    module: "sms",
    path: "/whatsapp/templates/",
    title: "WhatsApp Templates",
    singular: "WhatsApp Template",
    icon: "whatsapp",
    accent: S,
    emptyMessage: "No WhatsApp templates found.",
    searchKeys: ["key", "name", "module", "transaction", "template_name"],
    // The web list's Module filter.
    filterOptionsPath: "/whatsapp/template-options",
    placeFilters: [{ param: "module", label: "Module", all: "All modules" }],
    card: (r) => ({
      title: pick(r, ["name", "key"], `Template #${r.id}`),
      subtitle: pick(r, ["key"]),
      badge: activeBadge(r),
      // The web list's columns.
      fields: [
        { label: "Module", value: pick(r, ["module_label", "module"]) },
        { label: "Transaction", value: pick(r, ["transaction_label"]) || "All / Generic" },
        { label: "Meta Template", value: `${pick(r, ["template_name"])} (${pick(r, ["language"])})` },
        { label: "Parameters", value: nameList(r.parameter_map) },
        { label: "Updated", value: formatDateTime(r.updated_at) },
      ],
    }),
  },
  {
    key: "whatsapp-messages",
    module: "sms",
    readOnly: true,
    path: "/whatsapp/messages/",
    title: "WhatsApp History",
    singular: "WhatsApp Message",
    nativeScreen: "WhatsappHistory",
    icon: "history",
    accent: S,
    emptyMessage: "No WhatsApp messages sent yet.",
    searchKeys: ["party_name", "mobile", "document_no", "template_name"],
    card: (r) => ({
      title: pick(r, ["party_name", "mobile"], `Message #${r.id}`),
      subtitle: joinParts([pick(r, ["mobile"]), pick(r, ["document_no"]), pick(r, ["module"])]),
      badge: whatsappStatusBadge(r),
    }),
  },
  {
    key: "sms-settings",
    module: "sms",
    path: "/sms/settings/",
    title: "SMS Settings",
    singular: "SMS Settings",
    nativeScreen: "SmsSettings",
    icon: "cog",
    accent: S,
    emptyMessage: "SMS settings not configured.",
    searchKeys: [],
    card: (r) => ({
      title: "SMS Gateway",
      subtitle: joinParts([pick(r, ["sender_id"]) && `Sender ${pick(r, ["sender_id"])}`, pick(r, ["default_country_code"])]),
      badge: r.enabled
        ? { label: r.mock ? "Enabled · Mock" : "Enabled", tone: r.mock ? "warning" : "success" }
        : { label: "Disabled", tone: "neutral" },
    }),
  },
];

/* ------------------------------ Account --------------------------------- */

const A = colors.account;

const accountResources: ResourceConfig[] = [
  {
    key: "account-financial-years",
    module: "account",
    path: "/account/financial-years/",
    title: "Financial Years",
    singular: "Financial Year",
    icon: "calendar",
    accent: A,
    emptyMessage: "No financial years found.",
    searchKeys: ["state"],
    card: (r) => ({
      title: rangeText(r.start_date, r.end_date) || `FY #${r.id}`,
      subtitle: pick(r, ["state"]),
      badge: r.is_active
        ? { label: "Active", tone: "success" }
        : { label: String(r.state ?? "—"), tone: "neutral" },
    }),
  },
  {
    key: "account-chart-of-accounts",
    module: "account",
    path: "/account/chart-of-accounts/",
    title: "Chart of Accounts",
    singular: "Account",
    icon: "sitemap",
    accent: A,
    emptyMessage: "No accounts found.",
    searchKeys: ["code", "description"],
    card: (r) => ({
      title: pick(r, ["description", "code"], `Account #${r.id}`),
      subtitle: joinParts([pick(r, ["code"]), pick(r, ["type", "account_type_label"])]),
      trailing: !isBlank(r.opening_balance)
        ? { value: formatMoney(r.opening_balance), caption: "opening" }
        : undefined,
      badge: r.is_group
        ? { label: "Group", tone: "info" }
        : { label: "Ledger", tone: "neutral" },
    }),
  },
  {
    key: "account-bank-cash",
    module: "account",
    path: "/account/bank-cash/",
    title: "Bank / Cash",
    singular: "Bank / Cash Master",
    icon: "bank",
    accent: A,
    emptyMessage: "No bank / cash masters found.",
    searchKeys: ["code", "name"],
    card: (r) => ({
      title: pick(r, ["name", "code"], `Master #${r.id}`),
      subtitle: joinParts([pick(r, ["code"]), pick(r, ["contact_person"])]),
      badge: r.is_cash
        ? { label: "Cash", tone: "success" }
        : { label: "Bank", tone: "brand" },
    }),
  },
  {
    key: "account-organization-centres",
    module: "account",
    path: "/account/organization-centres/",
    title: "Organization Centres",
    singular: "Organization Centre",
    icon: "sitemap",
    accent: A,
    emptyMessage: "No organization centres found.",
    searchKeys: ["code", "name", "category"],
    card: (r) => ({
      title: pick(r, ["name", "code"], `Centre #${r.id}`),
      subtitle: joinParts([pick(r, ["code"]), pick(r, ["centre_type_label"]), pick(r, ["category"])]),
      badge: activeBadge(r),
    }),
  },
  {
    key: "account-company-profiles",
    module: "account",
    path: "/account/company-profiles/",
    title: "Company Profile",
    singular: "Company Profile",
    icon: "office-building",
    accent: A,
    emptyMessage: "No company profile found.",
    searchKeys: ["name", "gstin", "pan"],
    card: (r) => ({
      title: pick(r, ["name"], `Company #${r.id}`),
      subtitle: joinParts([pick(r, ["state"]), pick(r, ["gstin"]) && `GSTIN ${pick(r, ["gstin"])}`]),
    }),
  },
  {
    key: "account-terms",
    module: "account",
    path: "/account/terms/",
    title: "Terms & Conditions",
    singular: "Terms & Conditions",
    icon: "file-sign",
    accent: A,
    emptyMessage: "No terms & conditions found.",
    searchKeys: ["type", "party_type"],
    card: (r) => ({
      title: pick(r, ["type"], `Terms #${r.id}`),
      subtitle: joinParts([pick(r, ["party_type"]), pick(r, ["condition"])]),
    }),
  },
  {
    key: "account-petty-expenses",
    module: "account",
    // Its own screen: the register is four figures, a filter strip and rows,
    // and each figure narrows the list under it.
    nativeScreen: "PettyExpenseList",
    path: "/account/petty-expenses/rows",
    title: "Petty Expense",
    singular: "Petty Expense",
    icon: "receipt",
    accent: A,
    emptyMessage: "No petty expenses yet.",
    dateField: "date",
    searchKeys: ["expense_no", "paid_to", "description"],
    card: (r) => ({
      title: pick(r, ["expense_no"], `Expense #${r.id}`),
      subtitle: joinParts([formatDate(r.date), pick(r, ["paid_to"]), pick(r, ["category"])]),
      trailing: !isBlank(r.amount) ? { value: formatMoney(r.amount) } : undefined,
      badge: !isBlank(r.status)
        ? { label: String(r.status),
            tone: /post/.test(String(r.status).toLowerCase()) ? "success" : "neutral" }
        : undefined,
    }),
  },
  {
    key: "account-vouchers",
    module: "account",
    // Its own screen: figures that filter, the web strip's questions, lines on
    // the voucher, and the two endings kept apart.
    nativeScreen: "VoucherList",
    path: "/account/vouchers/rows",
    title: "Journal Vouchers",
    singular: "Voucher",
    icon: "book-open-variant",
    accent: A,
    emptyMessage: "No vouchers yet.",
    dateField: "date",
    searchKeys: ["voucher_no", "reference"],
    card: (r) => ({
      title: pick(r, ["voucher_no"], `Voucher #${r.id}`),
      subtitle: joinParts([pick(r, ["voucher_type"]), formatDate(r.date), pick(r, ["reference"])]),
      trailing: !isBlank(r.total_debit) ? { value: formatMoney(r.total_debit) } : undefined,
      badge: !isBlank(r.status)
        ? { label: String(r.status), tone: /post/.test(String(r.status).toLowerCase()) ? "success" : "neutral" }
        : undefined,
    }),
  },
];

/* ----------------------------- Inventory -------------------------------- */

const I = colors.inventory;

const inventoryResources: ResourceConfig[] = [
  {
    key: "inventory-item-categories",
    module: "inventory",
    path: "/inventory/item-categories/",
    title: "Item Categories",
    singular: "Item Category",
    icon: "folder",
    accent: I,
    emptyMessage: "No item categories found.",
    searchKeys: ["code", "name"],
    card: (r) => ({
      title: pick(r, ["name"], `Category #${r.id}`),
      subtitle: pick(r, ["code"]),
    }),
  },
  {
    key: "inventory-uom",
    module: "inventory",
    path: "/inventory/uom/",
    title: "Units of Measurement",
    singular: "Unit of Measurement",
    icon: "ruler",
    accent: I,
    emptyMessage: "No units found.",
    searchKeys: ["name", "symbol"],
    card: (r) => ({
      title: pick(r, ["name"], `Unit #${r.id}`),
      subtitle: pick(r, ["symbol"]),
    }),
  },
  {
    key: "inventory-sectors",
    module: "inventory",
    path: "/inventory/sectors/",
    title: "Sectors",
    singular: "Sector",
    icon: "map-marker",
    accent: I,
    emptyMessage: "No sectors found.",
    searchKeys: ["code", "name"],
    card: (r) => ({
      title: pick(r, ["name"], `Sector #${r.id}`),
      subtitle: pick(r, ["code"]),
    }),
  },
  {
    key: "inventory-warehouses",
    module: "inventory",
    path: "/inventory/warehouses/",
    title: "Offices",
    singular: "Office",
    icon: "office-building",
    accent: I,
    emptyMessage: "No offices found.",
    searchKeys: ["code", "name", "location"],
    card: (r) => ({
      title: pick(r, ["name", "code"], `Office #${r.id}`),
      subtitle: joinParts([pick(r, ["code"]), pick(r, ["sector_label"]), pick(r, ["location"])]),
    }),
  },
  {
    key: "inventory-items",
    module: "inventory",
    path: "/inventory/items/",
    title: "Items",
    singular: "Item",
    icon: "package-variant-closed",
    accent: I,
    emptyMessage: "No items found.",
    searchKeys: ["item_code", "description", "hsn_code"],
    card: (r) => ({
      title: pick(r, ["description", "item_code"], `Item #${r.id}`),
      subtitle: joinParts([pick(r, ["item_code"]), pick(r, ["category_label"]), r.is_active === false ? "Inactive" : pick(r, ["type"])]),
      trailing: !isBlank(r.standard_cost_per_unit)
        ? { value: formatMoney(r.standard_cost_per_unit), caption: "std cost" }
        : undefined,
    }),
  },
  {
    key: "inventory-price-list",
    module: "inventory",
    path: "/inventory/price-list/",
    title: "Item Price List",
    singular: "Item Price",
    icon: "tag-multiple",
    accent: I,
    emptyMessage: "No price entries found.",
    searchKeys: ["item_label"],
    card: (r) => ({
      title: pick(r, ["item_label"], `Price #${r.id}`),
      subtitle: formatDate(r.effective_date),
      trailing: !isBlank(r.price) ? { value: formatMoney(r.price) } : undefined,
    }),
  },
  {
    key: "inventory-stock-transfers",
    module: "inventory",
    path: "/inventory/stock-transfers/",
    title: "Stock Transfers",
    singular: "Stock Transfer",
    icon: "swap-horizontal",
    accent: I,
    emptyMessage: "No stock transfers yet.",
    // Looked up by when, like the other transaction registers: opens on its
    // last seven days with a From/To above the search.
    dateField: "date",
    searchKeys: ["trnum", "dc_no", "vehicle_no", "driver_name"],
    card: (r) => ({
      title: pick(r, ["trnum"], `Transfer #${r.id}`),
      // Date and DC lead, the item label trails. The subtitle is one line and
      // clipped, and the item label is the long part — behind it the DC number
      // fell off the end of the card and was never seen. Labelled "DC" too: on
      // its own a value like "2345" says nothing about what it is.
      subtitle: joinParts([formatDate(r.date), dcNo(r), pick(r, ["item_label"])]),
      trailing: !isBlank(r.quantity) ? { value: formatNumber(r.quantity), caption: "qty" } : undefined,
    }),
  },
  {
    key: "inventory-transfer-charges",
    module: "inventory",
    // Its own screen: figures above the rows, an allocation engine behind
    // the entry screen's lines — the generic list/form cannot draw either.
    nativeScreen: "TransferChargeList",
    path: "/inventory/transfer-charges/rows",
    title: "Transfer Charges",
    singular: "Transfer Charge",
    icon: "truck-fast",
    accent: I,
    emptyMessage: "No transfer charges yet.",
    dateField: "charge_date",
    searchKeys: ["charge_no", "dc_no"],
    card: (r) => ({
      title: pick(r, ["charge_no"], `Charge #${r.id}`),
      subtitle: joinParts([formatDate(r.charge_date), dcNo(r)]),
      trailing: !isBlank(r.total_charges) ? { value: formatMoney(r.total_charges) } : undefined,
      badge: !isBlank(r.status)
        ? { label: String(r.status),
            tone: /post/.test(String(r.status).toLowerCase()) ? "success" : "neutral" }
        : undefined,
    }),
  },
  {
    key: "inventory-medicine-transfers",
    module: "inventory",
    path: "/inventory/medicine-transfers/",
    title: "Medicine Transfers",
    singular: "Medicine / Vaccine Transfer",
    icon: "needle",
    accent: I,
    emptyMessage: "No medicine transfers yet.",
    dateField: "date",
    searchKeys: ["trnum", "dc_no", "vehicle_no", "driver_name"],
    card: (r) => ({
      title: pick(r, ["trnum"], `Transfer #${r.id}`),
      subtitle: joinParts([formatDate(r.date), pick(r, ["dc_no"]), pick(r, ["vehicle_no"])]),
    }),
  },
  {
    key: "inventory-adjustments",
    module: "inventory",
    path: "/inventory/adjustments/",
    title: "Inventory Adjustments",
    singular: "Inventory Adjustment",
    icon: "tune",
    accent: I,
    emptyMessage: "No adjustments yet.",
    dateField: "date",
    searchKeys: ["trnum", "bill_no"],
    card: (r) => ({
      title: pick(r, ["trnum"], `Adjustment #${r.id}`),
      subtitle: joinParts([formatDate(r.date), pick(r, ["bill_no"]), pick(r, ["warehouse_label"])]),
    }),
  },
  {
    key: "inventory-stock-issues",
    module: "inventory",
    path: "/inventory/stock-issues/",
    title: "Stock Issued",
    singular: "Stock Issue",
    icon: "tray-arrow-up",
    accent: I,
    emptyMessage: "No stock issues yet.",
    dateField: "date",
    searchKeys: ["trnum"],
    card: (r) => ({
      title: pick(r, ["trnum"], `Issue #${r.id}`),
      subtitle: joinParts([formatDate(r.date), pick(r, ["chart_of_account_label"])]),
    }),
  },
  {
    key: "inventory-stock-receives",
    module: "inventory",
    path: "/inventory/stock-receives/",
    title: "Stock Received",
    singular: "Stock Receive",
    icon: "tray-arrow-down",
    accent: I,
    emptyMessage: "No stock receipts yet.",
    dateField: "date",
    searchKeys: ["trnum"],
    card: (r) => ({
      title: pick(r, ["trnum"], `Receipt #${r.id}`),
      subtitle: joinParts([formatDate(r.date), pick(r, ["chart_of_account_label"])]),
    }),
  },
];

/* ------------------------------- Sales ---------------------------------- */

const SA = colors.sales;

const salesResources: ResourceConfig[] = [
  {
    key: "sales-invoices",
    module: "sales",
    path: "/sales/invoices/",
    title: "Sales Invoices",
    singular: "Sales Invoice",
    icon: "file-document-outline",
    accent: SA,
    emptyMessage: "No invoices yet.",
    dateField: "date",
    searchKeys: ["invoice_no", "reference_no", "vehicle_no", "gstin", "customer_name"],
    card: salesInvoiceCard,
    children: [{ resourceKey: "sales-invoice-items", fkParam: "invoice" }],
  },
  {
    key: "sales-receipts",
    module: "sales",
    path: "/sales/receipts/",
    title: "Sales Receipts",
    singular: "Sales Receipt",
    icon: "receipt",
    accent: SA,
    emptyMessage: "No receipts yet.",
    dateField: "date",
    searchKeys: ["receipt_no", "reference_no", "customer_name"],
    card: salesReceiptCard,
  },
  {
    key: "sales-customer-debit-notes",
    module: "sales",
    path: "/sales/customer-debit-notes/",
    title: "Customer Debit Note",
    singular: "Customer Debit Note",
    icon: "file-document",
    accent: SA,
    emptyMessage: "No debit notes yet.",
    dateField: "date",
    searchKeys: ["note_no", "against_bill", "customer_name"],
    card: customerNoteCard,
  },
  {
    key: "sales-customer-credit-notes",
    module: "sales",
    path: "/sales/customer-credit-notes/",
    title: "Customer Credit Note",
    singular: "Customer Credit Note",
    icon: "file-document-outline",
    accent: SA,
    emptyMessage: "No credit notes yet.",
    dateField: "date",
    searchKeys: ["note_no", "against_bill", "customer_name"],
    card: customerNoteCard,
  },
  {
    key: "sales-customers",
    module: "sales",
    path: "/sales/customers/",
    title: "Customers",
    singular: "Customer",
    icon: "account",
    accent: SA,
    emptyMessage: "No customers found.",
    searchKeys: ["name", "code", "mobile", "gstin", "place"],
    card: customerCard,
    children: [{ resourceKey: "sales-shipping-addresses", fkParam: "customer" }],
  },
  // A customer's delivery addresses — listed inside the customer's detail, added there.
  {
    key: "sales-shipping-addresses",
    module: "sales",
    path: "/sales/shipping-addresses/",
    title: "Shipping Addresses",
    singular: "Shipping Address",
    icon: "map-marker-outline",
    accent: SA,
    emptyMessage: "No shipping addresses.",
    searchKeys: ["label", "contact_person", "mobile"],
    card: (r) => ({
      title: pick(r, ["label", "address"], `Address #${r.id}`),
      subtitle: joinParts([pick(r, ["contact_person"]), pick(r, ["mobile"])]),
      badge: r.is_default ? { label: "Default", tone: "success" } : undefined,
    }),
  },
  {
    key: "sales-customer-groups",
    module: "sales",
    path: "/sales/customer-groups/",
    title: "Customer Groups",
    singular: "Customer Group",
    icon: "layers",
    accent: SA,
    emptyMessage: "No customer groups found.",
    searchKeys: ["code", "description"],
    card: (r) => ({
      title: pick(r, ["code", "description"], `Group #${r.id}`),
      subtitle: joinParts([pick(r, ["description"]), pick(r, ["currency"])]),
    }),
  },
  {
    key: "sales-prices",
    module: "sales",
    path: "/sales/prices/",
    title: "Sales Prices",
    singular: "Sales Price",
    icon: "tag",
    accent: SA,
    emptyMessage: "No price entries found.",
    searchKeys: [],
    card: (r) => ({
      title: pick(r, ["item_label"], `Price #${r.id}`),
      subtitle: formatDate(r.date),
      trailing: !isBlank(r.price) ? { value: formatMoney(r.price) } : undefined,
    }),
  },
  // Line items — rendered inside a sales invoice's detail.
  {
    key: "sales-invoice-items",
    module: "sales",
    path: "/sales/invoice-items/",
    title: "Invoice Items",
    singular: "Invoice Item",
    icon: "🧾",
    accent: SA,
    emptyMessage: "No line items.",
    searchKeys: [],
    card: (r) => ({
      title: pick(r, ["item_label"], `Item #${r.id}`),
      subtitle: joinParts([
        !isBlank(r.quantity) ? `Qty ${formatNumber(r.quantity)}` : "",
        !isBlank(r.rate) ? `@ ${formatMoney(r.rate)}` : "",
      ]),
      trailing: !isBlank(r.amount) ? { value: formatMoney(r.amount) } : undefined,
    }),
  },
];

/* ----------------------------- Purchase --------------------------------- */

const P = colors.purchase;

const purchaseResources: ResourceConfig[] = [
  {
    key: "purchase-general-purchases",
    module: "purchase",
    path: "/purchase/general-purchases/",
    title: "General Purchases",
    singular: "General Purchase",
    icon: "file-document",
    accent: P,
    emptyMessage: "No purchases yet.",
    dateField: "date",
    searchKeys: ["purchase_no", "bill_no", "supplier_name", "item_names", "vehicle_no", "driver_name"],
    filterOptionsPath: "/purchase/general-purchase-filters",
    placeFilters: [
      { param: "category", label: "Category", all: "All Categories" },
      { param: "warehouse", label: "Warehouse", all: "All Warehouses" },
    ],
    card: generalPurchaseCard,
    children: [{ resourceKey: "purchase-general-purchase-items", fkParam: "purchase" }],
  },
  {
    key: "purchase-chicks-purchases",
    module: "purchase",
    path: "/purchase/chicks-purchases/",
    title: "Chicks Purchases",
    singular: "Chicks Purchase",
    icon: "bird",
    accent: P,
    emptyMessage: "No chicks purchases yet.",
    dateField: "date",
    searchKeys: ["purchase_no", "bill_no", "supplier_name", "farm_warehouse_names"],
    card: chicksPurchaseCard,
    children: [{ resourceKey: "purchase-chicks-purchase-items", fkParam: "purchase" }],
  },
  {
    key: "purchase-supplier-payments",
    module: "purchase",
    path: "/purchase/supplier-payments/",
    title: "Supplier Payments",
    singular: "Supplier Payment",
    icon: "cash",
    accent: P,
    emptyMessage: "No payments yet.",
    dateField: "date",
    searchKeys: ["payment_no", "supplier_name", "method"],
    card: supplierPaymentCard,
    children: [{ resourceKey: "purchase-supplier-payment-lines", fkParam: "payment" }],
  },
  {
    key: "purchase-debit-notes",
    module: "purchase",
    path: "/purchase/debit-notes/",
    title: "Debit Notes",
    singular: "Debit Note",
    icon: "file-document",
    accent: P,
    emptyMessage: "No debit notes yet.",
    dateField: "date",
    searchKeys: ["note_no", "against_bill", "supplier_name"],
    card: supplierNoteCard,
  },
  {
    key: "purchase-credit-notes",
    module: "purchase",
    path: "/purchase/credit-notes/",
    title: "Credit Notes",
    singular: "Credit Note",
    icon: "file-document-outline",
    accent: P,
    emptyMessage: "No credit notes yet.",
    dateField: "date",
    searchKeys: ["note_no", "against_bill", "supplier_name"],
    card: supplierNoteCard,
  },
  {
    key: "purchase-suppliers",
    module: "purchase",
    path: "/purchase/suppliers/",
    title: "Suppliers",
    singular: "Supplier",
    icon: "truck",
    accent: P,
    emptyMessage: "No suppliers found.",
    searchKeys: ["name", "code", "mobile", "gstin", "place"],
    card: supplierCard,
    children: [{ resourceKey: "purchase-shipping-addresses", fkParam: "supplier" }],
  },
  // A supplier's dispatch addresses — listed inside the supplier's detail, added there.
  {
    key: "purchase-shipping-addresses",
    module: "purchase",
    path: "/purchase/shipping-addresses/",
    title: "Shipping Addresses",
    singular: "Shipping Address",
    icon: "map-marker-outline",
    accent: P,
    emptyMessage: "No shipping addresses.",
    searchKeys: ["label", "contact_person", "mobile"],
    card: (r) => ({
      title: pick(r, ["label", "address"], `Address #${r.id}`),
      subtitle: joinParts([pick(r, ["contact_person"]), pick(r, ["mobile"])]),
      badge: r.is_default ? { label: "Default", tone: "success" } : undefined,
    }),
  },
  {
    key: "purchase-vendor-groups",
    module: "purchase",
    path: "/purchase/vendor-groups/",
    title: "Vendor Groups",
    singular: "Vendor Group",
    icon: "account-group",
    accent: P,
    emptyMessage: "No vendor groups found.",
    searchKeys: ["code", "description"],
    card: (r) => ({
      title: pick(r, ["code", "description"], `Group #${r.id}`),
      subtitle: joinParts([pick(r, ["description"]), pick(r, ["currency"])]),
    }),
  },
  {
    key: "purchase-tax-masters",
    module: "purchase",
    path: "/purchase/tax-masters/",
    title: "Tax Masters",
    singular: "Tax Master",
    icon: "percent",
    accent: P,
    emptyMessage: "No taxes found.",
    searchKeys: ["tax_code", "description"],
    card: (r) => ({
      title: pick(r, ["tax_code"], `Tax #${r.id}`),
      subtitle: pick(r, ["description"]),
      trailing: !isBlank(r.tax_percentage)
        ? { value: `${formatNumber(r.tax_percentage)}%`, caption: "rate" }
        : undefined,
    }),
  },
  // Line items — rendered inside their parent transaction's detail.
  {
    key: "purchase-general-purchase-items",
    module: "purchase",
    path: "/purchase/general-purchase-items/",
    title: "Purchase Items",
    singular: "Purchase Item",
    icon: "🛒",
    accent: P,
    emptyMessage: "No line items.",
    searchKeys: [],
    card: (r) => ({
      title: pick(r, ["item_label"], `Item #${r.id}`),
      subtitle: joinParts([
        !isBlank(r.rcv_qty) ? `Rcv ${formatNumber(r.rcv_qty)}` : "",
        !isBlank(r.rate) ? `@ ${formatMoney(r.rate)}` : "",
      ]),
      trailing: !isBlank(r.amount) ? { value: formatMoney(r.amount) } : undefined,
    }),
  },
  {
    key: "purchase-chicks-purchase-items",
    module: "purchase",
    path: "/purchase/chicks-purchase-items/",
    title: "Chicks Items",
    singular: "Chicks Item",
    icon: "🐣",
    accent: P,
    emptyMessage: "No line items.",
    searchKeys: [],
    card: (r) => ({
      title: `Batch ${pick(r, ["batch"], String(r.id))}`,
      subtitle: joinParts([
        !isBlank(r.rcv_qty) ? `Rcv ${formatNumber(r.rcv_qty)}` : "",
        !isBlank(r.rate) ? `@ ${formatMoney(r.rate)}` : "",
      ]),
      trailing: !isBlank(r.amount) ? { value: formatMoney(r.amount) } : undefined,
    }),
  },
  {
    key: "purchase-supplier-payment-lines",
    module: "purchase",
    path: "/purchase/supplier-payment-lines/",
    title: "Payment Lines",
    singular: "Payment Line",
    icon: "💵",
    accent: P,
    emptyMessage: "No lines.",
    searchKeys: [],
    card: (r) => ({
      title: pick(r, ["supplier_label"], `Line #${r.id}`),
      subtitle: joinParts([pick(r, ["mode"]), pick(r, ["reference_no"])]),
      trailing: !isBlank(r.amount) ? { value: formatMoney(r.amount) } : undefined,
    }),
  },
];

/* -------------------------------- HR ------------------------------------ */

const HR = colors.hr;

const hrResources: ResourceConfig[] = [
  {
    key: "hr-vehicles",
    module: "hr",
    path: "/hr/vehicles/",
    title: "My Vehicles",
    singular: "Vehicle",
    createLabel: "Add Vehicle",
    icon: "🏍",
    accent: HR,
    emptyMessage: "No vehicles registered yet. Add one and it is offered on every trip.",
    searchKeys: ["registration", "nickname", "vehicle_type"],
    card: (r) => ({
      title: pick(r, ["registration"], `Vehicle #${r.id}`),
      subtitle: joinParts([pick(r, ["nickname"]), pick(r, ["vehicle_type"])]),
      // Which one is picked by default is the only thing worth seeing here.
      badge: r.is_retired
        ? { label: "retired", tone: "warning" }
        : r.is_default ? { label: "usual", tone: "success" } : undefined,
    }),
  },
  {
    key: "hr-supervisor-trips",
    module: "hr",
    path: "/hr/trips/",
    title: "Supervisor Daily Trip",
    singular: "Daily Trip",
    createLabel: "Start Trip",
    dateField: "date",
    icon: "car-side",
    accent: HR,
    emptyMessage: "No trips logged yet.",
    searchKeys: ["employee_name", "trip_no", "registration", "date"],
    card: (r) => ({
      title: pick(r, ["trip_no"], `Trip #${r.id}`),
      subtitle: joinParts([pick(r, ["employee_name"]), formatDate(r.date)]),
      trailing: { value: `${r.distance_km ?? 0}`, caption: "km" },
      // A trip still open is the one that needs finishing, so it says so
      // rather than looking the same as yesterday's settled log.
      badge: r.status === "Completed"
        ? { label: "completed", tone: "success" }
        : { label: "in progress", tone: "warning" },
    }),
  },
  {
    key: "hr-employees",
    module: "hr",
    path: "/hr/employees/",
    title: "Employees",
    singular: "Employee",
    icon: "account-group",
    accent: HR,
    emptyMessage: "No employees found.",
    searchKeys: ["full_name", "pan_card", "aadhar_number"],
    card: (r) => ({
      title: pick(r, ["full_name"], `Employee #${r.id}`),
      subtitle: joinParts([pick(r, ["designation_label", "title"]), pick(r, ["personal_contact"])]),
    }),
  },
  {
    key: "hr-my-attendance",
    module: "hr",
    // One's own check-in, not a list of records.
    nativeScreen: "MyAttendance",
    readOnly: true,
    path: "/hr/my-attendance",
    title: "My Attendance",
    singular: "Attendance",
    icon: "account-clock-outline",
    accent: HR,
    emptyMessage: "No attendance yet.",
    searchKeys: [],
    card: (r) => ({ title: pick(r, ["date_display"], "Attendance") }),
  },
  {
    key: "hr-mark-attendance",
    module: "hr",
    // An editable grid for one day, not a list of records.
    nativeScreen: "MarkAttendance",
    readOnly: true,
    path: "/hr/mark-attendance",
    title: "Mark Attendance",
    singular: "Attendance",
    icon: "calendar-check-outline",
    accent: HR,
    emptyMessage: "No employees to mark.",
    searchKeys: [],
    card: (r) => ({ title: pick(r, ["name"], `Employee #${r.id}`) }),
  },
  {
    key: "hr-attendance",
    module: "hr",
    path: "/hr/attendance/",
    title: "Attendance",
    singular: "Attendance",
    icon: "account-check",
    accent: HR,
    emptyMessage: "No attendance records.",
    dateField: "date",
    searchKeys: ["status"],
    card: (r) => ({
      title: pick(r, ["employee_label"], `Record #${r.id}`),
      subtitle: joinParts([formatDate(r.date), pick(r, ["check_in_time"]), pick(r, ["check_out_time"])]),
      badge: !isBlank(r.status) ? { label: String(r.status), tone: "info" } : undefined,
    }),
  },
  {
    key: "hr-leaves",
    module: "hr",
    path: "/hr/leaves/",
    title: "Leaves",
    singular: "Leave Request",
    icon: "account-remove",
    accent: HR,
    emptyMessage: "No leave requests.",
    searchKeys: ["reason", "leave_type", "status"],
    card: (r) => ({
      title: pick(r, ["employee_label"], `Leave #${r.id}`),
      subtitle: joinParts([pick(r, ["leave_type"]), pick(r, ["reason"])]),
      badge: changeStatusBadge(r),
    }),
    children: [{ resourceKey: "hr-leave-dates", fkParam: "leave_request" }],
  },
  {
    key: "hr-payroll",
    module: "hr",
    path: "/hr/payroll/",
    title: "Payroll",
    singular: "Payroll",
    icon: "cash",
    accent: HR,
    emptyMessage: "No payroll records.",
    searchKeys: [],
    card: (r) => ({
      title: pick(r, ["employee_label"], `Payroll #${r.id}`),
      subtitle: joinParts([
        !isBlank(r.month) ? `${r.month}/${r.year}` : "",
        !isBlank(r.total_working_days) ? `${formatNumber(r.total_working_days)} days` : "",
      ]),
      trailing: !isBlank(r.net_salary)
        ? { value: formatMoney(r.net_salary), caption: "net" }
        : undefined,
    }),
  },
  {
    key: "hr-employee-payments",
    module: "hr",
    path: "/hr/employee-payments/",
    title: "Employee Payment",
    singular: "Employee Payment",
    icon: "cash-multiple",
    accent: HR,
    emptyMessage: "No employee payments yet.",
    dateField: "date",
    searchKeys: ["payment_no", "narration"],
    card: (r) => ({
      title: pick(r, ["payment_no"], `Payment #${r.id}`),
      subtitle: joinParts([
        formatDate(r.date),
        pick(r, ["location_label"]),
        !isBlank(r.line_count) ? `${r.line_count} ${Number(r.line_count) === 1 ? "employee" : "employees"}` : "",
      ]),
      trailing: !isBlank(r.total_amount)
        ? { value: formatMoney(r.total_amount), caption: "paid" }
        : undefined,
    }),
    children: [{ resourceKey: "hr-employee-payment-lines", fkParam: "payment" }],
  },
  {
    key: "hr-employee-payment-lines",
    module: "hr",
    path: "/hr/employee-payment-lines/",
    title: "Payments to Employees",
    singular: "Payment Line",
    icon: "cash",
    accent: HR,
    emptyMessage: "No lines.",
    searchKeys: [],
    card: (r) => ({
      title: pick(r, ["employee_label"], `Line #${r.id}`),
      subtitle: joinParts([pick(r, ["mode"]), pick(r, ["reference_no"])]),
      trailing: !isBlank(r.amount) ? { value: formatMoney(r.amount) } : undefined,
    }),
  },
  {
    key: "hr-employee-advances",
    module: "hr",
    path: "/hr/employee-advances/",
    title: "Employee Advance",
    singular: "Employee Advance",
    icon: "cash-fast",
    accent: HR,
    emptyMessage: "No advances yet.",
    dateField: "date",
    searchKeys: ["advance_no", "employee__full_name", "reference_no"],
    card: (r) => {
      const left = Number(r.amount ?? 0) - Number(r.recovered ?? 0);
      return {
        title: pick(r, ["advance_no"], `Advance #${r.id}`),
        subtitle: joinParts([pick(r, ["employee_label"]), formatDate(r.date)]),
        trailing: !isBlank(r.amount) ? { value: formatMoney(r.amount) } : undefined,
        badge: isBlank(r.amount)
          ? undefined
          : left > 0
          ? { label: `${formatMoney(left)} to recover`, tone: "warning" }
          : { label: "Recovered", tone: "success" },
      };
    },
  },
  {
    key: "hr-designations",
    module: "hr",
    path: "/hr/designations/",
    title: "Designations",
    singular: "Designation",
    icon: "badge-account",
    accent: HR,
    emptyMessage: "No designations found.",
    searchKeys: ["code", "title"],
    card: (r) => ({
      title: pick(r, ["title", "code"], `Designation #${r.id}`),
      subtitle: pick(r, ["description"]),
      trailing: !isBlank(r.base_salary)
        ? { value: formatMoney(r.base_salary), caption: "base" }
        : undefined,
    }),
  },
  {
    key: "hr-groups",
    module: "hr",
    path: "/hr/groups/",
    title: "Groups",
    singular: "Group",
    icon: "account-group",
    accent: HR,
    emptyMessage: "No groups found.",
    searchKeys: ["name"],
    card: (r) => ({
      title: pick(r, ["name"], `Group #${r.id}`),
      subtitle: pick(r, ["warehouse_label"]),
    }),
  },
  {
    key: "hr-salary-components",
    module: "hr",
    path: "/hr/salary-components/",
    title: "Salary Component",
    singular: "Salary Component",
    icon: "cash-plus",
    accent: HR,
    emptyMessage: "No salary components found.",
    searchKeys: ["code", "name"],
    card: (r) => ({
      title: pick(r, ["name"], `Component #${r.id}`),
      subtitle: joinParts([pick(r, ["code"]), pick(r, ["component_type"]), pick(r, ["calculation"])]),
      badge: activeBadge(r),
    }),
  },
  // Line items — rendered inside a leave request's detail.
  {
    key: "hr-leave-dates",
    module: "hr",
    path: "/hr/leave-dates/",
    title: "Leave Dates",
    singular: "Leave Date",
    icon: "format-list-bulleted",
    accent: HR,
    emptyMessage: "No dates.",
    searchKeys: [],
    card: (r) => ({ title: formatDate(r.date) || `Date #${r.id}` }),
  },
];

/* ------------------------------- User ----------------------------------- */

const U = colors.user;

const userResources: ResourceConfig[] = [
  {
    key: "user-users",
    module: "user",
    path: "/user/users/",
    title: "Users",
    singular: "User",
    icon: "account-plus",
    accent: U,
    emptyMessage: "No users found.",
    searchKeys: ["username", "email", "first_name", "last_name"],
    card: (r) => ({
      title: pick(r, ["username"], `User #${r.id}`),
      // Lead with the user's roles (groups) by name; fall back to name/email.
      subtitle: joinParts([
        pick(r, ["groups_label"]),
        joinParts([pick(r, ["first_name"]), pick(r, ["last_name"])], " "),
        pick(r, ["email"]),
      ]),
      badge: r.is_active
        ? r.is_superuser
          ? { label: "Admin", tone: "brand" }
          : r.is_staff
          ? { label: "Staff", tone: "info" }
          : { label: "Active", tone: "success" }
        : { label: "Inactive", tone: "neutral" },
    }),
  },
  {
    key: "alert-rules",
    module: "user",
    readOnly: true,
    path: "/alerts/rules/",
    title: "Alert Configuration",
    singular: "Alert Rule",
    icon: "bell-ring",
    accent: U,
    emptyMessage: "No alert rules configured.",
    searchKeys: ["name", "rule_key", "module", "priority"],
    card: (r) => ({
      title: pick(r, ["name"], `Rule #${r.id}`),
      subtitle: joinParts([
        pick(r, ["module"]),
        pick(r, ["priority"]),
        isBlank(r.threshold)
          ? ""
          : `${{ gte: "≥", lte: "≤", gt: ">", lt: "<", eq: "=" }[String(r.operator)] ?? r.operator} ${Number(r.threshold)}`,
      ]),
      badge: r.is_active
        ? { label: "Active", tone: "success" }
        : { label: "Disabled", tone: "neutral" },
    }),
  },
  {
    key: "user-groups",
    module: "user",
    path: "/user/groups/",
    title: "Roles",
    singular: "Role",
    icon: "layers",
    accent: U,
    emptyMessage: "No roles found.",
    searchKeys: ["name"],
    card: (r) => ({ title: pick(r, ["name"], `Role #${r.id}`) }),
    children: [
      { resourceKey: "user-group-permissions", fkParam: "group" },
      { resourceKey: "user-group-access", fkParam: "group" },
    ],
  },
  {
    key: "user-group-permissions",
    module: "user",
    path: "/user/group-permissions/",
    title: "Tab Permissions",
    singular: "Tab Permission",
    icon: "account-cog",
    accent: U,
    emptyMessage: "No permissions.",
    searchKeys: ["tab_code"],
    card: (r) => ({
      title: pick(r, ["tab_code"], `Perm #${r.id}`),
      subtitle: joinParts(
        [
          r.can_view ? "view" : "",
          r.can_add ? "add" : "",
          r.can_edit ? "edit" : "",
          r.can_delete ? "delete" : "",
          r.can_print ? "print" : "",
        ],
        " · "
      ),
    }),
  },
  {
    key: "user-group-access",
    module: "user",
    path: "/user/group-access/",
    title: "Access Profiles",
    singular: "Access Profile",
    icon: "⚙️",
    accent: U,
    emptyMessage: "No access profiles.",
    searchKeys: [],
    card: (r) => ({
      title: pick(r, ["group_label", "access_type"], `Access #${r.id}`),
      subtitle: joinParts([pick(r, ["login_type"]), r.is_superuser ? "superuser" : ""]),
    }),
  },
];

/* ----------------------------- Modules ---------------------------------- */

export const RESOURCES: Record<string, ResourceConfig> = Object.fromEntries(
  [
    ...broilerResources,
    ...hatcheryResources,
    ...smsResources,
    ...accountResources,
    ...inventoryResources,
    ...salesResources,
    ...purchaseResources,
    ...hrResources,
    ...userResources,
  ].map((r) => [r.key, r])
);

export const MODULES: Record<ModuleKey, ModuleConfig> = {
  broiler: {
    key: "broiler",
    title: "Broiler",
    tagline: "Poultry farm operations",
    icon: "🐔",
    color: colors.broiler,
    colorLight: colors.broilerLight,
    sections: [
      {
        title: "Master",
        resourceKeys: [
          "broiler-farmers",
          "broiler-farms",
          "broiler-sheds",
          "broiler-batches",
          "broiler-farmer-groups",
          "broiler-regions",
          "broiler-branches",
          "broiler-lines",
          "broiler-supervisors",
          "broiler-diseases",
          "broiler-feed-phases",
        ],
      },
      {
        title: "Growing Charges",
        resourceKeys: [
          "broiler-bird-categories",
          "broiler-breeds",
          "broiler-breed-standards",
          "broiler-growing-charges",
        ],
      },
      {
        title: "Transactions",
        resourceKeys: [
          "broiler-daily-entries",
          "broiler-medicine-vaccine",
          "broiler-farm-location-capture",
          "broiler-farmer-farm-setup-request",
          "broiler-bird-sales",
          "broiler-sale-receipts",
          "broiler-chicks-placement",
        ],
      },
      {
        title: "Farmer GC & Payment",
        resourceKeys: [
          "broiler-gc-settlements",
          "broiler-gc-payments",
        ],
      },
    ],
    reports: [
      // Not reports, but this is the list a supervisor opens things from, and the
      // planner is the first thing they want on the road.
      // Two doors, on purpose. "My Route Today" is the screen a supervisor
      // drives from — it checks in with the phone's own GPS. The planner is for
      // laying a round out or changing one.
      { key: "farm-my-route", title: "My Route Today", icon: "map-marker-path",
        nativeScreen: "FarmRoute", section: "Tools & Utilities" },
      { key: "farm-map-planner", title: "Map & Route Planner", icon: "map-search-outline",
        nativeScreen: "FarmPlanner", section: "Tools & Utilities" },
      { key: "farm-distance-finder", title: "Farm Distance Finder", icon: "map-marker-distance",
        nativeScreen: "FarmFinder", section: "Tools & Utilities" },
      { key: "farm-route-history", title: "Route History", icon: "history",
        nativeScreen: "RouteHistory", section: "Tools & Utilities" },
      { key: "farm-route-reports", title: "Route & Visit Reports", icon: "clipboard-list-outline",
        nativeScreen: "RouteReports", section: "Tools & Utilities" },
      { key: "farm-visit-analytics", title: "Visit Analytics", icon: "chart-line",
        nativeScreen: "VisitAnalytics", section: "Tools & Utilities" },
      // Weighing birds onto a truck, challan by challan; it ends in a Bird Sale. Sits beside Bird Sales.
      { key: "ready-bird-lifting", title: "Ready Bird Lifting", icon: "truck-delivery",
        nativeScreen: "LiftingDashboard", section: "Transactions" },
      { key: "live-flock", title: "Live Flock Summary", icon: "bird", path: "/reports/live-flock",
        webReportName: "live_flock_summary_report" },
      { key: "batch-summary", title: "Batch History", icon: "file-document-outline", path: "/reports/batch-summary",
        webReportName: "broiler_batch_report" },
      { key: "chicks-placement", title: "Chicks Placement Report", icon: "bird", path: "/reports/chicks-placement",
        webReportName: "chicks_placement_report" },
      { key: "day-record", title: "Day Record", icon: "calendar-today", path: "/reports/day-record",
        webReportName: "day_record_report" },
      { key: "feed-dispatch", title: "Feed Dispatch & Stock", icon: "sprout", path: "/reports/feed-dispatch",
        webReportName: "feed_dispatch_stock_report" },
      { key: "lifting", title: "Lifting", icon: "truck-delivery", path: "/reports/lifting",
        webReportName: "lifting_report" },
      { key: "farm-detailed-daily-entry", title: "Farm Detailed Daily Entry Report", icon: "table-large",
        webReportName: "farm_detailed_daily_entry_report" },
      { key: "production-pl", title: "Production P&L Report", icon: "chart-line",
        webReportName: "production_pl_report" },
      { key: "production-cost", title: "Production Cost Report", icon: "cash",
        webReportName: "production_cost_report" },
      { key: "farmer-farm", title: "Farmer & Farm Report", icon: "account-group",
        webReportName: "farmer_farm_report" },
      { key: "batch-wise-feed-scheduling", title: "Batch Wise Feed Scheduling", icon: "calendar-clock",
        webReportName: "batch_wise_feed_scheduling_report" },
      { key: "gc-realization", title: "GC Realization Report", icon: "chart-donut",
        webReportName: "gc_realization_report" },
      { key: "farmer-ledger", title: "Farmer Ledger", icon: "book-open-variant", path: "/reports/farmer-ledger" },
      { key: "farmer-reconciliation", title: "Farmer Reconciliation", icon: "scale-balance",
        path: "/reports/farmer-reconciliation" },
    ],
  },
  hatchery: {
    key: "hatchery",
    title: "Hatchery",
    tagline: "Egg intake to chick dispatch",
    icon: "🥚",
    color: colors.hatchery,
    colorLight: colors.hatcheryLight,
    sections: [
      {
        title: "Master",
        resourceKeys: [
          "hatchery-expenses",
          "hatchery-expense-types",
          "hatchery-hatcheries",
          "hatchery-setters",
          "hatchery-hatchers",
        ],
      },
      {
        title: "Transactions",
        resourceKeys: [
          "hatchery-egg-purchases",
          "hatchery-egg-gradings",
          "hatchery-hatch-settings",
          "hatchery-tray-settings",
          "hatchery-hatch-entries",
          "hatchery-chick-sales",
          "hatchery-chick-sale-receipts",
          "hatchery-delivery-challans",
        ],
      },
      {
        title: "Environmental Monitoring",
        resourceKeys: [
          "env-hubs",
          "env-sensors",
          "env-alerts",
        ],
      },
    ],
    reports: [
      { key: "hatch-performance", title: "Hatch Register Report", icon: "chart-bar", path: "/reports/hatch-performance",
        webReportName: "hatchery_report" },
      { key: "egg-intake", title: "Egg Purchase Report", icon: "basket", path: "/reports/egg-intake",
        webReportName: "egg_purchase_report" },
      { key: "incubation", title: "Incubation Report", icon: "egg", path: "/reports/incubation",
        webReportName: "incubation_report" },
      { key: "delivery-challan", title: "Delivery Challan Report", icon: "truck", path: "/reports/delivery-challan",
        webReportName: "delivery_challan_report" },
      { key: "chick-sale", title: "Chick Sale Report", icon: "cash-register", path: "/reports/chick-sale",
        webReportName: "chick_sale_report" },
    ],
  },
  sms: {
    key: "sms",
    title: "Messaging",
    tagline: "SMS & WhatsApp",
    icon: "💬",
    color: colors.sms,
    colorLight: colors.smsLight,
    sections: [
      {
        title: "Master",
        resourceKeys: [
          "sms-templates",
          "sms-settings",
          "whatsapp-templates",
        ],
      },
      {
        title: "Reports",
        resourceKeys: [
          "sms-messages",
          "whatsapp-messages",
        ],
      },
    ],
    tools: [
      { key: "sms-transaction", title: "Transaction Messaging", icon: "📤", screen: "SmsTransaction",
        section: "Transactions", tab: "sms_transaction", orTabs: ["whatsapp_transaction"] },
    ],
  },
  account: {
    key: "account",
    title: "Accounts",
    tagline: "Books, masters & vouchers",
    icon: "📒",
    color: colors.account,
    colorLight: colors.accountLight,
    sections: [
      {
        title: "Master",
        resourceKeys: [
          "account-financial-years",
          "account-chart-of-accounts",
          "account-bank-cash",
          "account-organization-centres",
          "account-company-profiles",
          "account-terms",
        ],
      },
      {
        title: "Transactions",
        resourceKeys: [
          "account-vouchers",
          "account-petty-expenses",
        ],
      },
    ],
    reports: [
      { key: "ledger", title: "Ledger Report", icon: "book-open-variant", webReportName: "ledger_report" },
      { key: "profit-loss", title: "Profit & Loss Report", icon: "chart-line", webReportName: "profit_loss_report" },
      { key: "balance-sheet", title: "Balance Sheet", icon: "scale-balance", webReportName: "balance_sheet_report" },
      { key: "cost-center", title: "Cost Center Report", icon: "sitemap", webReportName: "cost_center_report" },
      { key: "branch-summary", title: "Branch Summary Report", icon: "office-building", webReportName: "branch_summary_report" },
      { key: "journal-voucher", title: "Journal Voucher Report", icon: "file-document-multiple", webReportName: "journal_voucher_report" },
      { key: "petty-expense", title: "Petty Expense Report", icon: "cash-register", path: "/reports/petty-expense" },
      { key: "petty-cash", title: "Petty Cash Statement", icon: "wallet-outline", path: "/reports/petty-cash" },
    ],
  },
  inventory: {
    key: "inventory",
    title: "Inventory",
    tagline: "Items, stock & movements",
    icon: "📦",
    color: colors.inventory,
    colorLight: colors.inventoryLight,
    sections: [
      {
        title: "Master",
        resourceKeys: [
          "inventory-item-categories",
          "inventory-uom",
          "inventory-sectors",
          "inventory-warehouses",
          "inventory-items",
          "inventory-price-list",
        ],
      },
      {
        title: "Transactions",
        resourceKeys: [
          "inventory-stock-transfers",
          "inventory-transfer-charges",
          "inventory-medicine-transfers",
          "inventory-adjustments",
          "inventory-stock-issues",
          "inventory-stock-receives",
        ],
      },
    ],
    reports: [
      { key: "item-ledger", title: "Item Ledger Report", icon: "book-open-variant", webReportName: "item_ledger_report" },
      { key: "stock-transfer", title: "Stock Transfer Report", icon: "swap-horizontal", webReportName: "stock_transfer_report" },
      { key: "stock", title: "Stock Report", icon: "warehouse", webReportName: "stock_report" },
      { key: "item-summary", title: "Item Summary Report", icon: "format-list-bulleted", webReportName: "item_summary_report" },
      { key: "negative-stock", title: "Negative Stock Report", icon: "alert-circle-outline", webReportName: "negative_stock_report" },
      { key: "inventory-adjustment", title: "Inventory Adjustment Report", icon: "tune", webReportName: "inventory_adjustment_report" },
      { key: "inventory-received", title: "Inventory Received Report", icon: "tray-arrow-down", webReportName: "inventory_received_report" },
      { key: "inventory-issued", title: "Inventory Issued Report", icon: "tray-arrow-up", webReportName: "inventory_issued_report" },
      { key: "transfer-charges", title: "Transfer Charges Report", icon: "truck-fast",
        path: "/reports/transfer-charges" },
    ],
  },
  sales: {
    key: "sales",
    title: "Sales",
    tagline: "Customers, pricing & invoices",
    icon: "💰",
    color: colors.sales,
    colorLight: colors.salesLight,
    sections: [
      {
        title: "Master",
        resourceKeys: [
          "sales-customers",
          "sales-customer-groups",
          "sales-prices",
        ],
      },
      {
        title: "Transactions",
        resourceKeys: [
          "sales-invoices",
          "sales-receipts",
          "sales-customer-debit-notes",
          "sales-customer-credit-notes",
        ],
      },
      {
        title: "Other",
        resourceKeys: [
        ],
      },
    ],
    reports: [
      { key: "customer-ledger", title: "Customer Ledger", icon: "book-open-variant", webReportName: "customer_ledger" },
      { key: "customer-balance", title: "Customer Balance", icon: "cash-multiple", webReportName: "customer_balance" },
      { key: "customer-list", title: "Customer List", icon: "account-group", path: "/reports/customer-list" },
      { key: "customer-receipt", title: "Customer Receipt Report", icon: "receipt", path: "/reports/customer-receipt" },
    ],
  },
  purchase: {
    key: "purchase",
    title: "Purchase",
    tagline: "Suppliers, purchases & payments",
    icon: "🛒",
    color: colors.purchase,
    colorLight: colors.purchaseLight,
    sections: [
      {
        title: "Master",
        resourceKeys: [
          "purchase-suppliers",
          "purchase-vendor-groups",
          "purchase-tax-masters",
        ],
      },
      {
        title: "Transactions",
        resourceKeys: [
          "purchase-general-purchases",
          "purchase-chicks-purchases",
          "purchase-supplier-payments",
          "purchase-debit-notes",
          "purchase-credit-notes",
        ],
      },
      {
        title: "Other",
        resourceKeys: [
        ],
      },
    ],
    reports: [
      { key: "purchase", title: "Purchase Report", icon: "cart-outline", webReportName: "purchase_report" },
      { key: "supplier-ledger", title: "Supplier Ledger", icon: "book-open-variant", webReportName: "supplier_ledger" },
      { key: "supplier-balance", title: "Supplier Balance", icon: "cash-multiple", webReportName: "supplier_balance" },
      { key: "supplier-list", title: "Supplier List", icon: "account-group", path: "/reports/supplier-list" },
    ],
  },
  hr: {
    key: "hr",
    title: "HR",
    tagline: "People, attendance & payroll",
    icon: "👥",
    color: colors.hr,
    colorLight: colors.hrLight,
    sections: [
      {
        title: "Employee Management",
        resourceKeys: [
          "hr-employees",
          "hr-designations",
          "hr-groups",
        ],
      },
      {
        title: "Attendance",
        resourceKeys: [
          "hr-my-attendance",
          "hr-attendance",
          "hr-leaves",
          "hr-mark-attendance",
        ],
      },
      {
        title: "Payroll",
        resourceKeys: [
          "hr-payroll",
          "hr-employee-payments",
          "hr-employee-advances",
          "hr-salary-components",
        ],
      },
      {
        title: "Employee Trip And Route",
        resourceKeys: [
          "hr-supervisor-trips",
        ],
      },
      {
        title: "Other",
        resourceKeys: [
        ],
      },
    ],
    reports: [
      { key: "team-attendance", title: "Team Attendance", icon: "account-group", path: "/reports/team-attendance", section: "Attendance" },
      { key: "daily-attendance", title: "Daily Attendance", icon: "calendar-today", path: "/reports/daily-attendance", section: "Attendance" },
      { key: "attendance-register", title: "Attendance Register", icon: "calendar-check-outline", path: "/reports/attendance-register" },
      { key: "leave-register", title: "Leave Register", icon: "calendar-remove-outline", path: "/reports/leave-register" },
      { key: "payroll-register", title: "Payroll Register", icon: "cash-register", path: "/reports/payroll-register" },
      { key: "employee-master", title: "Employee Master", icon: "card-account-details-outline", path: "/reports/employee-master" },
      { key: "supervisor-trip", title: "Supervisor Trip Report", icon: "map-marker-path", webReportName: "supervisor_trip_report" },
    ],
  },
  change_requests: {
    key: "change_requests",
    title: "Change Requests",
    tagline: "Approvals for edits & deletions",
    icon: "📝",
    color: colors.change_requests,
    colorLight: colors.change_requestsLight,
    sections: [
      {
        title: "Requests",
        resourceKeys: ["hatchery-change-requests"],
      },
    ],
    reports: [],
  },

  user: {
    key: "user",
    title: "Users",
    tagline: "Users, roles & permissions",
    icon: "👤",
    color: colors.user,
    colorLight: colors.userLight,
    sections: [
      {
        title: "User Management",
        resourceKeys: [
          "user-users",
          "user-groups",
          "user-group-permissions",
        ],
      },
      {
        title: "Configuration",
        resourceKeys: ["alert-rules"],
      },
      {
        title: "Other",
        resourceKeys: [
        ],
      },
    ],
    tools: [
      { key: "manage-access", title: "Manage Access", icon: "🔐", screen: "ManageAccess" },
      // The server lists these three tabs only for someone holding their permission.
      { key: "signed-in-devices", title: "Signed-in Devices", icon: "📱", screen: "SecurityDevices",
        section: "Security & Access", tab: "signed_in_devices" },
      { key: "sign-in-rules", title: "Sign-in Rules", icon: "🔐", screen: "SecurityRules",
        section: "Security & Access", tab: "sign_in_rules" },
      { key: "device-policy", title: "Device Policy", icon: "🛡️", screen: "SecurityPolicy",
        section: "Security & Access", tab: "device_policy" },
    ],
  },
};

export function moduleResources(module: ModuleKey): ResourceConfig[] {
  return MODULES[module].sections.flatMap((s) =>
    s.resourceKeys.map((k) => RESOURCES[k])
  );
}

function isBlank(v: unknown): boolean {
  return v === null || v === undefined || v === "";
}

/**
 * A delivery-challan number, said as one.
 *
 * The bare value is often just digits, which on a card of other digits reads
 * as a quantity or a code rather than as the DC someone is looking for.
 * Returns "" when there is none, so joinParts drops it rather than leaving a
 * label with nothing after it.
 */
function dcNo(r: Row): string {
  return isBlank(r.dc_no) ? "" : `DC ${r.dc_no}`;
}

/** Standard Active/Inactive badge for masters that carry `is_active`. */
function activeBadge(r: Row): CardView["badge"] {
  if (r.is_active === undefined) return undefined;
  return r.is_active
    ? { label: "Active", tone: "success" }
    : { label: "Inactive", tone: "neutral" };
}

/** Approval status badge for change requests. */
function changeStatusBadge(r: Row): CardView["badge"] {
  const s = String(r.status ?? "").toLowerCase();
  if (!s) return undefined;
  const tone: BadgeTone = /approv/.test(s)
    ? "success"
    : /reject|declin/.test(s)
    ? "danger"
    : /pending|await/.test(s)
    ? "warning"
    : "neutral";
  return { label: String(r.status), tone };
}

/** "12 Jul 2026 → 30 Sep 2026" from a date range, skipping blanks. */
function rangeText(from: unknown, to: unknown): string {
  const a = formatDate(from);
  const b = formatDate(to);
  if (a && b) return `${a} → ${b}`;
  return a || b || "";
}
