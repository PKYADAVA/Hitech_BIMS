/**
 * Home's bottom bar: the day's work rather than the modules, which the row at the top already has.
 */
import { StackActions } from "@react-navigation/native";
import React from "react";

import { BarItem, BottomBar } from "@/components/BottomBar";
import { NewChoice } from "@/components/NewSheet";
import { useNewMenu } from "@/components/useNewMenu";
import { RESOURCE_TABS } from "@/api/permissions";
import { MODULES, ModuleKey } from "@/config/catalog";
import { HOME_NEW, HOME_NEW_LIMIT, moduleChoices, newEntries, openNew } from "@/domain/newEntries";
import { MODULE_ROUTE } from "@/domain/globalSearch";
import { useLayerManifest } from "@/layer/hooks";
import { usePermissionsStore } from "@/store/permissionsStore";
import { useSideNav } from "@/store/sideNavStore";
import { useTheme } from "@/theme";

export function HomeTabBar({ navigation }: { navigation: { dispatch: (action: any) => void } }) {
  const { colors } = useTheme();
  // The whole store, so the bar is redrawn when the rights change.
  const rights = usePermissionsStore();
  const openNav = useSideNav((s) => s.openNav);

  // Over Home in a page of its own, so Back returns here.
  const push = (module: string, screen: string, params?: object) =>
    navigation.dispatch(StackActions.push(MODULE_ROUTE[module as keyof typeof MODULE_ROUTE],
      { screen, params: { ...params, fromSearch: true } }));

  const list = (key: string, module: "broiler" | "hr", label: string, icon: string): BarItem[] => {
    const tab = RESOURCE_TABS[key];
    if (!rights.canModule(module) || (tab && !rights.canTab(tab))) return [];
    return [{ key, label, icon, on: false, go: () => push(module, "List", { resourceKey: key }) }];
  };

  const items: BarItem[] = [
    { key: "home", label: "Home", icon: "home-outline", on: true, go: () => {} },
    ...list("broiler-daily-entries", "broiler", "Daily Entry", "clipboard-text-outline"),
    ...list("hr-supervisor-trips", "hr", "Daily Trip", "car-outline"),
    { key: "menu", label: "Menu", icon: "menu", on: false, go: () => openNav() },
  ];

  // Home's New can be set to anything the user may add, in any module, Layer's included.
  const layer = useLayerManifest(rights.canModule("layer"));
  const choices: NewChoice[] = [
    ...(Object.keys(MODULES) as ModuleKey[]).flatMap((m) => moduleChoices(m, rights)).map((entry) => ({
      ...entry,
      group: MODULES[entry.module].title,
      go: () => openNew(entry.key, (screen, params) => push(entry.module, screen, params)),
    })),
    ...(rights.canModule("layer") ? layer.data?.sections ?? [] : []).flatMap((s) => s.items)
      .filter((i) => i.kind !== "report" && i.actions.add)
      .map((i) => ({
        key: `layer:${i.key}`, title: i.title, icon: i.app_icon ?? i.icon, group: "Layer",
        go: () => push("layer", "Form", { key: i.key, kind: i.kind }),
      })),
  ];
  const everyday = newEntries(HOME_NEW, rights, HOME_NEW_LIMIT).map((e) => e.key);
  const add = useNewMenu("home", choices, everyday);

  return <BottomBar items={items} color={colors.primary} add={add} raised />;
}
