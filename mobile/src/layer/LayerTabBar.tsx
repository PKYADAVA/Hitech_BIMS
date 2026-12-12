/**
 * Layer's own bottom bar, the same shape as every other module's (see ModuleTabBar): Home, the
 * module's hub, New, Reports, and Menu for the sidebar. What New starts with, what it can be set
 * to, and the shortcut kept for someone who may add nothing come from the server's description.
 */
import { StackActions, useNavigation, useNavigationState, useRoute } from "@react-navigation/native";
import React from "react";

import { IconName } from "@/components/AppIcon";
import { BottomBar } from "@/components/BottomBar";
import { useNewMenu } from "@/components/useNewMenu";
import { useSideNav } from "@/store/sideNavStore";
import { useTheme } from "@/theme";

import { useLayerManifest } from "./hooks";
import { safeIcon } from "./fields";
import { onShortcut } from "./tabs";

export function LayerTabBar() {
  const { colors } = useTheme();
  const navigation = useNavigation<any>();
  const openNav = useSideNav((s) => s.openNav);
  const manifest = useLayerManifest();
  // The buttons name the module they belong to. Left unnamed, "Hub" was answered by whichever
  // module had been opened last, so Broiler's button could land on Inventory.
  const route = useRoute();
  const within = (screen: string, params?: object) =>
    navigation.navigate({ name: route.name, key: route.key, params: { screen, params } });

  // Which screen of the Layer stack is showing, so the bar does not claim the hub while a list is open.
  const where = useNavigationState((state) => {
    const route = state?.routes?.[state.index ?? 0];
    const nested = route?.state as
      { index?: number; routes?: { name: string; params?: { only?: string; key?: string } }[] } | undefined;
    const current = nested?.routes?.[nested.index ?? 0];
    // Before the first move inside the module, the screen asked for is only in the params.
    const asked = (route?.params as { screen?: string } | undefined)?.screen;
    return { name: current?.name ?? asked ?? "Hub", only: current?.params?.only, key: current?.params?.key };
  });

  // What New starts with: the everyday documents the server names. A server that names none yet
  // gets the module's shortcut alone.
  const everyday = manifest.data?.everyday
    ?? (manifest.data?.shortcut ? [manifest.data.shortcut.key] : []);
  // A fresh form each time, even where one is already open underneath.
  const inner = useNavigationState((state) => state?.routes?.[state.index ?? 0]?.state?.key);
  const push = (screen: string, params?: object) =>
    inner ? navigation.dispatch({ ...StackActions.push(screen, params), target: inner }) : within(screen, params);

  // A document goes by its own key, a master by a marked one, in case the two share a name.
  const choices = (manifest.data?.sections ?? []).flatMap((s) => s.items
    .filter((i) => i.kind !== "report" && i.actions.add)
    .map((i) => ({
      key: i.kind === "doc" ? i.key : `${i.kind}:${i.key}`,
      title: i.title, icon: i.app_icon ?? i.icon, group: s.label,
      go: () => push("Form", { key: i.key, kind: i.kind }),
    })));
  const add = useNewMenu("layer", choices, everyday);

  // With nothing to add, the shortcut keeps New's place: it falls back to the first register the user
  // can open, and a slot with nothing behind it stays, dimmed, rather than the row shrinking.
  const firstDoc = manifest.data?.sections.flatMap((s) => s.items).find((i) => i.kind === "doc");
  const shortcut = manifest.data?.shortcut
    ?? (firstDoc ? { kind: "doc" as const, key: firstDoc.key, label: firstDoc.title, icon: firstDoc.app_icon ?? "" } : null);
  const hasReports = !!manifest.data?.sections.some((s) => s.items.some((i) => i.kind === "report"));
  const onHub = where.name === "Hub" && !where.only;
  const onReports = where.name === "Hub" && where.only === "report";

  const items: { key: string; label: string; icon: IconName; on: boolean; go: () => void; off?: boolean }[] = [
    { key: "home", label: "Home", icon: "home-outline", on: false, go: () => navigation.navigate("App", { screen: "Home" }) },
    { key: "module", label: "Layer", icon: "view-grid-outline", on: onHub, go: () => within("Hub", {}) },
    ...(choices.length ? [] : [{
      key: "shortcut", label: shortcut?.label ?? "Entries", icon: safeIcon(shortcut?.icon, "clipboard-text-outline"),
      on: onShortcut(where, shortcut?.key), off: !shortcut,
      go: () => { if (shortcut) within("List", { kind: shortcut.kind, key: shortcut.key }); },
    }]),
    { key: "reports", label: "Reports", icon: "chart-bar", on: onReports, off: !hasReports,
      go: () => hasReports && within("Hub", { only: "report" }) },
    { key: "menu", label: "Menu", icon: "menu", on: false, go: () => openNav("layer") },
  ];

  return <BottomBar items={items} color={colors.layer} add={add} raised={where.name === "Hub" || where.name === "List"
    || where.name === "Report" || where.name === "Page"} />;
}
