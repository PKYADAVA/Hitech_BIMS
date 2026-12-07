import { formatValue, humanizeKey, isEmpty } from "@/utils/format";

/** One filter a report says it takes; the report screen draws it from this. */
export interface ReportFilter {
  name: string;
  label: string;
  type: "search" | "select" | "date";
  /** What the server applied — shown until the user picks something else. */
  value?: string;
  placeholder?: string;
  options?: { value: string; label: string }[];
  /** Kept behind "More filters" so a long set does not bury the report. */
  more?: boolean;
}

/** A file filed against a row (a receipt's proof), carried as `_files`. */
export interface ReportFile {
  name: string;
  url: string;
}

export interface ReportData {
  generated?: string;
  totals?: Record<string, number | string>;
  rows?: Record<string, unknown>[];
  filters?: ReportFilter[];
  /** Column headings where the key alone would read badly ("gstin"). */
  labels?: Record<string, string>;
  /** The cells are display text already and must not be formatted again. */
  formatted?: boolean;
  /** A line the web page prints beside the figures to explain them. */
  note?: string;
  /** What an empty list means here ("Choose a farmer…"). */
  empty?: string;
}

/** Only the filters actually set go to the server; blank means "all". */
export function reportParams(chosen: Record<string, string>): Record<string, string> {
  return Object.fromEntries(Object.entries(chosen).filter(([, v]) => v.trim() !== ""));
}

/**
 * The choices after one filter changes. The dates already on screen go with it,
 * so changing "From" does not quietly drop the "To" the report was built with.
 */
export function pickFilter(
  filters: ReportFilter[],
  chosen: Record<string, string>,
  name: string,
  value: string,
): Record<string, string> {
  const dates = Object.fromEntries(
    filters.filter((f) => f.type === "date" && f.value).map((f) => [f.name, f.value as string]),
  );
  return { ...dates, ...chosen, [name]: value };
}

export function reportFiles(row: Record<string, unknown>): ReportFile[] {
  return Array.isArray(row._files) ? (row._files as ReportFile[]) : [];
}

/** A row as heading + labelled pairs, blanks left out. */
export function reportRow(
  row: Record<string, unknown>,
  data: Pick<ReportData, "labels" | "formatted">,
): { title: string; pairs: { key: string; label: string; value: string }[] } {
  // Keys starting with "_" are for the screen (files), not for reading.
  const entries = Object.entries(row).filter(([k, v]) => !k.startsWith("_") && !isEmpty(v));
  const [first, ...rest] = entries;
  return {
    title: first ? String(first[1]) : "",
    pairs: rest.map(([key, v]) => ({
      key,
      label: data.labels?.[key] ?? humanizeKey(key),
      // A preformatted "01-02-2026" read as a date again would swap day and month.
      value: data.formatted ? String(v) : formatValue(key, v),
    })),
  };
}
