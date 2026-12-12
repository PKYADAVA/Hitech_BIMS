/**
 * The blocks of the web dashboard that are not data cards: which the user has and in what order,
 * the Action Required worklist, and the Field Team.
 */
import { useQuery } from "@tanstack/react-query";

import { DashboardPanels } from "@/domain/dashboard";
import { MapFarm } from "@/domain/fieldMap";

import { ALERTS_BASE } from "./alerts";
import { http } from "./client";
import { Envelope } from "./types";

export function useDashboardPanels() {
  return useQuery({
    queryKey: ["dashboard-panels"],
    queryFn: async () => (await http.get<Envelope<DashboardPanels>>("/dashboard-panels")).data.data,
    staleTime: 60_000,
  });
}

export interface ActionAlert {
  id: number;
  title: string;
  message?: string;
  priority: "critical" | "high" | "medium" | "low";
  severity_label: string;
  module_label?: string;
  object_display?: string;
  place?: string;
  assigned_to_name?: string;
  status?: string;
  status_label?: string;
  reading_value?: string;
  reading_limit?: string;
  more_like_this?: number;
  created_at: string;
  available_actions: { key: string; label: string }[];
}

export interface ActionRequired {
  results: ActionAlert[];
  summary: { total: number; shown: number; critical: number; high: number; medium: number; low: number };
}

export function useActionRequired(enabled: boolean) {
  return useQuery({
    queryKey: ["action-required"],
    queryFn: async () => (await http.get<ActionRequired>(`${ALERTS_BASE}/action-required/`)).data,
    staleTime: 30_000,
    enabled,
  });
}

/** The moves that carry an alert forward, as the web card's buttons make them. */
export async function actOnAlert(id: number, move: "acknowledge" | "start" | "resolve") {
  await http.post(`${ALERTS_BASE}/action-required/${id}/${move}/`, {});
}

export interface FieldEmployee {
  employee_id: number;
  name: string;
  designation: string;
  warehouse: string;
  latitude: number;
  longitude: number;
  status: string;
  today_distance_km: number;
  today_stops: number;
}

interface Named { id: number; name: string }

export interface FieldTeam {
  tiles: { online: number; moving: number; offline: number; not_tracked: number };
  employees: FieldEmployee[];
  /** The filters' choices, and which of the block's tools this user may use. */
  options: { warehouses: Named[]; groups: Named[]; designations: Named[] };
  can: { routes: boolean; farms: boolean; sync: boolean };
}

export type FieldFilters = Record<"q" | "warehouse" | "group" | "designation" | "status", string>;

export function useFieldTeam(filters: FieldFilters) {
  return useQuery({
    queryKey: ["field-team", filters],
    queryFn: async () => {
      const params = Object.fromEntries(Object.entries(filters).filter(([, v]) => v));
      return (await http.get<Envelope<FieldTeam>>("/field-team", { params })).data.data;
    },
    staleTime: 60_000,
    refetchInterval: 120_000,
    placeholderData: (previous) => previous,
  });
}

export interface FieldRoute {
  route: { distance_km: number; stops_count: number; polyline?: string } | null;
  timeline: { latitude: number | null; longitude: number | null; label: string; type: string }[];
}

export function useFieldRoute(employee: number | null) {
  return useQuery({
    queryKey: ["field-route", employee],
    queryFn: async () =>
      (await http.get<Envelope<FieldRoute>>("/field-team/route", { params: { employee } })).data.data,
    enabled: employee !== null,
  });
}

/** `status` is "" while the Farms switch is off. */
export function useFieldFarms(status: "" | "active" | "inactive" | "all") {
  return useQuery({
    queryKey: ["field-farms", status],
    queryFn: async () => {
      const params = status === "all" ? {} : { farm_status: status };
      const resp = await http.get<Envelope<{ farms: MapFarm[] }>>("/field-team/farms", { params });
      return resp.data.data.farms;
    },
    enabled: status !== "",
    staleTime: 300_000,
  });
}

export interface SyncRun { status: string }

export async function syncFieldTeam(): Promise<SyncRun[]> {
  return (await http.post<Envelope<{ runs: SyncRun[] }>>("/field-team/sync", {})).data.data.runs;
}
