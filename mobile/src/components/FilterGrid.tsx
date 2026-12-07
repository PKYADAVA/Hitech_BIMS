import React from "react";
import { View } from "react-native";

import { makeStyles, spacing } from "@/theme";

/** Filters two across in equal columns; a full-width one (a search box) takes its own line. */
export function FilterGrid({ children }: { children: React.ReactNode }) {
  const styles = useStyles();
  return <View style={styles.grid}>{children}</View>;
}

export function FilterCell({ children }: { children: React.ReactNode }) {
  const styles = useStyles();
  return <View style={styles.cell}>{children}</View>;
}

const useStyles = makeStyles(() => ({
  grid: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  // The cap keeps a lone last filter the same width as the others.
  cell: { flexGrow: 1, flexBasis: "46%", maxWidth: "49%", minWidth: 0 },
}));
