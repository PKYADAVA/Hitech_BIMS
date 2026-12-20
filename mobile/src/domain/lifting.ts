/**
 * Ready Bird Lifting — the rules, with nothing of the phone in them.
 *
 * A lifting is weighed one crate-load at a time: so many birds, so many kilos.
 * Everything here is plain data in, plain data out, so the same arithmetic the
 * screens show can be tested without a screen — and so the figure on the phone
 * is the figure the server recomputes and posts.
 *
 * Weights are kept as strings with three decimals ("34.250") and summed in whole
 * grams. A float sum of sixty weighments drifts in the last digit, and a total
 * that disagrees with the server's by a gram is a total nobody trusts.
 */

/** Rows a challan is laid out with; more can always be added. */
export const STANDARD_ROWS = 60;
/** Rows the records grid shows at a time. */
export const PAGE_SIZE = 10;

export type LiftStatus = "draft" | "in_progress" | "pending_confirmation" | "posted" | "cancelled";
export type WeighSource = "manual" | "scale";

export interface Weighment {
  /** Minted on the phone; what the server dedupes on, so a retry is never a second row. */
  uuid: string;
  serial: number;
  birds: number;
  /** Kilos, three decimals. */
  weight: string;
  source: WeighSource;
  deviceId: string;
  /** When it was taken, not when it reached the server. */
  capturedAt: string;
}

export interface Header {
  date: string;
  farm: string;
  batch: string;
  shed: string;
  saleType: "customer" | "farmer";
  customer: string;
  vehicle: string;
  driver: string;
  supervisor: string;
  supervisorOther: string;
}

/** One stroke is a run of points in a 0..1 box; a signature is a few strokes. */
export type Stroke = [number, number][];

export const CHECKLIST: { key: string; label: string }[] = [
  { key: "farm_batch", label: "Farm and batch verified" },
  { key: "buyer", label: "Buyer verified" },
  { key: "vehicle", label: "Vehicle verified" },
  { key: "weighment", label: "Weighment completed" },
  { key: "total_birds", label: "Total quantity verified" },
  { key: "total_weight", label: "Total weight verified" },
  { key: "signatures", label: "Required signatures obtained" },
];

export type Checklist = Record<string, boolean>;

export const emptyChecklist = (): Checklist =>
  Object.fromEntries(CHECKLIST.map((c) => [c.key, false]));

export const checklistComplete = (c: Checklist): boolean => CHECKLIST.every((i) => !!c[i.key]);

/* ------------------------------------------------------------------ weights */

/**
 * What was typed or read off the scale, as a three-decimal weight — or null when it is not a positive
 * number. Commas are accepted for the decimal point: a numeric keypad set to a regional layout
 * offers one, and refusing it makes a perfectly good weight look like a typing error.
 */
export function parseWeight(input: string | number | null | undefined): string | null {
  if (input === null || input === undefined) return null;
  const text = String(input).trim().replace(",", ".");
  if (!/^\d+(\.\d*)?$|^\.\d+$/.test(text)) return null;
  const grams = Math.round(Number(text) * 1000);
  if (!Number.isFinite(grams) || grams <= 0) return null;
  return gramsToKg(grams);
}

export const toGrams = (weight: string): number => Math.round(Number(weight) * 1000);

export function gramsToKg(grams: number): string {
  const sign = grams < 0 ? "-" : "";
  const g = Math.abs(Math.round(grams));
  return `${sign}${Math.floor(g / 1000)}.${String(g % 1000).padStart(3, "0")}`;
}

/** Whole birds, positive — or null. */
export function parseBirds(input: string | number | null | undefined): number | null {
  const text = String(input ?? "").trim();
  if (!/^\d+$/.test(text)) return null;
  const n = Number(text);
  return n > 0 ? n : null;
}

export interface Totals {
  rows: number;
  birds: number;
  weight: string;
  /** Total weight over total birds, three decimals; "0.000" with no birds. */
  average: string;
}

export function totals(rows: Pick<Weighment, "birds" | "weight">[]): Totals {
  let birds = 0;
  let grams = 0;
  for (const r of rows) {
    birds += r.birds;
    grams += toGrams(r.weight);
  }
  return {
    rows: rows.length,
    birds,
    weight: gramsToKg(grams),
    average: birds ? gramsToKg(Math.round(grams / birds)) : "0.000",
  };
}

/* ---------------------------------------------------------------- the rows */

export const nextSerial = (rows: Pick<Weighment, "serial">[]): number =>
  rows.reduce((top, r) => Math.max(top, r.serial), 0) + 1;

/** Serials run 1..n with no gaps, in the order the rows were taken. */
export function renumber<T extends Pick<Weighment, "serial">>(rows: T[]): T[] {
  return [...rows].sort((a, b) => a.serial - b.serial).map((r, i) => ({ ...r, serial: i + 1 }));
}

export type EntryProblem = { birds?: string; weight?: string };

export function checkEntry(birds: string, weight: string): EntryProblem {
  const problem: EntryProblem = {};
  if (parseBirds(birds) === null) problem.birds = "Enter the number of birds";
  if (parseWeight(weight) === null) problem.weight = "Enter the weight in kg";
  return problem;
}

export interface PageView {
  rows: Weighment[];
  page: number;
  pages: number;
  total: number;
}

/** One page of the records grid, optionally narrowed to a serial the person typed. */
export function pageOf(rows: Weighment[], page: number, search = "", size = PAGE_SIZE): PageView {
  const q = search.trim();
  const matched = q ? rows.filter((r) => String(r.serial).includes(q)) : rows;
  const pages = Math.max(1, Math.ceil(matched.length / size));
  const at = Math.min(Math.max(1, page), pages);
  return { rows: matched.slice((at - 1) * size, at * size), page: at, pages, total: matched.length };
}

export const lastPage = (rowCount: number, size = PAGE_SIZE): number =>
  Math.max(1, Math.ceil(rowCount / size));

/** Rows still to fill on a standard 60-row sheet; never negative, never a requirement. */
export const rowsLeft = (rowCount: number): number => Math.max(0, STANDARD_ROWS - rowCount);

/* ------------------------------------------------------------------ header */

export type HeaderErrors = Partial<Record<keyof Header | "batch_missing", string>>;

/** What has to be filled before weighing starts. */
export function checkHeader(h: Header, batchesOnFarm: number): HeaderErrors {
  const e: HeaderErrors = {};
  if (!h.date) e.date = "Required";
  if (!h.farm) e.farm = "Required";
  else if (batchesOnFarm > 1 && !h.batch) e.batch = "Select a batch";
  else if (batchesOnFarm === 0) e.batch = "This farm has no open batch";
  if (h.saleType === "customer" && !h.customer) e.customer = "Required";
  if (!h.vehicle.trim()) e.vehicle = "Required";
  if (!h.supervisor) e.supervisor = "Required";
  else if (h.supervisor === OTHER && !h.supervisorOther.trim()) e.supervisorOther = "Required";
  return e;
}

/** The last choice in the supervisor list: nobody on it, so a name is typed. */
export const OTHER = "__other__";

/* ------------------------------------------------------------------- status */

export const STATUS_LABEL: Record<LiftStatus, string> = {
  draft: "Draft",
  in_progress: "In Progress",
  pending_confirmation: "Pending Confirmation",
  posted: "Posted",
  cancelled: "Cancelled",
};

export type Tone = "neutral" | "success" | "danger" | "warning" | "info" | "brand";

export const STATUS_TONE: Record<LiftStatus, Tone> = {
  draft: "neutral",
  in_progress: "info",
  pending_confirmation: "warning",
  posted: "success",
  cancelled: "danger",
};

export const statusLabel = (s: string): string => STATUS_LABEL[s as LiftStatus] ?? s;
export const statusTone = (s: string): Tone => STATUS_TONE[s as LiftStatus] ?? "neutral";

/** The register's filter tabs. */
export const REGISTER_TABS: { key: string; label: string; statuses: LiftStatus[] | null }[] = [
  { key: "all", label: "All", statuses: null },
  { key: "draft", label: "Draft", statuses: ["draft", "in_progress"] },
  { key: "pending", label: "Pending", statuses: ["pending_confirmation"] },
  { key: "posted", label: "Posted", statuses: ["posted"] },
  { key: "cancelled", label: "Cancelled", statuses: ["cancelled"] },
];

/** A challan that can still be resumed. */
export const isOpen = (s: string): boolean =>
  s === "draft" || s === "in_progress" || s === "pending_confirmation";

/* ---------------------------------------------------------------- the wire */

/** Fields the server takes when the challan is first made. */
export function createFields(args: {
  uuid: string; header: Header; latitude?: string; longitude?: string; place?: string;
}): Record<string, unknown> {
  const { header: h } = args;
  return {
    client_uuid: args.uuid,
    date: h.date,
    farm: h.farm,
    batch: h.batch || null,
    shed: h.shed || null,
    sale_type: h.saleType,
    customer: h.saleType === "customer" ? h.customer : null,
    vehicle: h.vehicle.trim(),
    driver: h.driver.trim(),
    // Someone off the employee list is a typed name, never an id.
    lifting_supervisor: h.supervisor === OTHER ? null : h.supervisor || null,
    lifting_supervisor_other: h.supervisor === OTHER ? h.supervisorOther.trim() : "",
    lift_latitude: args.latitude || null,
    lift_longitude: args.longitude || null,
    lift_place: args.place || "",
  };
}

/** What the confirmation step adds before posting. */
export function confirmFields(args: {
  checklist: Checklist;
  supervisorSignature: Stroke[] | null;
  buyerSignature: Stroke[] | null;
  liftStart: string | null;
  liftEnd: string | null;
  vehicleOut: string | null;
  remarks: string;
}): Record<string, unknown> {
  return {
    checklist: args.checklist,
    supervisor_signature: args.supervisorSignature?.length ? args.supervisorSignature : null,
    buyer_signature: args.buyerSignature?.length ? args.buyerSignature : null,
    lift_start: args.liftStart,
    lift_end: args.liftEnd,
    vehicle_out: args.vehicleOut,
    remarks: args.remarks.trim().slice(0, 255),
  };
}

export const weighmentFields = (w: Weighment) => ({
  client_uuid: w.uuid,
  serial: w.serial,
  birds: w.birds,
  weight: w.weight,
  source: w.source,
  device_id: w.deviceId,
  captured_at: w.capturedAt,
});

/** Every stroke, capped so a scribble cannot bloat the request. */
export function cleanStrokes(strokes: Stroke[]): Stroke[] {
  return strokes
    .filter((s) => s.length >= 2)
    .slice(0, 60)
    .map((s) => s.slice(0, 2000).map(([x, y]) => [round3(x), round3(y)] as [number, number]));
}

const round3 = (n: number) => Math.round(n * 1000) / 1000;

/* --------------------------------------------------------------- stock panel */

export interface StockImpact {
  available: number;
  lifted: number;
  /** Negative when the lifting is more than the batch holds. */
  balance: number;
  over: boolean;
}

export function stockImpact(available: number, lifted: number): StockImpact {
  const balance = available - lifted;
  return { available, lifted, balance, over: balance < 0 };
}

/* ---------------------------------------------------------------- formatting */

/** Indian digit grouping: 1,25,000. */
export const groupIndian = (n: number): string => Math.round(n).toLocaleString("en-IN");

/** "34.250 kg" with Indian grouping on the whole part, three decimals kept. */
export function kg(weight: string | number): string {
  const text = typeof weight === "number" ? weight.toFixed(3) : weight;
  const [whole, frac = "000"] = text.split(".");
  return `${Number(whole).toLocaleString("en-IN")}.${frac.padEnd(3, "0").slice(0, 3)}`;
}
