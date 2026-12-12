/**
 * The pieces of the website's form layout: centred headings, a name over each
 * box, grey boxes for what nobody can type.
 */
import React from "react";
import { Text, View } from "react-native";

import { makeStyles, spacing, type } from "@/theme";

export const shown = (v: unknown) => (v === null || v === undefined || v === "" ? "—" : String(v));

/** A section's name, centred, as the website heads each block. */
export function Title({ children }: { children: string }) {
  const styles = useWebStyles();
  return <Text style={styles.title} accessibilityRole="header">{children}</Text>;
}

/** A figure nobody can type: the website's grey box. */
export function Fixed({ value, strong }: { value: unknown; strong?: boolean }) {
  const styles = useWebStyles();
  return (
    <View style={[styles.field, styles.fixed]}>
      <Text style={[styles.figure, strong && styles.strong]}>{shown(value)}</Text>
    </View>
  );
}

/** A name over its box or boxes. */
export function Stacked({ name, values }: { name: string; values: unknown[] }) {
  const styles = useWebStyles();
  return (
    <View style={styles.stacked}>
      <Text style={styles.over} numberOfLines={1} adjustsFontSizeToFit>{name}</Text>
      <View style={styles.boxes}>{values.map((v, i) => <Fixed key={i} value={v} />)}</View>
    </View>
  );
}

export const useWebStyles = makeStyles((colors) => ({
  title: {
    ...type.title, color: colors.tint, textAlign: "center",
    marginTop: spacing.sm, marginBottom: 2,
  },
  halves: { flexDirection: "row", alignItems: "flex-start", gap: spacing.sm },
  half: { flex: 1, minWidth: 0, gap: 6 },
  stacked: { minWidth: 0 },
  over: { ...type.caption, color: colors.text, fontWeight: "700" },
  boxes: { flexDirection: "row", gap: 4 },
  field: {
    flex: 1, minWidth: 0, minHeight: 34, justifyContent: "center",
    borderWidth: 1, borderColor: colors.borderStrong, borderRadius: 6,
    paddingHorizontal: spacing.sm, paddingVertical: 4,
  },
  fixed: { backgroundColor: colors.surfaceAlt, borderColor: colors.border },
  figure: { ...type.body, color: colors.text },
  strong: { fontWeight: "800" },
}));
