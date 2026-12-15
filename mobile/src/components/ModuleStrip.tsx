/**
 * The modules in one row, swiped sideways, in the order of the website's top bar whatever order the
 * side menu has been given. It tops Home and every module's own page, where the one open is marked.
 * A module cut in half at the edge is what says there are more to swipe to.
 */
import { StackActions, useNavigation } from "@react-navigation/native";
import React, { useRef } from "react";
import { Pressable, ScrollView, Text, useWindowDimensions, View } from "react-native";

import { AppIcon, IconName } from "@/components/AppIcon";
import { NAV_ITEMS, NavItem } from "@/components/SideNav";
import { stripLayout, stripOffset } from "@/domain/moduleStrip";
import { usePermissionsStore } from "@/store/permissionsStore";
import { makeStyles, radius, spacing, type } from "@/theme";

/** Modules that are also bottom tabs, so they are reached through the tabs. */
const TABS = ["Broiler", "Hatchery", "Inventory"];
/** Names that would wrap to a second line, and so make the whole row taller, shortened. */
const SHORT: Record<string, string> = { hr: "HR", change_requests: "Requests", sms: "Messaging" };

export function ModuleStrip({ current }: { current?: string }) {
  const styles = useStyles();
  const navigation = useNavigation<any>();
  const { width } = useWindowDimensions();
  const scroller = useRef<ScrollView>(null);
  const canModule = usePermissionsStore((s) => s.canModule);
  const loaded = usePermissionsStore((s) => s.loaded);
  // NAV_ITEMS is written in the website's order. Home itself and the Sync Center are not modules.
  const modules = NAV_ITEMS.filter(
    (i) => i.key !== "dashboard" && i.key !== "offline" && (!loaded || canModule(i.key)));

  // Always to the module's own page: its sub menu and tabs, not wherever it was last left.
  const go = ({ key, target }: NavItem) => {
    if (!target || key === current) return;
    let root = navigation;
    while (root.getParent()) root = root.getParent();
    const hub = { screen: "Hub", params: key === "layer" ? {} : { reports: false } };
    if (TABS.includes(target)) return root.navigate("App", { screen: target, params: hub });
    const state = root.getState();
    // Module to module swaps the page rather than piling one on another.
    if (current && state.routes[state.index].name !== "App") root.dispatch(StackActions.replace(target, hub));
    else root.navigate(target, hub);
  };

  const at = modules.findIndex((m) => m.key === current);
  const layout = stripLayout(width, modules.length, spacing.lg, spacing.xs);

  return (
    <ScrollView ref={scroller} horizontal showsHorizontalScrollIndicator={false} style={styles.strip}
                contentContainerStyle={styles.row}
                // The module open is brought into view, wherever it falls in the row.
                onContentSizeChange={() => {
                  if (at > 0) scroller.current?.scrollTo({ x: stripOffset(at, layout, spacing.lg), animated: false });
                }}>
      {modules.map((m) => {
        const on = m.key === current;
        return (
          <Pressable
            key={m.key}
            style={({ pressed }) => [styles.item, { width: layout.item }, on && styles.itemOn, pressed && { opacity: 0.7 }]}
            onPress={() => go(m)}
            accessibilityRole="button"
            accessibilityState={{ selected: on }}
            accessibilityLabel={`${m.title} module`}
          >
            {/* White, because half the module colours are too dark to read on the navy header. */}
            <View style={styles.icon}>
              <AppIcon name={m.icon as IconName} size={26} color={m.color} />
            </View>
            <Text style={[styles.label, on && styles.labelOn]} numberOfLines={1}>{SHORT[m.key] ?? m.title}</Text>
          </Pressable>
        );
      })}
    </ScrollView>
  );
}

const useStyles = makeStyles((colors) => ({
  // Runs to the screen's edges, where the half module shows.
  strip: { flexGrow: 0, paddingBottom: 6 },
  row: { paddingHorizontal: spacing.lg, gap: spacing.xs },
  // Kept close round the icon and name, so the mark on the open module stays low.
  item: { alignItems: "center", gap: 2, paddingVertical: 3, borderRadius: radius.md },
  itemOn: { backgroundColor: "rgba(255,255,255,0.24)" },
  icon: {
    width: 44, height: 44, borderRadius: radius.md,
    alignItems: "center", justifyContent: "center", backgroundColor: "#fff",
  },
  label: { ...type.caption, color: colors.onDark, textAlign: "center", fontSize: 10, lineHeight: 13 },
  labelOn: { fontWeight: "800" },
}));
