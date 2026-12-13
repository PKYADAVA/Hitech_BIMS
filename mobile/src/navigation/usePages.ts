import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";

import { MODULES, ModuleKey } from "@/config/catalog";
import { buildSections, tileTab } from "@/config/hubSections";
import { MODULE_ROUTE, SearchPage } from "@/domain/globalSearch";
import { fetchManifest } from "@/layer/api";
import { usePermissionsStore } from "@/store/permissionsStore";

/** Every screen this user may open, from each module they have. */
export function usePages(): SearchPage[] {
  const canModule = usePermissionsStore((s) => s.canModule);
  const canTab = usePermissionsStore((s) => s.canTab);
  const loaded = usePermissionsStore((s) => s.loaded);
  const webScreens = usePermissionsStore((s) => s.webScreens);
  // Layer's menu is the server's, not the app's.
  const layer = useQuery({
    queryKey: ["layer", "manifest"], queryFn: fetchManifest,
    enabled: !loaded || canModule("layer"),
  });

  return useMemo(() => {
    const pages: SearchPage[] = [];
    for (const key of Object.keys(MODULES) as ModuleKey[]) {
      if (loaded && !canModule(key)) continue;
      for (const section of buildSections(key, canTab, webScreens)) {
        for (const tile of section.tiles) {
          pages.push({
            key: `${key}:${tile.key}`, title: tile.title, moduleTitle: MODULES[key].title,
            section: section.label, tab: tileTab(tile), icon: tile.icon,
            route: MODULE_ROUTE[key], target: tile.target,
          });
        }
      }
    }
    for (const section of layer.data?.sections ?? []) {
      for (const item of section.items) {
        pages.push({
          key: `layer:${item.kind}:${item.key}`, title: item.title,
          moduleTitle: layer.data!.title, section: section.label, tab: item.tab,
          icon: item.app_icon ?? item.icon, route: MODULE_ROUTE.layer,
          target: item.kind === "report"
            ? { screen: "Report", params: { tab: item.tab, title: item.title } }
            : { screen: "List", params: { kind: item.kind, key: item.key } },
        });
      }
    }
    return pages;
  }, [canModule, canTab, loaded, webScreens, layer.data]);
}
