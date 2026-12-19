import React from "react";
import { Pressable, Text, View } from "react-native";

import { AppIcon } from "@/components/AppIcon";
import { FilterCell } from "@/components/FilterGrid";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";

/** A filter that opens a pick list: its name small above what is chosen. */
export function RouteFilterBox({ label, value, onPress }: {
  label: string; value: string; onPress: () => void;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  return (
    <FilterCell>
      <Pressable style={styles.box} onPress={onPress} accessibilityRole="button" accessibilityLabel={label}>
        <View style={styles.text}>
          <Text style={styles.label}>{label}</Text>
          <Text style={styles.value} numberOfLines={1}>{value}</Text>
        </View>
        <AppIcon name="chevron-down" size={16} color={colors.textMuted} />
      </Pressable>
    </FilterCell>
  );
}

/** A filter that is a date: its name above the date field. */
export function RouteFilterField({ label, children }: { label: string; children: React.ReactNode }) {
  const styles = useStyles();
  return (
    <FilterCell>
      <View style={styles.field}>
        <Text style={styles.label}>{label}</Text>
        {children}
      </View>
    </FilterCell>
  );
}

const useStyles = makeStyles((colors) => ({
  box: {
    flexDirection: "row", alignItems: "center", borderWidth: 1, borderColor: colors.border,
    borderRadius: radius.sm, paddingHorizontal: spacing.sm, paddingVertical: spacing.xs,
    backgroundColor: colors.surface,
  },
  text: { flex: 1 },
  label: { fontSize: 10, color: colors.textMuted },
  value: { ...type.label, color: colors.text },
  field: { gap: 2 },
}));
