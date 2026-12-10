/**
 * The read-only Unit and Stock boxes the web inventory grids show beside each
 * item line.
 *
 * Unit is the item's own. Stock is a running figure: the location's stock on
 * the sheet's date, then each line's own effect on it, carried down the lines of
 * the same item — so two lines for one item read 100, 90, not 100, 100. This is
 * the web grid's recomputeStockPreview, kept here as a plain function so the
 * arithmetic can be tested without a screen.
 */
type Dict = Record<string, string>;

export interface RowInfoSpec {
  /** Show the item's unit as `uom_label`. */
  unit?: boolean;
  /** Show the running stock as `stock_label`. */
  stock?: {
    /** Where the stock is read; null leaves the box empty. */
    at: (header: Dict, row: Dict) => { type: string; id: string } | null;
    /** Stock at that place on that date, before any line of this sheet. */
    opening: (type: string, id: string, item: string, date: string) => Promise<string>;
    /** What this line does to it: negative takes stock out. */
    effect: (row: Dict) => number;
  };
}

export interface RowInfoLookups {
  unit: (item: string, date: string) => Promise<string>;
}

/** What a failed lookup leaves behind: an empty box, never a wrong figure. */
const safely = async <T,>(go: () => Promise<T>, fallback: T): Promise<T> => {
  try {
    return await go();
  } catch {
    return fallback;
  }
};

/** Per line, the boxes to show. `cache` keeps answers so typing a quantity asks nothing. */
export async function computeRowInfo(
  spec: RowInfoSpec,
  header: Dict,
  rows: Dict[],
  lookups: RowInfoLookups,
  cache: Map<string, string>,
): Promise<Dict[]> {
  const date = header.date || "";
  const running = new Map<string, number>();
  const out: Dict[] = [];
  for (const row of rows) {
    const info: Dict = {};
    const item = row.item || "";
    if (item && spec.unit) {
      const key = `unit|${item}|${date}`;
      if (!cache.has(key)) {
        const unit = await safely(() => lookups.unit(item, date), null);
        if (unit !== null) cache.set(key, unit);
      }
      info.uom_label = cache.get(key) ?? "";
    }
    if (spec.stock) {
      info.stock_label = "";
      const at = item && date ? spec.stock.at(header, row) : null;
      if (at && at.id) {
        const key = `${at.type}|${at.id}|${item}|${date}`;
        if (!running.has(key)) {
          if (!cache.has(key)) {
            const stock = await safely(() => spec.stock!.opening(at.type, at.id, item, date), null);
            if (stock !== null) cache.set(key, stock);
          }
          if (cache.has(key)) running.set(key, Number(cache.get(key)) || 0);
        }
        if (running.has(key)) {
          const next = running.get(key)! + spec.stock.effect(row);
          running.set(key, next);
          info.stock_label = next.toFixed(2);
        }
      }
    }
    out.push(info);
  }
  return out;
}
