/**
 * Editing a saved round from Route History.
 *
 * Only the name, the date and the farms (their order, and which are on the round) are changed here.
 * The start point, mode and return-to-start are the saved round's own, and the server measures every
 * distance again when the changes are applied: nothing typed here is trusted as a figure.
 */
import { useQueryClient } from "@tanstack/react-query";
import React, { useEffect, useState } from "react";
import { Alert, Modal, Pressable, ScrollView, Text, TextInput, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { saveRouteEdit, useRouteEditData } from "@/api/routeScreens";
import { AppIcon } from "@/components/AppIcon";
import { DateField } from "@/components/DateField";
import { Button, EmptyOrError, Loading } from "@/components/ui";
import { dropItem, editProblem, moveItem } from "@/domain/routeScreens";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";

export function RouteEditSheet({ id, onClose, onSaved }: {
  id: number;
  onClose: () => void;
  onSaved: () => void;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  const queryClient = useQueryClient();
  const loaded = useRouteEditData(id);
  const [name, setName] = useState("");
  const [date, setDate] = useState("");
  const [farms, setFarms] = useState<{ id: number; name: string }[]>([]);
  const [saving, setSaving] = useState(false);

  const data = loaded.data;
  useEffect(() => {
    if (!data) return;
    setName(data.name); setDate(data.date); setFarms(data.farms);
  }, [data]);

  const problem = editProblem(name, farms.length);

  const apply = async () => {
    if (!data || problem) return;
    setSaving(true);
    try {
      const done = await saveRouteEdit(id, {
        name: name.trim(), date, farm_ids: farms.map((f) => f.id), version: data.version,
      });
      queryClient.invalidateQueries({ queryKey: ["route-detail"] });
      Alert.alert("Route updated", `${done.route_no}: ${Number(done.distance_km).toFixed(1)} km`
        + (done.estimated ? " (estimate: the road service could not be reached)" : "")
        + ". Measured again by the server.");
      onSaved();
      onClose();
    } catch (error) {
      Alert.alert("Not saved", (error as { message?: string }).message || "That did not go through.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal visible animationType="slide" onRequestClose={onClose}>
      <SafeAreaView style={styles.sheet} edges={["top", "bottom"]}>
        <View style={styles.head}>
          <Text style={styles.title}>Edit {data?.route_no ?? "route"}</Text>
          <Pressable onPress={onClose} hitSlop={12}><Text style={styles.close}>Cancel</Text></Pressable>
        </View>
        {loaded.isLoading ? <Loading label="Opening route…" /> : loaded.isError || !data ? (
          <EmptyOrError
            message={(loaded.error as { message?: string } | null)?.message || "This route cannot be edited."}
            onRetry={() => loaded.refetch()} />
        ) : (
          <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
            <Text style={styles.label}>Route name</Text>
            <TextInput value={name} onChangeText={setName} maxLength={150} style={styles.input}
                       placeholderTextColor={colors.textFaint} placeholder="Route name" />
            <Text style={styles.label}>Date</Text>
            <DateField value={date} onChange={setDate} />

            <Text style={[styles.label, styles.gap]}>Farms, in visit order</Text>
            {farms.map((farm, i) => (
              <View key={farm.id} style={styles.row}>
                <Text style={styles.seq}>{i + 1}</Text>
                <Text style={styles.farm} numberOfLines={2}>{farm.name}</Text>
                <Pressable onPress={() => setFarms(moveItem(farms, i, -1))} hitSlop={8}
                           accessibilityLabel={`Move ${farm.name} up`} style={styles.icon}>
                  <AppIcon name="arrow-up" size={18} color={i === 0 ? colors.border : colors.tint} />
                </Pressable>
                <Pressable onPress={() => setFarms(moveItem(farms, i, 1))} hitSlop={8}
                           accessibilityLabel={`Move ${farm.name} down`} style={styles.icon}>
                  <AppIcon name="arrow-down" size={18}
                           color={i === farms.length - 1 ? colors.border : colors.tint} />
                </Pressable>
                <Pressable onPress={() => setFarms(dropItem(farms, i))} hitSlop={8}
                           accessibilityLabel={`Remove ${farm.name}`} style={styles.icon}>
                  <AppIcon name="close" size={18} color={colors.danger} />
                </Pressable>
              </View>
            ))}
            {!farms.length ? <Text style={styles.problem}>No farms left on this route.</Text> : null}
            <Text style={styles.note}>
              To add a farm, open the Map & Route Planner. The start point stays as it was saved, and the
              distances are measured again when you apply the changes.
            </Text>
            {problem && farms.length ? <Text style={styles.problem}>{problem}</Text> : null}
            <Button title="Apply Changes" loading={saving} disabled={!!problem} onPress={apply} />
          </ScrollView>
        )}
      </SafeAreaView>
    </Modal>
  );
}

const useStyles = makeStyles((colors) => ({
  sheet: { flex: 1, backgroundColor: colors.bg },
  head: {
    flexDirection: "row", alignItems: "center", justifyContent: "space-between",
    padding: spacing.md, borderBottomWidth: 1, borderBottomColor: colors.border,
  },
  title: { ...type.h3, color: colors.text },
  close: { ...type.label, color: colors.tint },
  body: { padding: spacing.md, gap: spacing.xs },
  label: { ...type.caption, color: colors.textMuted },
  gap: { marginTop: spacing.md },
  input: {
    ...type.body, color: colors.text, borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm,
    paddingHorizontal: spacing.sm, paddingVertical: spacing.sm, backgroundColor: colors.surface,
  },
  row: {
    flexDirection: "row", alignItems: "center", gap: spacing.sm, paddingVertical: spacing.xs,
    borderBottomWidth: 1, borderBottomColor: colors.border,
  },
  seq: { ...type.label, color: colors.tint, width: 22, textAlign: "center" },
  farm: { ...type.label, color: colors.text, flex: 1 },
  icon: { padding: 4 },
  note: { ...type.caption, color: colors.textMuted, marginVertical: spacing.sm },
  problem: { ...type.caption, color: colors.danger, marginBottom: spacing.xs },
}));
