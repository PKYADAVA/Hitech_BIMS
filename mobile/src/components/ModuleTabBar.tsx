/**
 * A module's own bottom bar, as the reference gives each module screen.
 *
 * Rendered once beneath a module's stack rather than per screen, so it stays
 * put while the stack pushes lists and forms over it — and so adding a screen
 * to a module does not mean remembering to add the bar to it.
 *
 * Home, the module's hub, New, the module's own Reports, and Menu for the
 * sidebar. New lists what the user adds here; in a module with no New button,
 * or for someone who may add nothing, the module's shortcut takes its place
 * (the list its people open most), if it has one they may view.
 */
import { StackActions, useNavigation, useNavigationState, useRoute } from "@react-navigation/native";
import React from "react";

import { IconName } from "@/components/AppIcon";
import { BottomBar } from "@/components/BottomBar";
import { useNewMenu } from "@/components/useNewMenu";
import { RESOURCE_TABS } from "@/api/permissions";
import { RESOURCES } from "@/config/catalog";
import { MODULES, ModuleKey } from "@/config/catalog";
import { buildSections } from "@/config/hubSections";
import { MODULE_SHORTCUT } from "@/config/modulePrimary";
import { MODULE_NEW, moduleChoices, openNew } from "@/domain/newEntries";
import { SUB_MENU_SCREENS } from "@/navigation/subMenu";
import { usePermissionsStore } from "@/store/permissionsStore";
import { useSideNav } from "@/store/sideNavStore";

export function ModuleTabBar({ moduleKey }: { moduleKey: ModuleKey }) {
  const navigation = useNavigation<any>();
  const openNav = useSideNav((s) => s.openNav);
  const mod = MODULES[moduleKey];
  // The buttons name the module they belong to. Left unnamed, "Hub" was answered by whichever
  // module had been opened last, so Broiler's button could land on Inventory.
  const route = useRoute();
  const within = (screen: string, params?: object) =>
    navigation.navigate({ name: route.name, key: route.key, params: { screen, params } });

  // The hub is "current" only while it is the screen showing; pushing a list
  // over it should un-highlight, or the bar lies about where you are.
  const atHub = useNavigationState((state) => {
    const route = state?.routes?.[state.index ?? 0];
    const inner = route?.state as { index?: number; routes?: { name: string }[] } | undefined;
    // By name, not position: a module opened from the search starts on the screen found.
    if (inner?.routes) return inner.routes[inner.index ?? 0]?.name === "Hub";
    // Before the first move inside the module, the screen asked for is only in the params.
    return ((route?.params as { screen?: string } | undefined)?.screen ?? "Hub") === "Hub";
  });
  const reportsOpen = useNavigationState((state) => {
    const route = state?.routes?.[state.index ?? 0];
    const hub = route?.state?.routes?.[0]?.params as { reports?: boolean } | undefined;
    return !!hub?.reports;
  });

  // A report opened full-screen (see ReportWebViewScreen) is a wide desktop
  // table fighting for phone width already — this bar and the header both
  // cost it real estate for no reason a report screen needs, so it hides
  // itself the same way the header does rather than the report screen
  // having to know this bar exists to ask.
  const onReportWebView = useNavigationState((state) => {
    const route = state?.routes?.[state.index ?? 0];
    const nested = route?.state as { index?: number; routes?: { name: string }[] } | undefined;
    return nested?.routes?.[nested.index ?? 0]?.name === "ReportWebView";
  });

  const shortcut = MODULE_SHORTCUT[moduleKey];
  const canTab = usePermissionsStore((s) => s.canTab);
  // Same rule the hub tiles use: no tab mapping means the module gate is the
  // only gate, otherwise the screen needs its own tab.
  const shortcutTab = shortcut ? RESOURCE_TABS[shortcut.resourceKey] : undefined;
  const showShortcut = !!shortcut && (!shortcutTab || canTab(shortcutTab));

  const webScreens = usePermissionsStore((s) => s.webScreens);
  const hasReports = buildSections(moduleKey, canTab, webScreens).some((s) => s.label === "Reports");

  const rights = usePermissionsStore();
  // A module with no everyday entries has no New button.
  const choices = MODULE_NEW[moduleKey] ? moduleChoices(moduleKey, rights) : [];

  // A fresh form each time, even where one is already open underneath.
  const inner = useNavigationState((state) => state?.routes?.[state.index ?? 0]?.state?.key);
  const push = (screen: string, params?: object) =>
    inner ? navigation.dispatch({ ...StackActions.push(screen, params), target: inner }) : within(screen, params);

  // New stands clear of the bar on the module's own page and its lists, and sits in it elsewhere.
  const onListPage = useNavigationState((state) => {
    const route = state?.routes?.[state.index ?? 0];
    const nested = route?.state as { index?: number; routes?: { name: string }[] } | undefined;
    // Before the first move inside the module, the screen asked for is only in the params.
    const name = nested?.routes?.[nested.index ?? 0]?.name
      ?? (route?.params as { screen?: string } | undefined)?.screen ?? "Hub";
    return name === "Hub" || SUB_MENU_SCREENS.includes(name);
  });

  const add = useNewMenu(moduleKey,
    choices.map((entry) => ({ ...entry, go: () => openNew(entry.key, push) })), MODULE_NEW[moduleKey] ?? []);

  // All hooks above must run every render regardless of this — only the JSX
  // is skipped.
  if (onReportWebView) return null;

  const items: { key: string; label: string; icon: IconName; on: boolean; go: () => void }[] = [
    {
      key: "home",
      label: "Home",
      icon: "home-outline",
      on: false,
      go: () => navigation.navigate("App", { screen: "Home" }),
    },
    {
      key: "module",
      label: mod.title,
      icon: "view-grid-outline",
      on: atHub && !reportsOpen,
      go: () => within("Hub", { reports: false }),
    },
    ...(showShortcut && !choices.length
      ? [{
          key: "shortcut",
          label: shortcut!.label,
          icon: shortcut!.icon as IconName,
          on: false,
          // A register with its own screen opens that; everything else
          // opens the generic list.
          go: () => {
            const native = RESOURCES[shortcut!.resourceKey]?.nativeScreen;
            if (native) within(native);
            else within("List", { resourceKey: shortcut!.resourceKey });
          },
        }]
      : []),
    ...(hasReports
      ? [{
          key: "reports",
          label: "Reports",
          icon: "chart-bar" as IconName,
          on: atHub && reportsOpen,
          go: () => within("Hub", { reports: true }),
        }]
      : []),
    {
      key: "menu",
      label: "Menu",
      icon: "menu",
      on: false,
      go: () => openNav(moduleKey),
    },
  ];

  return <BottomBar items={items} color={mod.color} add={add} raised={onListPage} />;
}
