/**
 * What the Farm Map & Route Planner works out on the phone, as the web page does: pin colours, the
 * search over the farm list, the visiting order and the text a route is shared as. Distances are
 * never worked out here; every kilometre comes from the server.
 */

export interface PlannerFarm {
  id: number;
  code: string;
  name: string;
  branch: string;
  supervisor: string;
  farmer: string;
  status: string;
  priority: string;
  active_batches: number;
  batch_code: string;
  batch_age: number | null;
  live_birds: number;
  last_visit: string | null;
  location: string;
  latitude: number;
  longitude: number;
}

/** A farm nobody has pinned: listed, never put on the map or into a route. */
export type MissingFarm = Omit<PlannerFarm, "latitude" | "longitude">;

export interface PlanStop {
  sequence: number;
  kind: "start" | "farm" | "end";
  farm_id: number | null;
  label: string;
  latitude: number | null;
  longitude: number | null;
  leg_distance_km: number;
  leg_minutes: number;
  cumulative_distance_km: number;
}

export interface Plan {
  farm_count: number;
  distance_km: number;
  minutes: number;
  basis: string;
  provider: string;
  estimated: boolean;
  priority_notes?: string[];
  geometry: unknown;
  stops: PlanStop[];
}

export type ColourMode = "priority" | "visit";

export const PRIORITY_COLOURS: Record<string, string> = {
  critical: "#dc2626", high: "#ea580c", normal: "#2563eb",
};

/** Days since the last visit -> colour, in the web's steps. */
export const VISIT_STEPS = [
  { days: 3, label: "≤3d", colour: "#16a34a" },
  { days: 7, label: "≤7d", colour: "#65a30d" },
  { days: 14, label: "≤14d", colour: "#ca8a04" },
  { days: 21, label: "≤21d", colour: "#ea580c" },
  { days: 30, label: "≤30d", colour: "#dc2626" },
];
export const VISIT_OVERDUE = "#991b1b";
export const VISIT_NEVER = "#6b7280";
const INACTIVE = "#94a3b8";
const SELECTED = "#16a34a";

export function visitColour(lastVisit: string | null, now: Date): string {
  if (!lastVisit) return VISIT_NEVER;
  const days = Math.floor((now.getTime() - new Date(lastVisit).getTime()) / 86_400_000);
  return VISIT_STEPS.find((s) => days <= s.days)?.colour ?? VISIT_OVERDUE;
}

export function pinColour(farm: PlannerFarm, selected: boolean, mode: ColourMode, now: Date): string {
  if (selected) return SELECTED;
  if (farm.status.toLowerCase() !== "active") return INACTIVE;
  if (mode === "visit") return visitColour(farm.last_visit, now);
  return PRIORITY_COLOURS[farm.priority] ?? PRIORITY_COLOURS.normal;
}

/** The farm list under the search box. A selected farm is never hidden by it. */
export function searchFarms(farms: PlannerFarm[], term: string, selected: Set<number>): PlannerFarm[] {
  const wanted = term.trim().toLowerCase();
  if (!wanted) return farms;
  return farms.filter((f) => selected.has(f.id)
    || `${f.name} ${f.code} ${f.supervisor}`.toLowerCase().includes(wanted));
}

export function planStop(plan: Plan | null, farmId: number): PlanStop | undefined {
  return plan?.stops.find((s) => s.farm_id === farmId);
}

/** With a route in hand the list reads in visiting order; the rest follow by name. */
export function inVisitOrder(farms: PlannerFarm[], plan: Plan | null): PlannerFarm[] {
  if (!plan) return farms;
  const place = (f: PlannerFarm) => planStop(plan, f.id)?.sequence ?? 9999;
  return [...farms].sort((a, b) => place(a) - place(b) || a.name.localeCompare(b.name));
}

/** Google Maps with every stop of the route, or null when there is nothing to drive. */
export function directionsUrl(plan: Plan | null): string | null {
  const points = (plan?.stops ?? [])
    .filter((s) => s.latitude !== null && s.longitude !== null)
    .map((s) => `${s.latitude},${s.longitude}`);
  return points.length < 2 ? null : `https://www.google.com/maps/dir/${points.join("/")}`;
}

export const km = (value: number | null | undefined) =>
  value === null || value === undefined ? "—" : `${Number(value).toFixed(1)} km`;

export function shareText(plan: Plan, duration: string): string {
  const farms = plan.stops.filter((s) => s.kind === "farm")
    .map((s, i) => `${i + 1}. ${s.label}`).join("\n");
  return `Farm Route (${plan.farm_count} farms, ${km(plan.distance_km)}, ~${duration})\n`
    + `${farms}\n\nNavigate: ${directionsUrl(plan) ?? ""}`;
}

/** "2026-12-09" as the web table writes it: 09/12/2026. */
export function dayLabel(iso: string | null): string {
  if (!iso) return "—";
  const [year, month, day] = iso.slice(0, 10).split("-");
  return `${day}/${month}/${year}`;
}

export const capitalise = (word: string) => word.charAt(0).toUpperCase() + word.slice(1);
