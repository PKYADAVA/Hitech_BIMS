/**
 * Server lookups a form asks mid-edit — what an item costs, what is in stock,
 * which batches a farm is running.
 *
 * These live apart from `config/forms.ts` because `config/documents.ts` needs
 * them too, and forms.ts already imports documents.ts: putting them in either
 * config module makes the two import each other. Nothing here knows about a
 * form; each is one request and its answer.
 */
import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import type { FarmNeedLine } from "@/domain/overNeed";

export interface ItemLookup {
  unit: string;
  rate: string;
  price_missing: boolean;
  message: string;
}

/** An item's unit and its Item Price Master rate on a date. */
export const stockTransferItem = async (
  itemId: string,
  date?: string
): Promise<ItemLookup> =>
  (await http.get<Envelope<ItemLookup>>("/inventory/stock-transfer-item", {
    params: { item: itemId, ...(date ? { date } : {}) },
  })).data.data;

/** What a farm still needs of each feed, as the server works it out. */
export interface FarmNeed {
  margin_percent: string;
  items: Record<string, FarmNeedLine>;
}

// A sheet of transfers to one farm asks the same question for every row and every
// keystroke of a quantity; what a farm needs does not change in the meantime.
const needAsked = new Map<string, { at: number; answer: Promise<FarmNeed> }>();
const NEED_KEPT_MS = 60_000;

export const stockTransferFarmNeed = (
  farm: string,
  date: string,
  batch?: string | null
): Promise<FarmNeed> => {
  const key = `${farm}|${date}|${batch ?? ""}`;
  const kept = needAsked.get(key);
  if (kept && Date.now() - kept.at < NEED_KEPT_MS) return kept.answer;
  const answer = http
    .get<Envelope<FarmNeed>>("/inventory/stock-transfer-farm-need", {
      params: { farm, date, ...(batch ? { batch } : {}) },
    })
    .then((r) => r.data.data);
  needAsked.set(key, { at: Date.now(), answer });
  answer.catch(() => needAsked.delete(key));      // a failure is not worth remembering
  return answer;
};

/** What is actually at a location on a date — the figure the save enforces. */
export const stockTransferStock = async (
  locationType: string,
  locationId: string,
  itemId: string,
  date: string
): Promise<string> =>
  (await http.get<Envelope<{ stock: string }>>("/inventory/stock-transfer-stock", {
    params: { location_type: locationType, location_id: locationId, item: itemId, date },
  })).data.data.stock;

/** The stock an Inventory Adjustment's Stock box starts from at a location. */
export const adjustmentStock = async (
  locationType: string,
  locationId: string,
  itemId: string,
  date: string
): Promise<string> =>
  (await http.get<Envelope<{ stock: string }>>("/inventory/adjustment-stock", {
    params: { location_type: locationType, location_id: locationId, item: itemId, date },
  })).data.data.stock;

export interface FarmBatch {
  id: number;
  batch_name: string;
  is_active: boolean;
}

/**
 * A farm's open batches, for a Batch box, as the web lookup reports them.
 *
 * `keep` is the batch (or batches, comma separated) a record being edited was
 * saved with. It stays on the list even if it has since closed; without it the
 * picker would show blank over a batch that is still set.
 */
export const farmBatches = async (farmId: string, keep = ""): Promise<FarmBatch[]> =>
  (await http.get<Envelope<FarmBatch[]>>("/inventory/farm-batches", {
    params: keep ? { farm: farmId, keep } : { farm: farmId },
  })).data.data;

export const farmBatchLabel = (b: FarmBatch): string =>
  `${b.batch_name} (${b.is_active ? "Active" : "Closed"})`;

/**
 * The Disease master for the Disease box on a Daily Entry: each name with its
 * symptoms and diagnosis, shown while choosing. Open to anyone who can use
 * Daily Entry — a supervisor filling in the day needs the list, not the
 * master's screen.
 */
export interface DiseaseInfo {
  name: string;
  symptoms: string;
  diagnosis: string;
}

export const dailyEntryDiseases = async (): Promise<DiseaseInfo[]> =>
  (await http.get<Envelope<{ diseases: string[]; details?: DiseaseInfo[] }>>(
    "/broiler/daily-entry-diseases"
  )).data.data.details ?? [];
