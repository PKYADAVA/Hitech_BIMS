import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { http } from "./client";
import { Envelope } from "./types";

/** One call on the round, as the server describes it. */
export interface RouteStop {
  sequence: number;
  kind: "start" | "farm" | "end";
  farm_id: number | null;
  farm_code: string;
  label: string;
  latitude: number | null;
  longitude: number | null;
  leg_distance_km: number;
  leg_minutes: number;
  cumulative_distance_km: number;
  priority: string;
  visited_at: string | null;
  /**
   * What the button says. Decided on the server rather than inferred here, so
   * the phone and the trip register cannot come to different views about
   * whether a call is still open.
   */
  state: "pending" | "here" | "done";
}

export interface FarmRoute {
  id: number;
  route_no: string;
  date: string;
  status: string;
  supervisor: string;
  branch: string;
  start_label: string;
  start_latitude: number | null;
  start_longitude: number | null;
  farm_count: number;
  distance_km: number;
  minutes: number;
  duration_label: string;
  /** True when the kilometres are straight-line estimates, not road distances. */
  estimated: boolean;
  trip_id: number | null;
  trip_no: string;
  stops: RouteStop[];
}

export interface MyRouteResponse {
  route: FarmRoute | null;
  message?: string;
}

/** One farm in the round the server suggests, and why it is there. */
export interface SuggestedFarm {
  farm_id: number;
  name: string;
  code: string;
  /** "never visited", "last visited 12 days ago, critical priority". */
  reason: string;
  days_since_visit: number | null;
  sequence: number;
  leg_distance_km: number;
  leg_minutes: number;
}

/** A stop in the suggested round, before it is saved (so no visit state yet). */
export interface SuggestedStop {
  sequence: number;
  kind: "start" | "farm" | "end";
  farm_id: number | null;
  label: string;
  latitude: number | null;
  longitude: number | null;
  leg_distance_km: number;
  cumulative_distance_km: number;
}

export interface RoundSuggestion {
  farms: SuggestedFarm[];
  stops: SuggestedStop[];
  farm_count: number;
  distance_km: number;
  minutes: number;
  duration_label: string;
  /** True when the kilometres are straight-line estimates, not road distances. */
  estimated: boolean;
  /** True when the branch has no pin and the middle of the farms is the start. */
  start_derived?: boolean;
  /** Said to the reader when `start_derived`; empty otherwise. */
  start_note?: string;
  /** Which starting point this round was made from. */
  start_choice?: StartChoice;
  notes: string[];
  /** Farms that need a visit but did not fit in one day. */
  left_out: number;
  max_farms: number;
  max_km: number;
}

/** Where the day starts and ends: the branch, the middle of the farms, or this phone. */
export type StartChoice = "branch" | "centre" | "here";

export interface StartOption {
  key: StartChoice;
  label: string;
}

/** A starting point asked for; `here` carries the phone's own position. */
export interface StartPick {
  key: StartChoice;
  latitude?: number;
  longitude?: number;
}

export interface PreviewSupervisor {
  id: number;
  name: string;
  branch: string;
}

export interface SuggestionResponse {
  suggestion: RoundSuggestion | null;
  /**
   * True for a login with no supervisor behind it (the office). It can look at a
   * supervisor's suggestion, never save one.
   */
  preview?: boolean;
  /** The supervisors this login may look at, when it is a preview. */
  supervisors?: PreviewSupervisor[];
  /** The supervisor the suggestion above is for, when one was chosen. */
  supervisor?: PreviewSupervisor;
  /** The starting points to choose from, in the order to show. */
  start_options?: StartOption[];
  /** Why there is no suggestion, in words fit to show. */
  message?: string;
  has_round?: boolean;
  gps_missing?: number;
}

const KEY = ["my-route"];
const SUGGESTION_KEY = ["my-route", "suggestion"];

/** The start asked for, as the fields the server reads (query string or body). */
export function startParams(start?: StartPick | null): Record<string, string | number> {
  if (!start) return {};
  const out: Record<string, string | number> = { start: start.key };
  if (start.key === "here" && start.latitude != null && start.longitude != null) {
    // Four decimals is about eleven metres: close enough for the day's start, and
    // it keeps two looks from the same spot the same request.
    out.lat = Number(start.latitude.toFixed(4));
    out.lng = Number(start.longitude.toFixed(4));
  }
  return out;
}

/** The query string for looking at a round: a supervisor (office only) and a start. */
export function suggestionParams(
  supervisorId?: number | null,
  start?: StartPick | null
): Record<string, string | number> {
  return { ...(supervisorId ? { supervisor: supervisorId } : {}), ...startParams(start) };
}

/**
 * The round the server would plan for this supervisor today. Nothing is saved
 * by asking; it only becomes the day's round when it is accepted.
 */
export function useRoundSuggestion(
  enabled: boolean,
  supervisorId?: number | null,
  start?: StartPick | null
) {
  return useQuery({
    queryKey: [...SUGGESTION_KEY, supervisorId ?? null, suggestionParams(null, start)],
    enabled,
    // Switching supervisor keeps the list on screen while the next one loads.
    placeholderData: (previous) => previous,
    // The server remembers a measured round, so a second look is free; this just
    // stops the screen asking again every time it is focused.
    staleTime: 5 * 60 * 1000,
    queryFn: async (): Promise<SuggestionResponse> => {
      const resp = await http.get<Envelope<SuggestionResponse>>("/broiler/my-route/suggestion", {
        params: suggestionParams(supervisorId, start),
      });
      return resp.data.data;
    },
  });
}

/** Say yes to the suggestion: save those farms as today's round. */
export function useAcceptSuggestion() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async ({ farmIds, start }: { farmIds: number[]; start?: StartPick | null }) => {
      const resp = await http.post<Envelope<{ route: FarmRoute }>>(
        "/broiler/my-route/suggestion",
        { farm_ids: farmIds, ...startParams(start) }
      );
      return resp.data.data;
    },
    onSuccess: (data) => {
      client.setQueryData(KEY, { route: data.route });
      void client.invalidateQueries({ queryKey: SUGGESTION_KEY });
    },
  });
}

/** The round this supervisor is driving today. */
export function useMyRoute(enabled = true) {
  return useQuery({
    queryKey: KEY,
    enabled,
    queryFn: async (): Promise<MyRouteResponse> => {
      const resp = await http.get<Envelope<MyRouteResponse>>("/broiler/my-route");
      return resp.data.data;
    },
  });
}

/**
 * The three things a supervisor does to a round from the road.
 *
 * Each returns the refreshed route, so the list redraws from the server's own
 * answer rather than from a guess made here about what the write did.
 */
export function useRouteActions() {
  const client = useQueryClient();

  const apply = (data: { route?: FarmRoute }) => {
    if (data.route) {
      client.setQueryData(KEY, (old: MyRouteResponse | undefined) => ({
        ...(old ?? {}),
        route: data.route!,
      }));
    } else {
      void client.invalidateQueries({ queryKey: KEY });
    }
  };

  const startTrip = useMutation({
    mutationFn: async (routeId: number) => {
      const resp = await http.post<Envelope<{ trip_no: string; route: FarmRoute }>>(
        `/broiler/routes/${routeId}/start-trip`
      );
      return resp.data.data;
    },
    onSuccess: apply,
  });

  const checkIn = useMutation({
    mutationFn: async (args: {
      routeId: number;
      farmId: number;
      latitude?: number | null;
      longitude?: number | null;
    }) => {
      const resp = await http.post<Envelope<{ route: FarmRoute }>>(
        `/broiler/routes/${args.routeId}/check-in`,
        { farm_id: args.farmId, latitude: args.latitude, longitude: args.longitude }
      );
      return resp.data.data;
    },
    onSuccess: apply,
  });

  const checkOut = useMutation({
    mutationFn: async (args: {
      routeId: number;
      farmId: number;
      latitude?: number | null;
      longitude?: number | null;
    }) => {
      const resp = await http.post<Envelope<{ route: FarmRoute }>>(
        `/broiler/routes/${args.routeId}/check-out`,
        { farm_id: args.farmId, latitude: args.latitude, longitude: args.longitude }
      );
      return resp.data.data;
    },
    onSuccess: apply,
  });

  return { startTrip, checkIn, checkOut };
}

/** "6h 42m" — the way a travel time is written across this module. */
export function durationLabel(minutes: number): string {
  const total = Math.round(minutes || 0);
  const hours = Math.floor(total / 60);
  const rest = total % 60;
  if (hours && rest) return `${hours}h ${String(rest).padStart(2, "0")}m`;
  return hours ? `${hours}h` : `${rest}m`;
}
