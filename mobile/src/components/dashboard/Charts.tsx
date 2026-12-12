/**
 * The dashboard's charts, drawn with plain boxes: the app has no drawing library, and adding one
 * would need a new build rather than an update.
 */
import React, { useState } from "react";
import { Text, View } from "react-native";

import { ChartGroup, ChartSeries } from "@/api/dashboardWidgets";
import { axisLabel, axisTop, segment } from "@/domain/dashboard";
import { makeStyles, spacing, type } from "@/theme";

const HEIGHT = 120;
const LINE = 2;

function Legend({ series }: { series: ChartSeries[] }) {
  const styles = useStyles();
  if (series.length < 2 && !series[0]?.label) return null;
  return (
    <View style={styles.legend}>
      {series.map((s) => (
        <View key={s.label} style={styles.key}>
          <View style={[styles.swatch, { backgroundColor: s.colour }]} />
          <Text style={styles.keyText}>{s.label}</Text>
        </View>
      ))}
    </View>
  );
}

function Labels({ groups, every }: { groups: ChartGroup[]; every: number }) {
  const styles = useStyles();
  return (
    <View style={styles.row}>
      {groups.map((g, i) => (
        <View key={`${g.label}${i}`} style={styles.column}>
          <Text style={styles.label}>{i % every === 0 ? g.label : ""}</Text>
        </View>
      ))}
    </View>
  );
}

/** Upright bars, one cluster per group. A single series takes each group's own colour. */
export function BarChart({ series, groups }: { series: ChartSeries[]; groups: ChartGroup[] }) {
  const styles = useStyles();
  const top = axisTop(Math.max(0, ...groups.flatMap((g) => g.values)));
  // Past about eight clusters there is no room for a figure over every bar.
  const dense = groups.length > 8;
  return (
    <View style={styles.chart}>
      <Legend series={series} />
      <Text style={styles.scale}>{axisLabel(top)}</Text>
      <View style={[styles.row, styles.plot]}>
        {groups.map((g, i) => (
          <View key={`${g.label}${i}`} style={[styles.column, styles.cluster]}>
            {g.values.map((v, j) => (
              <View key={j} style={styles.barSlot}>
                {!dense && v > 0 ? <Text style={styles.value}>{axisLabel(v)}</Text> : null}
                <View style={[styles.bar, {
                  height: (v / top) * HEIGHT,
                  backgroundColor: series.length > 1 ? series[j]?.colour : g.colour ?? series[0]?.colour,
                }]} />
              </View>
            ))}
          </View>
        ))}
      </View>
      <Labels groups={groups} every={dense ? 2 : 1} />
    </View>
  );
}

/** Bars for the first series against their own scale, a line for the second against its own. */
export function ComboChart({ series, groups }: { series: ChartSeries[]; groups: ChartGroup[] }) {
  const styles = useStyles();
  const [width, setWidth] = useState(0);
  const barTop = axisTop(Math.max(0, ...groups.map((g) => g.values[0] ?? 0)));
  const lineTop = axisTop(Math.max(0, ...groups.map((g) => g.values[1] ?? 0)));
  const step = groups.length ? width / groups.length : 0;
  const points = groups.map((g, i) => ({
    x: step * (i + 0.5),
    y: HEIGHT - ((g.values[1] ?? 0) / lineTop) * HEIGHT,
  }));
  return (
    <View style={styles.chart}>
      <Legend series={series} />
      <View style={styles.scales}>
        <Text style={styles.scale}>{axisLabel(barTop)}</Text>
        <Text style={styles.scale}>{axisLabel(lineTop)}</Text>
      </View>
      <View style={[styles.row, styles.plot]} onLayout={(e) => setWidth(e.nativeEvent.layout.width)}>
        {groups.map((g, i) => (
          <View key={`${g.label}${i}`} style={[styles.column, styles.cluster]}>
            <View style={styles.barSlot}>
              <View style={[styles.bar, {
                height: ((g.values[0] ?? 0) / barTop) * HEIGHT, backgroundColor: series[0]?.colour,
              }]} />
            </View>
          </View>
        ))}
        {width ? points.slice(1).map((p, i) => {
          const s = segment(points[i].x, points[i].y, p.x, p.y, LINE);
          return (
            <View key={i} style={[styles.line, {
              left: s.left, top: s.top, width: s.width, backgroundColor: series[1]?.colour,
              transform: [{ rotate: `${s.angle}deg` }],
            }]} />
          );
        }) : null}
      </View>
      <Labels groups={groups} every={groups.length > 8 ? 2 : 1} />
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  chart: { marginTop: spacing.sm },
  legend: { flexDirection: "row", justifyContent: "center", gap: spacing.lg, marginBottom: spacing.xs },
  key: { flexDirection: "row", alignItems: "center", gap: spacing.xs },
  swatch: { width: 10, height: 10, borderRadius: 2 },
  keyText: { ...type.caption, color: colors.textMuted },
  scales: { flexDirection: "row", justifyContent: "space-between" },
  scale: { fontSize: 10, color: colors.textFaint },
  row: { flexDirection: "row" },
  plot: { height: HEIGHT, borderBottomWidth: 1, borderBottomColor: colors.border },
  column: { flex: 1, alignItems: "center" },
  cluster: { flexDirection: "row", alignItems: "flex-end", justifyContent: "center", gap: 1, paddingHorizontal: 1 },
  barSlot: { flex: 1, alignItems: "center", justifyContent: "flex-end", maxWidth: 22 },
  bar: { width: "100%", borderTopLeftRadius: 2, borderTopRightRadius: 2 },
  value: { fontSize: 9, fontWeight: "700", color: colors.textMuted },
  label: { fontSize: 9, color: colors.textMuted, textAlign: "center", marginTop: 2 },
  line: { position: "absolute", height: LINE },
}));
