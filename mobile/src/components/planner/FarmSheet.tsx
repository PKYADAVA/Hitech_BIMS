/** What a tap on a pin (or a row's ⓘ) shows: the farm, its live flock and what can be done with it. */
import React from "react";
import { Linking, Modal, Pressable, ScrollView, Text, View } from "react-native";

import { useFarmFlock } from "@/api/planner";
import { AppIcon } from "@/components/AppIcon";
import { Button, DetailRow } from "@/components/ui";
import { dayLabel, PlannerFarm } from "@/domain/farmPlanner";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";

const dash = (value: unknown, suffix = "") =>
  value === null || value === undefined || value === "" ? "—" : `${value}${suffix}`;

export function FarmSheet({ farm, selected, onToggle, onShow, onView, onClose }: {
  farm: PlannerFarm;
  selected: boolean;
  onToggle: () => void;
  onShow: () => void;
  /** Absent for a login that may not open the Farm register. */
  onView?: () => void;
  onClose: () => void;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  const flock = useFarmFlock(farm.id);

  return (
    <Modal visible transparent animationType="slide" onRequestClose={onClose}>
      <Pressable style={styles.shade} onPress={onClose} accessibilityLabel="Close" />
      <View style={styles.sheet}>
        <View style={styles.head}>
          <View style={styles.flex}>
            <Text style={styles.name}>{farm.name}</Text>
            <Text style={styles.code}>{farm.code}</Text>
          </View>
          <Pressable onPress={onClose} hitSlop={12} accessibilityRole="button" accessibilityLabel="Close">
            <AppIcon name="close" size={22} color={colors.textMuted} />
          </Pressable>
        </View>
        <ScrollView style={styles.body}>
          <DetailRow label="Branch" value={dash(farm.branch)} />
          <DetailRow label="Supervisor" value={dash(farm.supervisor)} />
          <DetailRow label="Farmer" value={dash(farm.farmer)} />
          <DetailRow label="Location" value={dash(farm.location)} />
          <DetailRow label="Active batches" value={String(farm.active_batches)} />
          {flock.isLoading ? <Text style={styles.code}>Loading flock…</Text> : null}
          {flock.isError ? <Text style={styles.code}>Could not load the flock details.</Text> : null}
          {flock.data && !flock.data.batches.length ? <Text style={styles.code}>No active flock.</Text> : null}
          {flock.data?.batches.map((b) => (
            <View key={b.id} style={styles.batch}>
              <DetailRow label="Batch" value={dash(b.batch_no)} />
              <DetailRow label="Age" value={dash(b.age, " days")} />
              <DetailRow label="Bird type" value={`${dash(b.bird_type)} / ${dash(b.breed)}`} />
              <DetailRow label="Shed" value={dash(b.shed)} />
              <DetailRow label="Opening / Live" value={`${dash(b.opening_birds)} / ${dash(b.live_birds)}`} />
              <DetailRow label="Mortality" value={dash(b.mortality_pct, "%")} />
              <DetailRow label="Avg weight" value={dash(b.avg_weight, " kg")} />
              <DetailRow label="FCR / CFCR" value={`${dash(b.fcr)} / ${dash(b.cfcr)}`} />
            </View>
          ))}
          {flock.data?.last_visit
            ? <DetailRow label="Last visit" value={dayLabel(flock.data.last_visit)} /> : null}
        </ScrollView>
        <Button title={selected ? "Remove from route" : "Add to route"} onPress={onToggle} />
        <View style={styles.buttons}>
          <View style={styles.flex}><Button title="Show on map" variant="ghost" onPress={onShow} /></View>
          <View style={styles.flex}>
            <Button title="Navigate" variant="ghost" onPress={() => Linking.openURL(
              `https://www.google.com/maps/dir/?api=1&destination=${farm.latitude},${farm.longitude}`)} />
          </View>
          {onView ? (
            <View style={styles.flex}><Button title="View Farm" variant="ghost" onPress={onView} /></View>
          ) : null}
        </View>
      </View>
    </Modal>
  );
}

const useStyles = makeStyles((colors) => ({
  shade: { flex: 1, backgroundColor: "rgba(0,0,0,0.4)" },
  sheet: {
    maxHeight: "75%", backgroundColor: colors.surface, padding: spacing.md, gap: spacing.sm,
    borderTopLeftRadius: radius.lg, borderTopRightRadius: radius.lg,
  },
  head: { flexDirection: "row", alignItems: "flex-start", gap: spacing.sm },
  flex: { flex: 1 },
  name: { ...type.title, color: colors.text },
  code: { ...type.caption, color: colors.textMuted },
  body: { flexGrow: 0 },
  batch: { borderTopWidth: 1, borderTopColor: colors.border, marginTop: spacing.xs, paddingTop: spacing.xs },
  buttons: { flexDirection: "row", gap: spacing.xs },
}));
