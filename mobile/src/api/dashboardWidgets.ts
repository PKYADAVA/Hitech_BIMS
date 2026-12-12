import { useQuery } from "@tanstack/react-query";

import { http } from "./client";
import { Envelope } from "./types";

/**
 * The ERP dashboard's data widgets, for the phone's own dashboard.
 *
 * Backed by the same `dashboard_widgets()` the web page's own
 * `/api/dashboard-widgets/` fetch renders — same tab-permission gate, and
 * the same admin-configured on/off + ordering (Dashboard Access), so a
 * widget never shows here that the web dashboard would withhold, and an
 * admin's widget layout choice carries over rather than needing a second
 * mobile-only setting.
 */

export interface WidgetStat {
  label: string;
  value: string;
  sub?: string;
  tone?: "good" | "warn" | "bad" | null;
}

export interface WidgetRow {
  label: string;
  meta?: string;
  value?: string;
}

export interface ChartSeries {
  label: string;
  colour: string;
}

export interface ChartGroup {
  label: string;
  values: number[];
  meta?: string;
  colour?: string;
  date?: string;
}

export interface ActivityEvent {
  category: string;
  title: string;
  subtitle?: string;
  farm?: string;
  batch?: string;
  time_ago: string;
}

export interface DashboardWidget {
  key: string;
  title: string;
  subtitle?: string;
  icon: string;
  colour: string;
  url?: string;
  stats?: WidgetStat[];
  rows?: WidgetRow[];
  rows_title?: string | null;
  more?: number;
  note?: string | null;
  ignored?: string | null;
  error?: boolean;
  position: number;
  /** Age wise birds: one chart for the whole card. */
  chart?: { series: ChartSeries[]; groups: ChartGroup[] };
  /** Liftings and Sale Overview: a day-by-day chart the reader picks a range of. */
  chart_days?: ChartGroup[];
  chart_series?: ChartSeries[];
  chart_ranges?: number[];
  chart_title?: string;
  chart_kind?: "bars" | "combo";
  /** Live Flock split by breed. */
  donut?: { label: string; value: string; pct: number; colour: string }[];
  /** Recent Activity. */
  timeline?: ActivityEvent[];
  timeline_filters?: { key: string; label: string }[];
  footer_stats?: WidgetStat[];
  empty?: string;
  /** Duplicate Entries. */
  checked_at?: string;
  bands?: { label: string; count: number; share: number; colour: string }[];
  findings?: { title: string; count: number; matched_on: string; colour: string }[];
}

/** The web page's filter bar: the same figures the chosen day and farms give there. */
export type WidgetFilters = Partial<Record<"date" | "branch" | "line" | "supervisor" | "farm", string>>;

export async function fetchDashboardWidgets(filters: WidgetFilters = {}): Promise<DashboardWidget[]> {
  const params = Object.fromEntries(Object.entries(filters).filter(([, v]) => v));
  const resp = await http.get<Envelope<DashboardWidget[]>>("/dashboard-widgets", { params });
  return resp.data.data;
}

export function useDashboardWidgets(filters: WidgetFilters = {}) {
  return useQuery({
    queryKey: ["dashboard-widgets", filters],
    queryFn: () => fetchDashboardWidgets(filters),
    staleTime: 60_000,
    // The cards stay up while a changed filter is being answered.
    placeholderData: (previous) => previous,
  });
}
