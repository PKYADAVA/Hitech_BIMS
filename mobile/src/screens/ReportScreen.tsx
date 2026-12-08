import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import React, { useEffect, useLayoutEffect, useState } from "react";
import { Alert, FlatList, Linking, Pressable, Text, View } from "react-native";

import { useHideOnScroll } from "@/components/HideOnScroll";
import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import { FilterCell, FilterGrid } from "@/components/FilterGrid";
import { FormControl } from "@/components/form";
import { Card, EmptyOrError, Loading, SearchBar, StatTile } from "@/components/ui";
import { MEDIA_BASE_URL } from "@/config";
import { fileUrl } from "@/layer/files";
import { ModuleStackParams } from "@/navigation/types";
import { makeStyles, spacing, type, useTheme } from "@/theme";
import { pickFilter, ReportData, ReportFile, ReportFilter, reportFiles, reportParams, reportRow } from "@/utils/report";

type Props = NativeStackScreenProps<ModuleStackParams, "Report">;

/** A value longer than this takes the whole line (a narration, an account name). */
const LONG = 30;

/**
 * Generic report renderer: the report's filters, its totals as stat tiles and
 * one card per row.
 *
 * Reached only by reports with no web page behind their tile (reportTarget() sends
 * anything with a webReportName straight to ReportWebView instead), so this is
 * the report itself, not a summary in front of a fuller one. The server says
 * which filters a report takes, so adding one needs no change here.
 */
export function ReportScreen({ route, navigation }: Props) {
  const { scrollProps } = useHideOnScroll();
  const { colors } = useTheme();
  const styles = useStyles();
  const { title, path } = route.params;
  const [chosen, setChosen] = useState<Record<string, string>>({});
  // Typing is held back a moment so each letter is not its own request.
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [showMore, setShowMore] = useState(false);

  useLayoutEffect(() => {
    navigation.setOptions({ title });
  }, [navigation, title]);

  useEffect(() => {
    const timer = setTimeout(() => setChosen((c) => ({ ...c, ...typed })), 400);
    return () => clearTimeout(timer);
  }, [typed]);

  const params = reportParams(chosen);
  const q = useQuery({
    queryKey: ["report", path, params],
    queryFn: async () => (await http.get<Envelope<ReportData>>(path, { params })).data.data,
    staleTime: 60_000,
    // The filters stay put while the narrowed list is fetched.
    placeholderData: keepPreviousData,
  });

  if (q.isLoading) return <Loading label="Building report…" />;
  if (q.isError) {
    return <EmptyOrError icon="⚠️" message={(q.error as Error)?.message ?? "Failed to load."} onRetry={q.refetch} />;
  }

  const data: ReportData = q.data ?? {};
  const totals = Object.entries(data.totals ?? {});
  const rows = data.rows ?? [];
  const filters = data.filters ?? [];
  const extra = filters.filter((f) => f.more);
  // Counted so a hidden filter that is narrowing the list still shows itself.
  const extraSet = extra.filter((f) => (chosen[f.name] ?? f.value ?? "") !== "").length;

  const openFile = (file: ReportFile) =>
    Linking.openURL(fileUrl(MEDIA_BASE_URL, file.url)).catch(() =>
      Alert.alert("Cannot open", "No app on this phone opens that file."),
    );

  const control = (f: ReportFilter) => {
    const value = chosen[f.name] ?? f.value ?? "";
    if (f.type === "search") {
      return (
        <View key={f.name} style={styles.search}>
          <SearchBar
            value={typed[f.name] ?? value}
            onChangeText={(v) => setTyped((t) => ({ ...t, [f.name]: v }))}
            placeholder={f.placeholder ?? f.label}
          />
        </View>
      );
    }
    return (
      <FilterCell key={f.name}>
        <FormControl
          field={{
            name: f.name,
            label: f.label,
            type: f.type,
            options: f.options,
            placeholder: f.placeholder ?? "All",
            clearLabel: f.placeholder ?? "All",
            filter: true,
          }}
          value={value}
          onChange={(v) => setChosen((c) => pickFilter(filters, c, f.name, v))}
        />
      </FilterCell>
    );
  };

  // A date once picked cannot be blanked in its picker; this puts them all back.
  const touched = Object.keys(chosen).length > 0;
  const reset = () => {
    setTyped({});
    setChosen({});
  };

  const header = (
    <View style={styles.header}>
      {filters.length ? <FilterGrid>{filters.filter((f) => showMore || !f.more).map(control)}</FilterGrid> : null}
      {extra.length || touched || data.generated ? (
        <View style={styles.underFilters}>
          {extra.length ? (
            <Pressable onPress={() => setShowMore((s) => !s)} accessibilityRole="button" hitSlop={10}>
              <Text style={styles.more}>
                {showMore ? "Fewer filters" : "More filters"}
                {extraSet ? ` (${extraSet} set)` : ""}
              </Text>
            </Pressable>
          ) : null}
          {touched ? (
            <Pressable onPress={reset} accessibilityRole="button" hitSlop={10}>
              <Text style={styles.more}>Reset</Text>
            </Pressable>
          ) : null}
          {data.generated ? <Text style={styles.generated}>As of {data.generated}</Text> : null}
        </View>
      ) : null}
      {data.note ? <Text style={styles.note}>{data.note}</Text> : null}
      {totals.length > 0 ? (
        <View style={styles.totals}>
          {totals.map(([label, value]) => (
            // Two to a row, so a large amount is not cut off.
            <View key={label} style={styles.total}>
              <StatTile label={label} value={String(value)} accent={colors.tint} />
            </View>
          ))}
        </View>
      ) : null}
    </View>
  );

  return (
    <FlatList
      {...scrollProps}
      style={styles.screen}
      contentContainerStyle={styles.content}
      data={rows}
      keyExtractor={(_row, i) => String(i)}
      keyboardShouldPersistTaps="handled"
      // The header is an element, not a component, so typing in it keeps focus.
      ListHeaderComponent={header}
      ListEmptyComponent={<EmptyOrError icon="📊" message={data.empty ?? "No data for this report."} />}
      renderItem={({ item }) => {
        const row = reportRow(item, data);
        const files = reportFiles(item);
        return (
          <Card style={styles.row}>
            <Text style={styles.rowTitle}>{row.title}</Text>
            <View style={styles.pairs}>
              {row.pairs.map((pair) => (
                <View key={pair.key} style={[styles.pair, pair.value.length > LONG && styles.pairWide]}>
                  <Text style={styles.pairLabel}>{pair.label}</Text>
                  <Text style={styles.pairValue}>{pair.value}</Text>
                </View>
              ))}
            </View>
            {files.length ? (
              <View style={styles.pairs}>
                {files.map((file, i) => (
                  <Pressable
                    key={`${file.url}-${i}`}
                    style={styles.file}
                    onPress={() => openFile(file)}
                    accessibilityLabel={`Open ${file.name}`}
                  >
                    <Text style={styles.fileText} numberOfLines={1}>📎 {file.name}</Text>
                  </Pressable>
                ))}
              </View>
            ) : null}
          </Card>
        );
      }}
    />
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  content: { padding: spacing.md, gap: spacing.md, paddingBottom: spacing.xxl },
  header: { gap: spacing.sm },
  search: { width: "100%" },
  underFilters: { flexDirection: "row", alignItems: "center", gap: spacing.lg },
  generated: { ...type.caption, color: colors.textMuted, textAlign: "right", flexGrow: 1 },
  totals: { flexDirection: "row", gap: spacing.sm, flexWrap: "wrap" },
  total: { flexDirection: "row", flexGrow: 1, flexBasis: "45%" },
  row: { gap: spacing.sm },
  rowTitle: { ...type.h3, color: colors.text },
  pairs: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  // Two plain columns: a report row has a dozen figures, and a box round each
  // made one row fill the whole screen.
  pair: { width: "47%" },
  pairWide: { width: "100%" },
  pairLabel: { ...type.caption, color: colors.textMuted },
  pairValue: { ...type.label, color: colors.text },
  more: { ...type.label, color: colors.tint },
  note: { ...type.caption, color: colors.textMuted },
  file: {
    maxWidth: "100%",
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 10,
    paddingVertical: spacing.sm,
    paddingHorizontal: spacing.md,
  },
  fileText: { ...type.caption, color: colors.tint },
}));
