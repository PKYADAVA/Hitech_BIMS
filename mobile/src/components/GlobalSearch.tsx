/**
 * The ways into the global search: a bar at the top of Home, a short box in the title row of each
 * module's own page, and a magnifier on the sub menu pages, which already search their own list.
 */
import { useNavigation } from "@react-navigation/native";
import React from "react";
import { Pressable, Text, useWindowDimensions } from "react-native";

import { AppIcon } from "@/components/AppIcon";
import { syncIsQuiet } from "@/components/SyncStatusChip";
import { useSyncSummary } from "@/offline/useSync";
import { makeStyles, radius, spacing, type, useTheme, withAlpha } from "@/theme";

const LABEL = "Search pages and records";

/** A bar that sits on a coloured header. */
export function GlobalSearchBar() {
  const styles = useStyles();
  const { colors } = useTheme();
  const navigation = useNavigation<any>();
  return (
    <Pressable
      onPress={() => navigation.navigate("Search")}
      style={({ pressed }) => [styles.bar, pressed && { opacity: 0.7 }]}
      accessibilityRole="search"
      accessibilityLabel={LABEL}
    >
      <AppIcon name="magnify" size={20} color={withAlpha(colors.onDark, 0.75)} />
      <Text style={styles.text}>{LABEL}</Text>
    </Pressable>
  );
}

export function GlobalSearchButton({ navigation, tint }: { navigation: any; tint: string }) {
  return (
    <Pressable onPress={() => navigation.navigate("Search")} hitSlop={10}
               accessibilityRole="button" accessibilityLabel={LABEL}>
      <AppIcon name="magnify" size={24} color={tint} />
    </Pressable>
  );
}

/**
 * The box that shares a module page's title row with its name, the connection status and the bell.
 * Just the magnifier where a long module name, or a status with something to say, leaves no room.
 */
export function GlobalSearchPill({ title }: { title: string }) {
  const styles = useStyles();
  const { colors } = useTheme();
  const navigation = useNavigation<any>();
  const { width } = useWindowDimensions();
  const quiet = syncIsQuiet(useSyncSummary());
  if (title.length > 10 || !quiet) return <GlobalSearchButton navigation={navigation} tint={colors.onDark} />;
  return (
    <Pressable
      onPress={() => navigation.navigate("Search")}
      hitSlop={6}
      style={({ pressed }) => [styles.pill, { width: Math.min(160, Math.max(96, width - 264)) },
                               pressed && { opacity: 0.7 }]}
      accessibilityRole="search"
      accessibilityLabel={LABEL}
    >
      <AppIcon name="magnify" size={18} color={withAlpha(colors.onDark, 0.75)} />
      <Text style={styles.text} numberOfLines={1}>Search</Text>
    </Pressable>
  );
}

const useStyles = makeStyles((colors) => ({
  bar: {
    flexDirection: "row", alignItems: "center", gap: spacing.xs,
    paddingHorizontal: spacing.md, paddingVertical: spacing.sm,
    marginHorizontal: spacing.lg, marginBottom: spacing.md, borderRadius: radius.md,
    backgroundColor: withAlpha(colors.onDark, 0.14),
  },
  text: { ...type.body, color: withAlpha(colors.onDark, 0.75) },
  pill: {
    flexDirection: "row", alignItems: "center", gap: spacing.xs,
    paddingHorizontal: spacing.sm, paddingVertical: 5, borderRadius: radius.md,
    backgroundColor: withAlpha(colors.onDark, 0.16),
  },
}));
