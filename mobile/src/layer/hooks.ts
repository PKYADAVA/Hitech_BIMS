import { useQuery } from "@tanstack/react-query";

import { fetchManifest, fetchOptions } from "./api";
import { LayerItem, LayerManifest } from "./types";

/**
 * The server's description of Layer. Kept in the app's persisted query cache, so the menu and the
 * forms open with no signal from the last description the phone received, and refreshed whenever
 * there is one - which is how a change on the server reaches the phone without a new build.
 */
export function useLayerManifest(enabled = true) {
  return useQuery<LayerManifest>({
    enabled,
    queryKey: ["layer", "manifest"],
    queryFn: fetchManifest,
    // Always ask the server when the menu is opened with a signal, so a change made there shows at once
    // instead of after the saved copy ages out. With no signal the saved copy is what opens.
    staleTime: 0,
    refetchOnMount: "always",
  });
}

export function findItem(manifest: LayerManifest | undefined, kind: LayerItem["kind"], key: string): LayerItem | undefined {
  for (const s of manifest?.sections ?? []) {
    const hit = s.items.find((i) => i.kind === kind && i.key === key);
    if (hit) return hit;
  }
  return undefined;
}

/** Choices for one picker. Cached for a while: a farm list rarely changes mid-shift. */
export function useLayerOptions(path: string | undefined) {
  return useQuery({
    queryKey: ["layer", "options", path],
    queryFn: () => fetchOptions(path!),
    enabled: !!path,
    staleTime: 5 * 60_000,
  });
}
