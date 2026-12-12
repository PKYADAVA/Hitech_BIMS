import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useState } from "react";
import { Pressable, RefreshControl, ScrollView, Text, useWindowDimensions, View } from "react-native";

import { ModuleStrip } from "@/components/ModuleStrip";
import { AppIcon } from "@/components/AppIcon";
import { COLS_BESIDE_RAIL, COLS_FULL, RAIL_W, pickSection, railLabelSize, railLayout } from "@/components/sectionRail";
import { Card, IconCircle } from "@/components/ui";
import { MODULES, ModuleKey } from "@/config/catalog";
import { buildSections, HubTarget, iconColour } from "@/config/hubSections";
import { ModuleStackParams } from "@/navigation/types";
import { Overview, useOverview } from "@/api/stats";
import { usePermissionsStore } from "@/store/permissionsStore";
import { makeStyles, shadow, spacing, type, useTheme, withAlpha } from "@/theme";

type Props = NativeStackScreenProps<ModuleStackParams, "Hub"> & { moduleKey: ModuleKey };

const n = (v?: number | null, dp = 0) =>
  v === undefined || v === null ? "–" : v.toLocaleString(undefined, {
    minimumFractionDigits: dp, maximumFractionDigits: dp,
  });

/**
 * The strip of headline numbers the reference puts under each module's header.
 *
 * Only what /stats/overview already reports — a module with nothing to say
 * shows nothing, rather than a row of dashes pretending to be a KPI. The
 * figures are the signed-in user's, because the endpoint scopes them.
 */
function moduleKpis(moduleKey: ModuleKey, ov?: Overview): [string, string][] {
  switch (moduleKey) {
    case "broiler":
      return [
        ["Active Batches", n(ov?.broiler.active_batches)],
        ["Live Birds", n(ov?.broiler.live_birds)],
        ["FCR", ov?.broiler.fcr == null ? "–" : n(ov.broiler.fcr, 3)],
      ];
    case "hatchery":
      return [
        ["Egg Purchases", n(ov?.hatchery.egg_purchases_today)],
        ["Hatch Entries", n(ov?.hatchery.hatch_entries_today)],
        ["Chicks", n(ov?.hatchery.chicks_today)],
      ];
    case "inventory":
      return [
        ["Items", n(ov?.inventory?.items)],
        ["Transfers Today", n(ov?.inventory?.transfers_today)],
      ];
    case "account":
      return [
        ["Vouchers Today", n(ov?.account?.vouchers_today)],
        ["Accounts", n(ov?.account?.accounts)],
      ];
    case "sms":
      return [
        ["Sent Today", n(ov?.sms.sent_today)],
        ["Failed", n(ov?.sms.failed_today)],
      ];
    default:
      return [];
  }
}

function KpiStrip({ items, color }: { items: [string, string][]; color: string }) {
  const styles = useStyles();
  if (!items.length) return null;
  return (
    <View style={styles.kpiRow}>
      {items.map(([label, value]) => (
        <View key={label} style={[styles.kpiCell, { borderTopColor: color }]}>
          <Text style={styles.kpiValue}>{value}</Text>
          <Text style={styles.kpiLabel} numberOfLines={1}>{label}</Text>
        </View>
      ))}
    </View>
  );
}

/**
 * Module landing page, laid out like the Layer module's: the tagline and the
 * headline figures on top, then the module's sections down a list on the left
 * and the chosen section's tiles beside it, three across. A module with a
 * single section has nothing to choose between and shows its tiles full width.
 */
export function ModuleHubScreen({ navigation, route, moduleKey }: Props) {
  const styles = useStyles();
  const { colors } = useTheme();
  const mod = MODULES[moduleKey];
  const { width } = useWindowDimensions();
  const canTab = usePermissionsStore((s) => s.canTab);
  const webScreens = usePermissionsStore((s) => s.webScreens);
  const { data: ov, refetch, isFetching } = useOverview();
  const [picked, setPicked] = useState("");
  const open = (target: HubTarget) =>
    (navigation.navigate as unknown as (s: string, p?: object) => void)(target.screen, target.params);

  const reportsOnly = !!route.params?.reports;
  const sections = buildSections(moduleKey, canTab, webScreens)
    .filter((s) => !reportsOnly || s.label === "Reports");

  const { sideBySide, cols, tileW } = railLayout(width, sections.length, spacing.md, spacing.xs,
    reportsOnly ? COLS_BESIDE_RAIL : COLS_FULL);
  const current = pickSection(sections, picked);
  const shown = sideBySide && current ? [current] : sections;
  const roomy = cols <= 3;

  return (
    <View style={styles.screen}>
      {/* Carries on the header above it, in the module's colour. */}
      <View style={{ backgroundColor: mod.color }}>
        <ModuleStrip current={moduleKey} />
      </View>
      <View style={styles.top}>
        {/* Header already shows the module name — only its tagline adds context. */}
        {reportsOnly ? null : (
          <>
            <Text style={styles.tagline}>{mod.tagline}</Text>
            <KpiStrip items={moduleKpis(moduleKey, ov)} color={mod.color} />
          </>
        )}
      </View>
      <View style={styles.body}>
        {sideBySide ? (
          <ScrollView style={[styles.rail, { width: RAIL_W }]} contentContainerStyle={styles.railContent}
            showsVerticalScrollIndicator={false}>
            {sections.map((s, i) => {
              const on = s.key === current?.key;
              const colour = iconColour(i);
              return (
                <Pressable key={s.key} onPress={() => setPicked(s.key)} accessibilityRole="tab"
                  accessibilityState={{ selected: on }}
                  style={[styles.railItem, on && { backgroundColor: withAlpha(colour, 0.14), borderColor: colour }]}>
                  <View style={[styles.railIcon, { backgroundColor: withAlpha(colour, on ? 0.26 : 0.14) }]}>
                    <AppIcon emoji={s.icon} size={18} color={colour} />
                  </View>
                  <Text style={[styles.railText, { fontSize: railLabelSize(s.label) }, on && { color: colour }]}
                    numberOfLines={2} adjustsFontSizeToFit minimumFontScale={0.75}>{s.label}</Text>
                </Pressable>
              );
            })}
          </ScrollView>
        ) : null}
        <ScrollView style={styles.paneScroll} contentContainerStyle={styles.pane}
          refreshControl={<RefreshControl refreshing={isFetching} onRefresh={() => refetch()} />}>
          {shown.map((s) => (
            <View key={s.key}>
              {sideBySide ? (
                // The chosen section's name tops the grid, with its icon, so it is plain which one is open.
                <View style={styles.paneHead}>
                  <AppIcon emoji={s.icon} size={18} color={iconColour(sections.indexOf(s))} />
                  <Text style={styles.paneTitle} numberOfLines={1}>{s.label}</Text>
                </View>
              ) : (
                <Text style={styles.sectionTitle}>{s.label}</Text>
              )}
              <View style={styles.grid}>
                {s.tiles.map((t, i) => (
                  <Card key={t.key} padded={false} style={{ ...styles.tile, width: tileW }} onPress={() => open(t.target)}>
                    <IconCircle icon={t.icon} color={iconColour(i)} size={34} />
                    <Text style={[styles.tileTitle, roomy && styles.tileTitleRoomy]} numberOfLines={2}
                      adjustsFontSizeToFit minimumFontScale={0.8}>{t.title}</Text>
                  </Card>
                ))}
              </View>
            </View>
          ))}
        </ScrollView>
      </View>
    </View>
  );
}

const useStyles = makeStyles((c) => ({
  screen: { flex: 1, backgroundColor: c.bg },
  top: { paddingHorizontal: spacing.md, paddingTop: spacing.md },
  body: { flex: 1, flexDirection: "row" },
  // Its own tinted panel with an edge, so the section list reads as a column apart from the tiles.
  rail: { flexGrow: 0, flexShrink: 0, backgroundColor: c.surfaceAlt, borderRightWidth: 1, borderRightColor: c.borderStrong },
  railContent: { paddingTop: spacing.md, paddingLeft: spacing.sm, paddingRight: spacing.xs, paddingBottom: spacing.xxl, gap: spacing.xs },
  // The section list is a one-column grid of the same boxed cells the tiles use.
  railItem: { alignItems: "center", justifyContent: "center", minHeight: 86, paddingVertical: spacing.sm, paddingHorizontal: 2, gap: spacing.xs,
    borderRadius: 14, borderWidth: 1, borderColor: c.border, backgroundColor: c.surface },
  railIcon: { width: 34, height: 34, borderRadius: 34 / 3, alignItems: "center", justifyContent: "center" },
  railText: { ...type.caption, fontSize: 11, fontWeight: "700", color: c.text, textAlign: "center" },
  paneScroll: { flex: 1 },
  pane: { padding: spacing.md, paddingBottom: spacing.xxl },
  paneHead: { flexDirection: "row", alignItems: "center", gap: spacing.sm, paddingBottom: spacing.sm, marginBottom: spacing.sm,
    borderBottomWidth: 1, borderBottomColor: c.border },
  paneTitle: { ...type.h3, color: c.text, flexShrink: 1 },
  sectionTitle: { ...type.h3, color: c.text, marginBottom: spacing.sm, marginTop: spacing.xs },
  tagline: { ...type.caption, color: c.textMuted, marginBottom: spacing.xs, paddingHorizontal: spacing.xs },
  kpiRow: { flexDirection: "row", gap: spacing.sm, marginBottom: spacing.md },
  kpiCell: {
    flex: 1,
    backgroundColor: c.surface,
    borderRadius: 12,
    // A hairline of the module's colour, so the strip reads as belonging to
    // this module rather than as a generic card.
    borderTopWidth: 3,
    paddingVertical: spacing.sm,
    paddingHorizontal: spacing.sm,
    ...shadow(1),
  },
  kpiValue: { ...type.h3, color: c.text },
  kpiLabel: { ...type.caption, color: c.textMuted, marginTop: 2 },
  grid: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs },
  tile: { minHeight: 86, alignItems: "center", justifyContent: "center", paddingVertical: spacing.md, paddingHorizontal: 2, gap: spacing.xs, ...shadow(1) },
  tileTitle: { ...type.caption, fontSize: 10, lineHeight: 12, fontWeight: "700", color: c.text, textAlign: "center" },
  tileTitleRoomy: { fontSize: 11, lineHeight: 14 },
}));
