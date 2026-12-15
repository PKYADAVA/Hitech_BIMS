import React, { createContext, useContext, useRef } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";

import { MODULES, ModuleKey } from "@/config/catalog";
import { buildSections, iconColour, sectionFor } from "@/config/hubSections";
import { usePermissionsStore } from "@/store/permissionsStore";
import { makeStyles, spacing, type, withAlpha } from "@/theme";
import { AppIcon } from "./AppIcon";
import { Collapsible, HideOnScrollProvider } from "./HideOnScroll";

/** Which module's stack a screen is open in; none outside a module. */
export const ModuleKeyContext = createContext<ModuleKey | null>(null);

type ScreenProps = {
  route: { name: string; params?: object };
  navigation: unknown;
};

/**
 * The other tabs of the open screen's section, as tiles in a strip that scrolls
 * under the header, so moving between them needs no trip back to the module
 * page. Switching replaces the screen, so Back still returns to the module.
 */
function SectionTabs({ moduleKey, route, navigation }: ScreenProps & { moduleKey: ModuleKey }) {
  const styles = useStyles();
  const canTab = usePermissionsStore((s) => s.canTab);
  const webScreens = usePermissionsStore((s) => s.webScreens);
  const scroller = useRef<ScrollView>(null);

  const found = sectionFor(buildSections(moduleKey, canTab, webScreens), route.name, route.params);
  if (!found || found.section.tiles.length < 2) return null;
  const colour = MODULES[moduleKey].color;
  const { replace } = navigation as { replace: (screen: string, params?: object) => void };
  // Messaging never has more than four tabs a section, so they share the width;
  // a pair is wide enough to put the name beside its icon.
  const fill = moduleKey === "sms" && found.section.tiles.length <= 4;
  const pair = fill && found.section.tiles.length === 2;

  const tabs = found.section.tiles.map((tile, i) => {
    const on = tile.key === found.tile.key;
    const tint = iconColour(i);
    return (
      <Pressable
        key={tile.key}
        style={[styles.tab, fill ? styles.tabFill : styles.tabFixed, pair && styles.tabPair,
                on && styles.tabOn]}
        accessibilityRole="tab"
        accessibilityState={{ selected: on }}
        onPress={on ? undefined : () => replace(tile.target.screen, tile.target.params)}
        // The open tab is brought into view, wherever it sits in the strip.
        onLayout={on ? (e) => scroller.current?.scrollTo(
          { x: Math.max(0, e.nativeEvent.layout.x - spacing.xl), animated: false }) : undefined}
      >
        <View style={[styles.icon, { backgroundColor: withAlpha(tint, 0.14) }]}>
          <AppIcon emoji={tile.icon} size={15} color={tint} />
        </View>
        {/* A box of two lines, so icons stay level whether a name takes one or two. */}
        <View style={pair ? styles.labelBeside : fill && styles.labelUnder}>
          <Text style={[styles.label, pair && styles.labelWide,
                        on && { color: tint, fontWeight: "800" }]} numberOfLines={3}>
            {tile.title}
          </Text>
        </View>
      </Pressable>
    );
  });

  // Tabs that share the width need a plain row: a scrolling one sizes each by its name.
  return (
    <View style={{ backgroundColor: colour }}>
      {fill ? (
        <View style={styles.strip}>{tabs}</View>
      ) : (
        <ScrollView ref={scroller} horizontal showsHorizontalScrollIndicator={false}
                    contentContainerStyle={styles.strip} keyboardShouldPersistTaps="handled">
          {tabs}
        </ScrollView>
      )}
    </View>
  );
}

/** A screen with its section's strip above it. Wrap once, outside any render. */
export function withSectionTabs<P extends object>(Screen: React.ComponentType<P>) {
  return function Tabbed(props: P) {
    const moduleKey = useContext(ModuleKeyContext);
    const { route, navigation } = props as unknown as ScreenProps;
    return (
      <HideOnScrollProvider>
        <View style={{ flex: 1 }}>
          {moduleKey ? (
            <Collapsible>
              <SectionTabs moduleKey={moduleKey} route={route} navigation={navigation} />
            </Collapsible>
          ) : null}
          <Screen {...props} />
        </View>
      </HideOnScrollProvider>
    );
  };
}

const useStyles = makeStyles((colors) => ({
  strip: { flexDirection: "row", paddingHorizontal: spacing.md, paddingBottom: spacing.sm, gap: spacing.sm },
  tab: {
    minHeight: 50, alignItems: "center", justifyContent: "center", gap: 1,
    paddingHorizontal: 0, paddingVertical: 3,
    borderRadius: 10, borderWidth: 2, borderColor: "transparent",
    backgroundColor: colors.surface, opacity: 0.86,
  },
  // Narrow enough that the fifth tile is cut off on a small phone, which says "scroll".
  tabFixed: { width: 76 },
  tabFill: { flex: 1 },
  tabPair: { flexDirection: "row", minHeight: 44, gap: spacing.sm, paddingHorizontal: spacing.sm },
  tabOn: { opacity: 1, borderColor: colors.text },
  icon: { width: 24, height: 24, borderRadius: 8, alignItems: "center", justifyContent: "center" },
  labelUnder: { height: 24, alignSelf: "stretch", justifyContent: "center" },
  labelBeside: { flexShrink: 1 },
  label: { ...type.caption, fontSize: 10, lineHeight: 12, textAlign: "center", color: colors.text },
  labelWide: { fontSize: 12, lineHeight: 15, textAlign: "left" },
}));
