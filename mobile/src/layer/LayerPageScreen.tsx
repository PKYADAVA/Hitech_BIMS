import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { useQuery } from "@tanstack/react-query";
import React, { useEffect, useLayoutEffect, useState } from "react";
import { RefreshControl, ScrollView, Text, View } from "react-native";

import { DateField } from "@/components/DateField";
import { Badge, Button, Card, DetailRow, EmptyOrError, ListItem, Loading, SectionHeader } from "@/components/ui";
import { makeStyles, shadow, spacing, type, useTheme } from "@/theme";

import { fetchPage } from "./api";
import { knownBlocks, pickedDate, routeFor, toneFor } from "./blocks";
import { LayerStackParams } from "./LayerStack";
import { LayerBlock, LayerPageDate, LayerTarget } from "./types";

/**
 * A page the server describes as blocks (the Layer dashboard, a flock). What is on it, in what
 * order and in what words is the server's; this screen only knows how to draw each kind of block.
 * The last copy received opens with no signal.
 */
export function LayerPageScreen({ route, navigation }: NativeStackScreenProps<LayerStackParams, "Page">) {
  const { path } = route.params;
  const { colors } = useTheme();
  const styles = useStyles();
  // "" is today. The date box stays up while another day loads, or cannot be loaded, so there is a way back.
  const [day, setDay] = useState("");
  const [dateSpec, setDateSpec] = useState<LayerPageDate>();
  const param = dateSpec?.param ?? "date";
  const q = useQuery({
    queryKey: ["layer", "page", path, day],
    queryFn: () => fetchPage(path, day ? { [param]: day } : undefined),
    staleTime: 0,
  });
  useEffect(() => { if (q.data?.date) setDateSpec(q.data.date); }, [q.data?.date]);

  useLayoutEffect(() => {
    navigation.setOptions({ title: q.data?.title ?? route.params.title ?? "Layer" });
  }, [navigation, q.data?.title, route.params.title]);
  // Coming back from a new entry shows the figures it changed.
  const { refetch } = q;
  useEffect(() => navigation.addListener("focus", () => { refetch(); }), [navigation, refetch]);

  const spec = q.data?.date ?? dateSpec;
  if (!spec) {
    if (q.isLoading) return <Loading />;
    if (!q.data) {
      return <EmptyOrError icon="⚠️" message={(q.error as Error)?.message ?? "Could not load."} onRetry={refetch} />;
    }
  }
  const go = (target?: LayerTarget) => {
    const found = routeFor(target);
    return found ? () => (navigation.navigate as (...a: unknown[]) => void)(found[0], found[1]) : undefined;
  };

  return (
    <ScrollView style={{ flex: 1, backgroundColor: colors.bg }}
      contentContainerStyle={{ padding: spacing.md, paddingBottom: spacing.xxl }}
      refreshControl={<RefreshControl refreshing={q.isRefetching} onRefresh={() => refetch()} />}>
      {spec ? (
        <View style={styles.dateRow}>
          <Text style={styles.dateLabel}>Date</Text>
          <DateField value={day || (q.data?.date?.value ?? spec.today)} maximumDate={new Date()}
            onChange={(picked) => setDay(pickedDate(picked, spec.today))} />
          {day ? <View><Button title="Today" variant="ghost" onPress={() => setDay("")} /></View> : null}
        </View>
      ) : null}
      {q.isLoading ? <Loading />
        : !q.data
          ? <EmptyOrError icon="⚠️" message={(q.error as Error)?.message ?? "Could not load."} onRetry={refetch} />
          : knownBlocks(q.data.blocks).map((block, i) => <Block key={i} block={block} go={go} />)}
    </ScrollView>
  );
}

function Block({ block, go }: { block: LayerBlock; go: (t?: LayerTarget) => (() => void) | undefined }) {
  const styles = useStyles();
  const { colors } = useTheme();
  const valueColor = (tone?: string) =>
    tone === "bad" ? colors.danger : tone === "warn" ? colors.warning : tone === "good" ? colors.success : colors.text;

  if (block.type === "figures") {
    return (
      <View style={styles.block}>
        {block.title ? <SectionHeader title={block.title} /> : null}
        <View style={styles.figures}>
          {(block.items ?? []).map((item, i) => (
            <View key={i} style={[styles.figure, { borderTopColor: colors.layer }]}>
              <Text style={[styles.figureValue, { color: valueColor(item.tone) }]} numberOfLines={1}
                adjustsFontSizeToFit minimumFontScale={0.7}>{item.value}</Text>
              <Text style={styles.figureLabel}>{item.label}</Text>
            </View>
          ))}
        </View>
      </View>
    );
  }
  if (block.type === "facts") {
    return (
      <View style={styles.block}>
        {block.title ? <SectionHeader title={block.title} /> : null}
        <Card>
          {((block.rows ?? []) as [string, string][]).map(([label, value], i) => (
            <DetailRow key={i} label={label} value={value} />
          ))}
        </Card>
      </View>
    );
  }
  if (block.type === "list") {
    const rows = (block.rows ?? []) as Exclude<NonNullable<LayerBlock["rows"]>[number], [string, string]>[];
    return (
      <View style={styles.block}>
        {block.title ? <SectionHeader title={block.title} /> : null}
        {rows.length === 0 ? <Text style={styles.muted}>{block.empty}</Text> : null}
        {rows.map((row, i) => (
          <ListItem key={i} title={row.title} subtitle={row.subtitle || undefined} onPress={go(row.go)}
            trailing={row.badge ? <Badge label={row.badge} tone={toneFor(row.tone)} /> : undefined} />
        ))}
        {block.more ? <Text style={styles.muted}>{block.more}</Text> : null}
      </View>
    );
  }
  if (block.type === "note") {
    return (
      <Card style={{ marginBottom: spacing.md, borderLeftWidth: 4,
        borderLeftColor: block.tone === "warn" ? colors.warning : colors.border }}>
        <Text style={styles.note}>{block.text}</Text>
      </Card>
    );
  }
  return (
    <View style={styles.actions}>
      {(block.items ?? []).map((item, i) => {
        const press = go(item.go);
        return press ? (
          <View key={i} style={styles.action}><Button title={item.label} variant="ghost" onPress={press} /></View>
        ) : null;
      })}
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  block: { marginBottom: spacing.md },
  dateRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm, marginBottom: spacing.md },
  dateLabel: { ...type.caption, color: c.textMuted },
  figures: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  // Two to a row on any phone; a lone last figure takes the row.
  figure: { flexGrow: 1, flexBasis: "46%", backgroundColor: c.surface, borderRadius: 12, borderTopWidth: 3,
    paddingVertical: spacing.sm, paddingHorizontal: spacing.md, ...shadow(1) },
  figureValue: { ...type.h3, color: c.text },
  figureLabel: { ...type.caption, color: c.textMuted, marginTop: 2 },
  muted: { ...type.caption, color: c.textMuted, paddingVertical: spacing.sm },
  note: { color: c.text, fontSize: 13, lineHeight: 19 },
  actions: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm, marginBottom: spacing.md },
  // Boxed, so the entries a flock offers read as buttons rather than as loose links.
  action: { flexGrow: 1, flexBasis: "46%", justifyContent: "center", borderWidth: 1, borderColor: c.borderStrong,
    borderRadius: 12, backgroundColor: c.surface },
}));
