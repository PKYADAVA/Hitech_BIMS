/** Route History and Route & Visit Reports: the web pages' own figures, for the phone's screens. */
import { useQuery } from "@tanstack/react-query";

import { Envelope } from "@/api/types";
import { http } from "./client";

const BASE = "/broiler";

export interface RouteRow {
  id: number; route_no: string; date: string; name: string; branch: string; supervisor: string;
  farms: number; distance_km: number; estimated: boolean; duration: string; mode: string;
  status: string; status_label: string; trip_no: string; has_trip: boolean; created_by: string;
  /** Why the round can no longer be changed or removed, or "" when it can. */
  edit_blocked: string; delete_blocked: string;
}

export interface Choice { value: string; label: string }

export interface PeopleOptions {
  branches: { id: number; name: string }[];
  supervisors: { id: number; name: string; branch_id: number | null }[];
}

export interface RouteHistory extends PeopleOptions {
  routes: RouteRow[];
  statuses: Choice[];
  can: { duplicate: boolean; recalculate: boolean; start: boolean; edit: boolean; delete: boolean };
}

export interface HistoryFilters {
  branch: string; supervisor: string; status: string; from_date: string; to_date: string;
}

export interface RouteStopRow {
  sequence: number; kind: string; label: string; leg_distance_km: number; leg_minutes: number;
  cumulative_distance_km: number; priority: string; visited_at: string | null;
  latitude: number | null; longitude: number | null;
}

export interface Deviation {
  planned_farms: number; visited_farms: number; missed_farms: string[]; sequence_changed: boolean;
  planned_distance_km: number; actual_distance_km: number; extra_distance_km: number;
  efficiency_pct: number | null; actual_distance_known: boolean; trip_no: string;
}

export interface RouteDetail {
  route: { id: number; route_no: string; name: string; date: string; status: string; mode: string;
    branch: string; supervisor: string; distance_km: number; duration_label: string; basis: string;
    provider: string; trip_no: string };
  stops: RouteStopRow[];
  deviation: Deviation;
}

export interface ReportFilters {
  report: string; branch: string; supervisor: string; from_date: string; to_date: string;
}

export interface ReportResult {
  key: string; label: string; columns: string[]; rows: (string | null)[][];
  summary: { label: string; value: string | null }[];
}

export interface RouteReports extends PeopleOptions {
  reports: { key: string; label: string }[];
  report: ReportResult | null;
}

const clean = (params: object) =>
  Object.fromEntries(Object.entries(params).filter(([, v]) => v !== "" && v !== null && v !== undefined));

async function get<T>(path: string, params: object = {}): Promise<T> {
  return (await http.get<Envelope<T>>(BASE + path, { params: clean(params) })).data.data;
}

async function post<T>(path: string): Promise<T> {
  // Measuring a round again waits on the road service.
  return (await http.post<Envelope<T>>(BASE + path, {}, { timeout: 60_000 })).data.data;
}

export const useRouteHistory = (filters: HistoryFilters) =>
  useQuery({
    queryKey: ["route-history", filters],
    queryFn: () => get<RouteHistory>("/route-history", filters),
    placeholderData: (previous) => previous,
  });

export const useRouteDetail = (id: number | null) =>
  useQuery({
    queryKey: ["route-detail", id],
    queryFn: () => get<RouteDetail>(`/route-history/${id}`),
    enabled: id !== null,
  });

/** A saved round as the edit sheet opens it: its farms in order, and the version it was read at. */
export interface RouteEditData {
  id: number; route_no: string; name: string; date: string; version: string;
  farms: { id: number; name: string }[];
}

export interface RouteEditBody { name: string; date: string; farm_ids: number[]; version: string }

export const useRouteEditData = (id: number | null) =>
  useQuery({
    queryKey: ["route-edit", id],
    queryFn: () => get<RouteEditData>(`/route-history/${id}/edit`),
    enabled: id !== null,
    // Always the round as it is now: a stale copy would be refused as changed meanwhile.
    gcTime: 0,
  });

/** The server measures the new round again; only the name, date and farms are sent. */
export const saveRouteEdit = async (id: number, body: RouteEditBody) =>
  (await http.post<Envelope<{ route_no: string; distance_km: number; estimated: boolean }>>(
    `${BASE}/route-history/${id}/update`, body, { timeout: 60_000 })).data.data;

export const deleteRoute = (id: number) => post<{ deleted: string }>(`/route-history/${id}/delete`);

export const duplicateRoute = (id: number) =>
  post<{ id: number; route_no: string; date: string }>(`/route-history/${id}/duplicate`);
export const recalculateRoute = (id: number) => post<unknown>(`/route-history/${id}/recalculate`);
export const startRouteTrip = (id: number) =>
  post<{ trip_no: string }>(`/route-history/${id}/start-trip`);

/** Choices first; the report itself once one is picked. */
export const useRouteReports = (filters: ReportFilters) =>
  useQuery({
    queryKey: ["route-reports", filters],
    queryFn: () => get<RouteReports>("/route-reports", filters),
    placeholderData: (previous) => previous,
  });

export interface VisitAnalytics extends PeopleOptions {
  daily: { date: string; count: number }[];
  duration_buckets: Record<string, number>;
  /** Django's weekday numbers: 1 is Sunday, 7 is Saturday. */
  weekday: Record<string, number>;
  supervisor_coverage: { name: string; visit_count: number; avg_duration: number | null }[];
  efficiency: { date: string; route_no: string; planned_km: number; actual_km: number; efficiency: number | null }[];
  summary: {
    total_visits: number; avg_duration: number | null; unique_farms_visited: number;
    total_farms: number; coverage_pct: number;
  };
}

export interface AnalyticsFilters { branch: string; supervisor: string; from_date: string; to_date: string }

export const useVisitAnalytics = (filters: AnalyticsFilters) =>
  useQuery({
    queryKey: ["visit-analytics", filters],
    queryFn: () => get<VisitAnalytics>("/visit-analytics", filters),
    placeholderData: (previous) => previous,
  });
