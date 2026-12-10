/**
 * The Disease box on a Daily Entry: names picked from the Disease master and/or
 * typed, kept as one comma-separated string — the same shape the server stores
 * (broiler/services/entry_diseases.py), so what is typed here reads back as it
 * was written.
 */

const norm = (s: string): string => s.trim().replace(/\s+/g, " ");

/** The names in a stored/typed string, trimmed, without blanks or repeats. */
export function diseaseList(value: string | null | undefined): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const part of String(value ?? "").split(/[,;\n]/)) {
    const name = norm(part);
    if (name && !seen.has(name.toLowerCase())) {
      seen.add(name.toLowerCase());
      out.push(name);
    }
  }
  return out;
}

/** Is this master name already in the box? Case does not matter. */
export const hasDisease = (value: string, name: string): boolean =>
  diseaseList(value).some((d) => d.toLowerCase() === norm(name).toLowerCase());

/** Tap a master name: add it if absent, take it out if present. Typed names are kept. */
export function toggleDisease(value: string, name: string): string {
  const list = diseaseList(value);
  const key = norm(name).toLowerCase();
  const next = list.some((d) => d.toLowerCase() === key)
    ? list.filter((d) => d.toLowerCase() !== key)
    : [...list, norm(name)];
  return next.join(", ");
}

interface Searchable {
  name: string;
  symptoms?: string;
  diagnosis?: string;
}

/**
 * The master diseases matching what was typed in the list's search box — by name,
 * symptoms or diagnosis, case aside. Nothing typed keeps the whole list.
 */
export function searchDiseases<T extends Searchable>(list: T[], query: string): T[] {
  const q = norm(query).toLowerCase();
  if (!q) return list;
  return list.filter((d) =>
    `${d.name} ${d.symptoms ?? ""} ${d.diagnosis ?? ""}`.toLowerCase().includes(q));
}
