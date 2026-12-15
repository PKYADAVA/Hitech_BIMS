import React from "react";
import { Pressable, Text, View } from "react-native";

import { makeStyles, spacing, type } from "@/theme";

/** Filters two across in equal columns; a full-width one (a search box) takes its own line. */
export function FilterGrid({ children }: { children: React.ReactNode }) {
  const styles = useStyles();
  return <View style={styles.grid}>{children}</View>;
}

export function FilterCell({ children }: { children: React.ReactNode }) {
  const styles = useStyles();
  return <View style={styles.cell}>{children}</View>;
}

/**
 * The line under a short filter bar: "More filters", saying how many of the
 * hidden boxes are set, and Clear once anything differs from how it opened.
 */
export function FilterLinks({ open, onToggle, set, onClear, children }: {
  open: boolean;
  onToggle: () => void;
  set: number;
  /** Left out when there is nothing to clear. */
  onClear?: () => void;
  /** Another link, at the right-hand end. */
  children?: React.ReactNode;
}) {
  const styles = useStyles();
  return (
    <View style={styles.links}>
      <FilterLink title={`${open ? "Fewer filters" : "More filters"}${set ? ` (${set} set)` : ""}`}
        onPress={onToggle} />
      {onClear ? <FilterLink title="Clear" onPress={onClear} /> : null}
      {children ? <View style={styles.end}>{children}</View> : null}
    </View>
  );
}

export function FilterLink({ title, onPress, disabled }: {
  title: string; onPress: () => void; disabled?: boolean;
}) {
  const styles = useStyles();
  return (
    <Pressable onPress={onPress} disabled={disabled} accessibilityRole="button" hitSlop={10}>
      <Text style={styles.link}>{title}</Text>
    </Pressable>
  );
}

const useStyles = makeStyles((colors) => ({
  links: { flexDirection: "row", alignItems: "center", gap: spacing.lg, paddingVertical: spacing.sm },
  end: { marginLeft: "auto" },
  link: { ...type.label, color: colors.tint },
  grid: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  // The cap keeps a lone last filter the same width as the others.
  cell: { flexGrow: 1, flexBasis: "46%", maxWidth: "49%", minWidth: 0 },
}));
