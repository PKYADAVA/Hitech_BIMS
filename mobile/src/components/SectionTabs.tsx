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

  return (
    <View style={{ backgroundColor: colour }}>
      <ScrollView ref={scroller} horizontal showsHorizontalScrollIndicator={false}
                  contentContainerStyle={styles.strip} keyboardShouldPersistTaps="handled">
        {found.section.tiles.map((tile, i) => {
          const on = tile.key === found.tile.key;
          const tint = iconColour(i);
          return (
            <Pressable
              key={tile.key}
              style={[styles.tab, on && styles.tabOn]}
              accessibilityRole="tab"
              accessibilityState={{ selected: on }}
              onPress={on ? undefined : () => replace(tile.target.screen, tile.target.params)}
              // The open tab is brought into view, wherever it sits in the strip.
              onLayout={on ? (e) => scroller.current?.scrollTo(
                { x: Math.max(0, e.nativeEvent.layout.x - spacing.xl), animated: false }) : undefined}
            >
              <View style={[styles.icon, { backgroundColor: withAlpha(tint, 0.14) }]}>
                <AppIcon emoji={tile.icon} size={19} color={tint} />
              </View>
              <Text style={[styles.label, on && { color: tint, fontWeight: "800" }]} numberOfLines={3}>
                {tile.title}
              </Text>
            </Pressable>
          );
        })}
      </ScrollView>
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
  strip: { paddingHorizontal: spacing.md, paddingBottom: spacing.sm, gap: spacing.sm },
  // A quarter of a narrow phone and a bit, so the next tile peeks in and says "scroll".
  tab: {
    width: 78, minHeight: 62, alignItems: "center", justifyContent: "center", gap: 2,
    paddingHorizontal: spacing.xs, paddingVertical: spacing.xs,
    borderRadius: 12, borderWidth: 2, borderColor: "transparent",
    backgroundColor: colors.surface, opacity: 0.86,
  },
  tabOn: { opacity: 1, borderColor: colors.text },
  icon: { width: 30, height: 30, borderRadius: 10, alignItems: "center", justifyContent: "center" },
  label: { ...type.caption, fontSize: 11, lineHeight: 13, textAlign: "center", color: colors.text },
}));
