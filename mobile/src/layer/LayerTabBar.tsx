/**
 * Layer's own bottom bar, the same shape as every other module's (see ModuleTabBar): Home, the
 * module's hub, its one shortcut, Reports, and Menu for the sidebar. What the shortcut is, and
 * whether there is one, comes from the server's description of the module.
 */
import { useNavigation, useNavigationState } from "@react-navigation/native";
import React from "react";
import { Pressable, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { AppIcon, IconName } from "@/components/AppIcon";
import { useSideNav } from "@/store/sideNavStore";
import { makeStyles, spacing, type, useTheme, withAlpha } from "@/theme";

import { useLayerManifest } from "./hooks";
import { safeIcon } from "./fields";
import { onShortcut } from "./tabs";

export function LayerTabBar() {
  const styles = useStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const navigation = useNavigation<any>();
  const openNav = useSideNav((s) => s.openNav);
  const manifest = useLayerManifest();

  // Which screen of the Layer stack is showing, so the bar does not claim the hub while a list is open.
  const where = useNavigationState((state) => {
    const route = state?.routes?.[state.index ?? 0];
    const nested = route?.state as
      { index?: number; routes?: { name: string; params?: { only?: string; key?: string } }[] } | undefined;
    const current = nested?.routes?.[nested.index ?? 0];
    return { name: current?.name ?? "Hub", only: current?.params?.only, key: current?.params?.key };
  });

  // Always five in a row, as in every other module. The shortcut falls back to the first register the
  // user can open; a slot with nothing behind it stays in place, dimmed, rather than the row shrinking.
  const firstDoc = manifest.data?.sections.flatMap((s) => s.items).find((i) => i.kind === "doc");
  const shortcut = manifest.data?.shortcut
    ?? (firstDoc ? { kind: "doc" as const, key: firstDoc.key, label: firstDoc.title, icon: firstDoc.app_icon ?? "" } : null);
  const hasReports = !!manifest.data?.sections.some((s) => s.items.some((i) => i.kind === "report"));
  const onHub = where.name === "Hub" && !where.only;
  const onReports = where.name === "Hub" && where.only === "report";

  const items: { key: string; label: string; icon: IconName; on: boolean; go: () => void; off?: boolean }[] = [
    { key: "home", label: "Home", icon: "home-outline", on: false, go: () => navigation.navigate("App", { screen: "Home" }) },
    { key: "module", label: "Layer", icon: "view-grid-outline", on: onHub, go: () => navigation.navigate("Hub", {}) },
    {
      key: "shortcut", label: shortcut?.label ?? "Entries", icon: safeIcon(shortcut?.icon, "clipboard-text-outline"),
      on: onShortcut(where, shortcut?.key), off: !shortcut,
      go: () => shortcut && navigation.navigate("List", { kind: shortcut.kind, key: shortcut.key }),
    },
    { key: "reports", label: "Reports", icon: "chart-bar", on: onReports, off: !hasReports,
      go: () => hasReports && navigation.navigate("Hub", { only: "report" }) },
    { key: "menu", label: "Menu", icon: "menu", on: false, go: () => openNav("layer") },
  ];

  return (
    <View style={[styles.bar, { paddingBottom: Math.max(insets.bottom, spacing.xs) }]}>
      {items.map((item) => (
        <Pressable key={item.key} style={[styles.item, item.off && { opacity: 0.4 }]} onPress={item.go}
          accessibilityRole="button" accessibilityState={{ selected: item.on, disabled: !!item.off }}
          accessibilityLabel={item.label}>
          <View style={[styles.iconWrap, item.on && { backgroundColor: withAlpha(colors.layer, 0.16) }]}>
            <AppIcon name={item.icon} size={22} color={item.on ? colors.layer : undefined} />
          </View>
          <Text style={[styles.label, item.on && { color: colors.layer, fontWeight: "700" }]} numberOfLines={1}>
            {item.label}
          </Text>
        </Pressable>
      ))}
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  bar: { flexDirection: "row", backgroundColor: c.surface, borderTopWidth: 1, borderTopColor: c.border, paddingTop: spacing.xs },
  item: { flex: 1, alignItems: "center", gap: 2 },
  iconWrap: { paddingHorizontal: spacing.sm, paddingVertical: 2, borderRadius: 999 },
  label: { ...type.caption, color: c.textMuted, fontSize: 10 },
}));
