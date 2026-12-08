import { useQuery } from "@tanstack/react-query";
import React, { useState } from "react";
import { Pressable, Text, View } from "react-native";

import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import { makeStyles, spacing, type, useTheme } from "@/theme";
import { ListFilterValues, MONTHS } from "@/utils/listFilters";
import { AppIcon } from "./AppIcon";
import { FilterCell, FilterGrid } from "./FilterGrid";
import { FormControl } from "./form";

interface FilterOptions {
  years: number[];
  places: Record<string, { id: number | string; name: string }[]>;
}

/**
 * The boxes above a register: From and To, and where the register has them on
 * the website, Month, Year and its place boxes behind "More filters".
 */
export function ListFilterBar({ values, optionsPath, places, dated = true, changed, onChange, onReset }: {
  values: ListFilterValues;
  /** Where the years and places come from. Left out, only the dates show. */
  optionsPath?: string;
  /** The place boxes, for a register that has any. */
  places?: { param: string; label: string; all: string }[];
  /** False for a register with no date column: its place boxes alone, always open. */
  dated?: boolean;
  /** Whether anything differs from how the register opened. */
  changed: boolean;
  onChange: (patch: Partial<ListFilterValues>) => void;
  onReset: () => void;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  const [open, setOpen] = useState(false);
  const { data } = useQuery({
    queryKey: ["listFilters", optionsPath],
    queryFn: async () => (await http.get<Envelope<FilterOptions>>(optionsPath!)).data.data,
    enabled: !!optionsPath,
  });
  const set = [values.month, values.year, ...Object.values(values.places)].filter(Boolean).length;
  // A box put back to "All" is dropped, so the filters read as untouched again.
  const pick = (param: string, picked: string) => {
    const next = { ...values.places, [param]: picked };
    if (!picked) delete next[param];
    onChange({ places: next });
  };

  return (
    <View style={styles.bar}>
      {dated ? (
      <View style={styles.dates}>
        <View style={styles.date}>
          <FormControl field={{ name: "from", label: "From", type: "date", filter: true }}
                       value={values.from} onChange={(from) => onChange({ from })} />
        </View>
        <View style={styles.date}>
          <FormControl field={{ name: "to", label: "To", type: "date", filter: true }}
                       value={values.to} onChange={(to) => onChange({ to })} />
        </View>
        {values.from || values.to ? (
          <Pressable style={styles.clear} hitSlop={8} accessibilityLabel="Clear the date range"
                     onPress={() => onChange({ from: "", to: "" })}>
            <AppIcon name="close-circle-outline" size={20} color={colors.textMuted} />
          </Pressable>
        ) : null}
      </View>
      ) : null}

      {optionsPath && (open || !dated) ? (
        <FilterGrid>
          {dated ? (<>
          <FilterCell>
            <FormControl field={{ name: "month", label: "Month", type: "select", filter: true,
                                  options: MONTHS, clearLabel: "All" }}
                         value={values.month} onChange={(month) => onChange({ month })} />
          </FilterCell>
          <FilterCell>
            <FormControl field={{ name: "year", label: "Year", type: "select", filter: true, clearLabel: "All",
                                  options: (data?.years ?? []).map((y) => ({ value: String(y), label: String(y) })) }}
                         value={values.year} onChange={(year) => onChange({ year })} />
          </FilterCell>
          </>) : null}
          {(places ?? []).map((box) => (
            <FilterCell key={box.param}>
              <FormControl field={{ name: box.param, label: box.label, type: "select", filter: true,
                                    clearLabel: box.all,
                                    options: (data?.places?.[box.param] ?? []).map(
                                      (p) => ({ value: String(p.id), label: p.name })) }}
                           value={values.places[box.param] ?? ""}
                           onChange={(picked) => pick(box.param, picked)} />
            </FilterCell>
          ))}
        </FilterGrid>
      ) : null}

      {optionsPath && (dated || changed) ? (
        <View style={styles.under}>
          {dated ? (
            <Pressable onPress={() => setOpen((o) => !o)} accessibilityRole="button" hitSlop={10}>
              <Text style={styles.link}>
                {open ? "Fewer filters" : "More filters"}{set ? ` (${set} set)` : ""}
              </Text>
            </Pressable>
          ) : <View />}
          {changed ? (
            <Pressable onPress={onReset} accessibilityRole="button" hitSlop={10}>
              <Text style={styles.link}>Reset</Text>
            </Pressable>
          ) : null}
        </View>
      ) : null}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  bar: { gap: spacing.sm, marginBottom: spacing.sm },
  dates: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  date: { flex: 1, minWidth: 0 },
  clear: { padding: spacing.xs },
  under: { flexDirection: "row", alignItems: "center", justifyContent: "space-between" },
  link: { ...type.label, color: colors.tint },
}));
