/**
 * The Farm Distance Finder's calls: the website Finder's own code, reached through /broiler/finder.
 *
 * The phone never measures a road. It sends a pickup point and farm ids and shows what the server
 * answers; the server checks the sign-in, the phone rights, which farms this login may see, the
 * per-minute limit and the routing quota, and falls back to a straight-line estimate when the road
 * service is down. Nothing here writes anything: saved farms, pickup points and routes are not touched.
 */
import { useQuery } from "@tanstack/react-query";

import { Envelope } from "@/api/types";
import { CalculateAnswer, CompareAnswer, FinderFarm, FinderPoint } from "@/domain/farmFinder";
import { MapTiles } from "@/domain/plannerMap";
import { http } from "./client";

const BASE = "/broiler/finder";

export interface FinderOptions {
  offices: { id: number; name: string; latitude: number; longitude: number }[];
  tiles: MapTiles;
  /** [south, west, north, east]: where the router has road data. */
  coverage: number[] | null;
  can: { planner: boolean };
}

export interface MissingGps { id: number; code: string; name: string; branch: string }
export interface FarmList { farms: FinderFarm[]; gps_missing: MissingGps[]; coverage: number[] | null }
export interface SavedPoint { id: number; name: string; latitude: number; longitude: number; address: string }
export interface Found { label: string; latitude: number; longitude: number }

/** The pickup as the server wants it. */
export interface Origin extends FinderPoint { label?: string }

async function get<T>(path: string): Promise<T> {
  return (await http.get<Envelope<T>>(BASE + path)).data.data;
}

// A late answer is dropped by the screen (see makeEpoch), not cancelled: the server's per-minute count and
// the routing quota are spent either way, and the shared sender sends identical writes only once.
async function post<T>(path: string, body: object): Promise<T> {
  // A round can wait on the road service, which is slower than a form save.
  return (await http.post<Envelope<T>>(BASE + path, body, { timeout: 60_000 })).data.data;
}

export const useFinderOptions = () =>
  useQuery({ queryKey: ["finder-options"], queryFn: () => get<FinderOptions>("/options"), staleTime: 300_000 });

export const useFinderFarms = () =>
  useQuery({ queryKey: ["finder-farms"], queryFn: () => get<FarmList>("/farms"), staleTime: 120_000 });

export const useFinderPoints = () =>
  useQuery({ queryKey: ["finder-points"], queryFn: () => get<{ points: SavedPoint[] }>("/points"),
             staleTime: 120_000 });

export const calculateDistance = (origin: Origin, farmId: number) =>
  post<CalculateAnswer>("/calculate", { origin, farm_id: farmId });

export const compareFarms = (origin: Origin, farmIds: number[]) =>
  post<CompareAnswer>("/compare", { origin, farm_ids: farmIds });

export const searchAddress = (q: string) =>
  post<{ results: Found[] }>("/search", { q });

export const reverseAddress = (point: FinderPoint) =>
  post<{ address: string }>("/reverse", point);
