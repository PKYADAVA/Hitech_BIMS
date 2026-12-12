/**
 * The bottom bar Home and every module share: its buttons in a row, and New in the middle opening a
 * short list of what the user adds (see NewSheet).
 */
import React, { useState } from "react";
import { Pressable, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { AppIcon } from "@/components/AppIcon";
import { NewMenu, NewSheet } from "@/components/NewSheet";
import { makeStyles, shadow, spacing, type, useTheme, withAlpha } from "@/theme";

/** How far the raised New button stands above the bar. */
const LIFT = 22;

export interface BarItem {
  key: string;
  label: string;
  icon: string;
  on: boolean;
  go: () => void;
  off?: boolean;
}

export function BottomBar({ items, color, add, raised }: {
  items: BarItem[];
  color: string;
  /** What New offers; with nothing this user may add there is no New button. */
  add?: NewMenu;
  /** Stands New above the bar. Off on forms, where it would cover what is being filled in. */
  raised: boolean;
}) {
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const [open, setOpen] = useState(false);
  const has = !!add?.choices.length;
  const lift = raised && has ? LIFT : 0;
  const bottom = Math.max(insets.bottom, spacing.xs);

  const button = (item: BarItem) => (
    <Pressable key={item.key} style={[styles.item, item.off && { opacity: 0.4 }]} onPress={item.go}
      accessibilityRole="button" accessibilityState={{ selected: item.on, disabled: !!item.off }}
      accessibilityLabel={item.label}>
      <View style={[styles.iconWrap, item.on && { backgroundColor: withAlpha(color, 0.16) }]}>
        <AppIcon name={item.icon as any} size={22} color={item.on ? color : undefined} />
      </View>
      <Text style={[styles.label, item.on && { color, fontWeight: "700" }]} numberOfLines={1}>{item.label}</Text>
    </Pressable>
  );

  // New sits between the two halves of the row.
  const half = Math.ceil(items.length / 2);

  return (
    // box-none: the strip beside a raised button still belongs to the page under it.
    <View pointerEvents="box-none" style={{ marginTop: -lift }}>
      <View style={[styles.back, { top: lift }]} />
      <View pointerEvents="box-none" style={[styles.row, { paddingBottom: bottom }]}>
        {(has ? items.slice(0, half) : items).map((item) => (
          <View key={item.key} style={[styles.slot, { paddingTop: lift + spacing.xs }]}>{button(item)}</View>
        ))}
        {has ? (
          <Pressable style={[styles.item, styles.slot, { paddingTop: lift ? 0 : spacing.xs }]}
            // With one thing to add and nothing else to pick, New opens its form.
            onPress={() => (add!.choices.length === 1 ? add!.choices[0].go() : setOpen(true))}
            accessibilityRole="button" accessibilityLabel="New">
            <View style={[lift ? styles.fab : styles.flat, { backgroundColor: color }]}>
              <AppIcon name="plus" size={lift ? 28 : 20} color="#fff" />
            </View>
            <Text style={[styles.label, { color, fontWeight: "700" }]}>New</Text>
          </Pressable>
        ) : null}
        {has ? items.slice(half).map((item) => (
          <View key={item.key} style={[styles.slot, { paddingTop: lift + spacing.xs }]}>{button(item)}</View>
        )) : null}
      </View>

      {open && add ? <NewSheet menu={add} color={color} bottom={bottom} onClose={() => setOpen(false)} /> : null}
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  back: {
    position: "absolute", left: 0, right: 0, bottom: 0,
    backgroundColor: c.surface, borderTopWidth: 1, borderTopColor: c.border,
  },
  row: { flexDirection: "row", alignItems: "flex-start" },
  slot: { flex: 1 },
  item: { alignItems: "center", gap: 2 },
  iconWrap: { paddingHorizontal: spacing.sm, paddingVertical: 2, borderRadius: 999 },
  label: { ...type.caption, color: c.textMuted, fontSize: 10 },
  fab: {
    width: 50, height: 50, borderRadius: 25, borderWidth: 4, borderColor: c.surface,
    alignItems: "center", justifyContent: "center", ...shadow(3),
  },
  flat: { width: 34, height: 26, borderRadius: 13, alignItems: "center", justifyContent: "center" },
}));
