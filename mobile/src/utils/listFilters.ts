/** A register's filter boxes, and how choosing one moves the others (as on the website). */

export interface ListFilterValues {
  from: string;
  to: string;
  month: string;
  year: string;
  /** The places picked, by query name (branch, farm, warehouse). */
  places: Record<string, string>;
}

const day = (y: number, m: number, d: number) => {
  // Built from the calendar parts so a timezone cannot move it a day.
  const date = new Date(Date.UTC(y, m, d));
  return date.toISOString().slice(0, 10);
};

/**
 * Month and Year are shortcuts that fill From and To:
 * a year alone is 1 Jan to 31 Dec, a month alone is that month this year.
 * Typing a date puts both back to All, since they no longer describe the range.
 */
export function changeFilters(
  current: ListFilterValues,
  patch: Partial<ListFilterValues>,
  thisYear = new Date().getFullYear(),
): ListFilterValues {
  const next = { ...current, ...patch };
  if (patch.month !== undefined || patch.year !== undefined) {
    const month = Number(next.month);
    const picked = Number(next.year);
    if (month || picked) {
      const y = picked || thisYear;
      next.from = day(y, month ? month - 1 : 0, 1);
      next.to = month ? day(y, month, 0) : day(y, 11, 31);
    }
  } else if (patch.from !== undefined || patch.to !== undefined) {
    next.month = "";
    next.year = "";
  }
  return next;
}

/**
 * What to ask the server for. With the web's filter bar (filterOptionsPath):
 * dates, the places and search. Otherwise the date range on the register's own date
 * column, and the search stays on the phone, whose columns it was written for.
 */
export function serverParams(
  register: { dateField?: string; filterOptionsPath?: string; placeFilters?: { param: string }[] },
  { from, to, places }: ListFilterValues,
  search: string,
): Record<string, string | undefined> {
  if (register.filterOptionsPath) {
    return {
      from_date: from || undefined, to_date: to || undefined,
      search: search || undefined,
      ...Object.fromEntries((register.placeFilters ?? []).map((p) => [p.param, places[p.param] || undefined])),
    };
  }
  if (!register.dateField) return {};
  return {
    [`${register.dateField}__gte`]: from || undefined,
    [`${register.dateField}__lte`]: to || undefined,
  };
}

export const MONTHS = [
  "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
].map((label, i) => ({ value: String(i + 1), label }));
