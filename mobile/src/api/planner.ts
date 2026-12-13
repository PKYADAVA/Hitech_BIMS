/** The Farm Map & Route Planner's calls: the web planner's own figures and writes. */
import { useQuery } from "@tanstack/react-query";

import { Envelope } from "@/api/types";
import { MissingFarm, Plan, PlannerFarm } from "@/domain/farmPlanner";
import { MapTiles } from "@/domain/plannerMap";
import { http } from "./client";

const BASE = "/broiler/planner";

export interface PlannerOptions {
  branches: { id: number; name: string; latitude: number | null; longitude: number | null }[];
  supervisors: { id: number; name: string; branch_id: number | null }[];
  priorities: { value: string; label: string }[];
  modes: { value: string; label: string }[];
  tiles: MapTiles;
  can: { save: boolean; capture: boolean; farm: boolean };
}

export type PlannerFilters = Record<
  "branch" | "supervisor" | "farm_status" | "batch_status" | "priority", string>;

export interface FlockDetail {
  id: number; batch_no: string; age: number | null; bird_type: string; breed: string; shed: string;
  opening_birds: number; live_birds: number | null; mortality_pct: number | null;
  avg_weight: number | null; fcr: number | null; cfcr: number | null;
}

export interface LiveSupervisor {
  name: string; route_no: string; latitude: number; longitude: number; speed_kmh: number | null;
  battery_pct: number | null; status: string; recorded_at: string | null;
}

export interface Template { id: number; name: string; farm_count: number; distance_km: number }

const clean = (params: object) =>
  Object.fromEntries(Object.entries(params).filter(([, v]) => v !== "" && v !== null && v !== undefined));

async function get<T>(path: string, params: object = {}): Promise<T> {
  return (await http.get<Envelope<T>>(BASE + path, { params: clean(params) })).data.data;
}

async function post<T>(path: string, body: object): Promise<T> {
  // A round can wait on the road service, which is slower than a form save.
  return (await http.post<Envelope<T>>(BASE + path, body, { timeout: 60_000 })).data.data;
}

export const usePlannerOptions = () =>
  useQuery({ queryKey: ["planner-options"], queryFn: () => get<PlannerOptions>("/options"), staleTime: 300_000 });

export const usePlannerFarms = (filters: PlannerFilters) =>
  useQuery({
    queryKey: ["planner-farms", filters],
    queryFn: () => get<{ farms: PlannerFarm[]; gps_missing: MissingFarm[]; counts: { total: number } }>(
      "/farms", filters),
    placeholderData: (previous) => previous,
  });

export const useFarmFlock = (farmId: number | null) =>
  useQuery({
    queryKey: ["planner-flock", farmId],
    queryFn: () => get<{ batches: FlockDetail[]; last_visit: string | null }>(`/farms/${farmId}/batch`),
    enabled: farmId !== null,
  });

export const usePlannerTemplates = () =>
  useQuery({ queryKey: ["planner-templates"], queryFn: () => get<{ templates: Template[] }>("/templates") });

/** Road distance from the start to every farm; off until there is a start. */
export const useStartDistances = (
  start: { latitude: number; longitude: number } | null, branch: string, supervisor: string,
) =>
  useQuery({
    queryKey: ["planner-distances", start?.latitude, start?.longitude, branch, supervisor],
    queryFn: () => get<{ distances: Record<string, number>; basis?: string }>(
      "/distances", { lat: start?.latitude, lng: start?.longitude, branch, supervisor }),
    enabled: !!start,
    staleTime: 300_000,
  });

export const useLiveSupervisors = (on: boolean) =>
  useQuery({
    queryKey: ["planner-live"],
    queryFn: () => get<{ supervisors: LiveSupervisor[] }>("/live"),
    enabled: on,
    refetchInterval: 30_000,
  });

export const calculateRoute = (body: object) => post<Plan>("/calculate", body);
export const saveRoute = (body: object) => post<{ route_no: string }>("/save", body);
export const saveTemplate = (body: object) => post<{ template_name: string }>("/templates", body);
export const loadTemplate = (id: number) =>
  get<{ template_name: string; farm_ids: number[]; branch_id: number | null; supervisor_id: number | null;
        mode: string }>(`/templates/${id}`);
export const suggestFarms = (branch: string, supervisor: string) =>
  get<{ farms: { id: number; name: string; days_since_visit: number }[] }>(
    "/suggest", { branch, supervisor, limit: 15 });
