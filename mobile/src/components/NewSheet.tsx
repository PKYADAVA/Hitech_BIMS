/**
 * The list New opens, and in the same place, the choosing of what goes on it.
 */
import React, { useState } from "react";
import { Modal, Pressable, ScrollView, Text, useWindowDimensions, View } from "react-native";

import { AppIcon } from "@/components/AppIcon";
import { Button } from "@/components/ui";
import { iconColour } from "@/config/hubSections";
import { makeStyles, radius, spacing, type, useTheme, withAlpha } from "@/theme";

export interface NewChoice {
  key: string;
  title: string;
  icon: string;
  /** The heading it is picked from: a module on Home, a menu section inside one. */
  group: string;
  go: () => void;
}

export interface NewMenu {
  choices: NewChoice[];
  shown: NewChoice[];
  choose: (keys?: string[]) => void;
}

export function NewSheet({ menu, color, bottom, onClose }: {
  menu: NewMenu; color: string; bottom: number; onClose: () => void;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  const { height } = useWindowDimensions();
  // The keys ticked while choosing; null while the list itself is showing.
  const [draft, setDraft] = useState<string[] | null>(null);
  // What was on New when choosing began. These head the list and stay put while being unticked.
  const [before, setBefore] = useState<string[]>([]);

  const close = () => {
    setDraft(null);
    onClose();
  };
  const toggle = (key: string) =>
    setDraft((d) => (d!.includes(key) ? d!.filter((k) => k !== key) : [...d!, key]));
  const customise = () => {
    const keys = menu.shown.map((c) => c.key);
    setBefore(keys);
    setDraft(keys);
  };
  const others = menu.choices.filter((c) => !before.includes(c.key));
  const groups = [
    { title: "On New now", rows: menu.shown.filter((c) => before.includes(c.key)) },
    ...Array.from(new Set(others.map((c) => c.group)))
      .map((title) => ({ title, rows: others.filter((c) => c.group === title) })),
  ].filter((g) => g.rows.length);
  const twice = (title: string) => menu.shown.filter((c) => c.title === title).length > 1;

  return (
    <Modal visible transparent animationType="fade" statusBarTranslucent onRequestClose={close}>
      <Pressable style={styles.dim} onPress={close} accessibilityLabel="Close" />
      <View style={[styles.sheet, { paddingBottom: bottom + spacing.sm }]}>
        <View style={styles.head}>
          <Text style={styles.title}>{draft ? "Choose what New shows" : "Add new"}</Text>
          {draft ? null : (
            <Pressable style={styles.custom} hitSlop={8} onPress={customise}
              accessibilityRole="button" accessibilityLabel="Customise">
              <AppIcon name="pencil-outline" size={16} color={colors.tint} />
              <Text style={styles.customText}>Customise</Text>
            </Pressable>
          )}
          <Pressable onPress={close} hitSlop={10} accessibilityRole="button" accessibilityLabel="Close">
            <AppIcon name="close" size={22} color={colors.textMuted} />
          </Pressable>
        </View>

        <ScrollView style={{ maxHeight: height * 0.55 }}>
          {draft ? groups.map((group) => (
            <View key={group.title}>
              <Text style={styles.group}>{group.title}</Text>
              {group.rows.map((c) => {
                const on = draft.includes(c.key);
                return (
                  <Pressable key={c.key} style={styles.entry} onPress={() => toggle(c.key)}
                    accessibilityRole="checkbox" accessibilityState={{ checked: on }} accessibilityLabel={c.title}>
                    <AppIcon name={on ? "checkbox-marked" : "checkbox-blank-outline"} size={22}
                             color={on ? color : colors.textMuted} />
                    <Text style={styles.entryText}>{c.title}</Text>
                  </Pressable>
                );
              })}
            </View>
          )) : menu.shown.map((c, i) => (
            <Pressable key={c.key} style={({ pressed }) => [styles.entry, pressed && { opacity: 0.6 }]}
              onPress={() => { close(); c.go(); }}
              accessibilityRole="button" accessibilityLabel={`New ${c.title}`}>
              <View style={[styles.icon, { backgroundColor: withAlpha(iconColour(i), 0.14) }]}>
                <AppIcon emoji={c.icon} size={18} color={iconColour(i)} />
              </View>
              <Text style={styles.entryText}>{c.title}</Text>
              {twice(c.title) ? <Text style={styles.from}>{c.group}</Text> : null}
            </Pressable>
          ))}
          {!draft && !menu.shown.length
            ? <Text style={styles.none}>Nothing picked yet. Tap Customise.</Text> : null}
        </ScrollView>

        {draft ? (
          <View style={styles.foot}>
            <View style={styles.half}>
              <Button title="Reset" variant="ghost" onPress={() => { menu.choose(undefined); setDraft(null); }} />
            </View>
            <View style={styles.half}>
              <Button title="Done" disabled={!draft.length}
                      onPress={() => { menu.choose(draft); setDraft(null); }} />
            </View>
          </View>
        ) : null}
      </View>
    </Modal>
  );
}

const useStyles = makeStyles((c) => ({
  dim: { flex: 1, backgroundColor: "rgba(15,23,42,0.45)" },
  sheet: {
    backgroundColor: c.surface, borderTopLeftRadius: radius.xl, borderTopRightRadius: radius.xl,
    paddingHorizontal: spacing.lg, paddingTop: spacing.md,
  },
  head: { flexDirection: "row", alignItems: "center", gap: spacing.md, paddingBottom: spacing.xs },
  title: { ...type.h3, color: c.text, flex: 1 },
  custom: { flexDirection: "row", alignItems: "center", gap: 4 },
  customText: { ...type.caption, color: c.tint, fontWeight: "700" },
  group: { ...type.caption, color: c.textMuted, fontWeight: "700", paddingTop: spacing.sm, paddingBottom: 2 },
  entry: {
    flexDirection: "row", alignItems: "center", gap: spacing.md, paddingVertical: spacing.sm,
    borderTopWidth: 1, borderTopColor: c.border,
  },
  icon: { width: 34, height: 34, borderRadius: 11, alignItems: "center", justifyContent: "center" },
  entryText: { ...type.body, fontWeight: "600", color: c.text, flex: 1 },
  from: { ...type.caption, color: c.textMuted },
  none: { ...type.body, color: c.textMuted, paddingVertical: spacing.md },
  foot: { flexDirection: "row", gap: spacing.md, paddingTop: spacing.sm },
  half: { flex: 1 },
}));
