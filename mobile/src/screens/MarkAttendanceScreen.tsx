import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { UNSTABLE_usePreventRemove as usePreventRemove } from "@react-navigation/native";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import React, { useState } from "react";
import { FlatList, Pressable, Text, TextInput, View } from "react-native";

import { useHideOnScroll } from "@/components/HideOnScroll";
import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import { FilterCell, FilterGrid } from "@/components/FilterGrid";
import { FormControl } from "@/components/form";
import { TimePicker } from "@/components/TimePicker";
import { Button, Card, EmptyOrError, Loading } from "@/components/ui";
import { ModuleStackParams } from "@/navigation/types";
import { writeThrough } from "@/net/writeThrough";
import { usePermissionsStore } from "@/store/permissionsStore";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";
import { confirm, notify } from "@/ui/confirm";
import {
  AttendanceRow,
  Changes,
  edit,
  isWorking,
  markAll,
  Marks,
  savePayload,
  withChanges,
} from "@/utils/markAttendance";
import { reportParams, ReportFilter } from "@/utils/report";

type Props = NativeStackScreenProps<ModuleStackParams, "MarkAttendance">;

interface Grid {
  date: string;
  statuses: string[];
  filters: ReportFilter[];
  rows: AttendanceRow[];
}

const PATH = "/hr/mark-attendance";
const SHORT: Record<string, string> = { "On Leave": "Leave", "Half Day": "Half" };

/** HR > Attendance > Mark Attendance: the web's editable grid, one card per employee. */
export function MarkAttendanceScreen({ navigation }: Props) {
  const { scrollProps } = useHideOnScroll();
  const styles = useStyles();
  const queryClient = useQueryClient();
  const canEdit = usePermissionsStore((s) => s.canResource)("hr-mark-attendance", "hr", "edit");
  const [chosen, setChosen] = useState<Record<string, string>>({});
  const [changes, setChanges] = useState<Changes>({});
  const [saving, setSaving] = useState(false);

  const params = reportParams(chosen);
  const key = ["mark-attendance", params];
  const q = useQuery({
    queryKey: key,
    queryFn: async () => (await http.get<Envelope<Grid>>(PATH, { params })).data.data,
    placeholderData: keepPreviousData,
  });

  const rows = q.data?.rows ?? [];
  const marked = savePayload(rows, changes);

  const discard = () =>
    confirm({
      title: "Unsaved marks",
      message: "The marks you have not saved will be lost.",
      confirmLabel: "Discard",
      destructive: true,
    });

  usePreventRemove(marked.length > 0, ({ data }) => {
    discard().then((ok) => {
      if (ok) navigation.dispatch(data.action);
    });
  });

  if (q.isLoading) return <Loading label="Loading attendance…" />;
  if (q.isError) {
    return <EmptyOrError icon="⚠️" message={(q.error as Error)?.message ?? "Failed to load."} onRetry={q.refetch} />;
  }

  const grid = q.data as Grid;

  // Marks belong to the list they were made on, so a new filter starts clean.
  const filterBy = async (name: string, value: string) => {
    if (marked.length && !(await discard())) return;
    setChanges({});
    setChosen((c) => ({ ...c, [name]: value }));
  };

  const save = async () => {
    setSaving(true);
    try {
      const written = await writeThrough({
        label: "Attendance",
        method: "POST",
        path: PATH,
        body: { fields: { date: grid.date, rows: marked } },
        date: grid.date,
      });
      if (written.queued) {
        // Show what was marked: the list cannot be fetched again without signal.
        queryClient.setQueryData<Grid>(key, { ...grid, rows: rows.map((r) => withChanges(r, changes)) });
        await notify("Saved on this phone",
          "No signal — these marks are waiting to send, and will go to the ERP by themselves.");
      } else {
        await queryClient.invalidateQueries({ queryKey: ["mark-attendance"] });
        queryClient.invalidateQueries({ queryKey: ["report"] });
        await notify("Saved", `Attendance saved for ${marked.length} employee(s).`);
      }
      setChanges({});
    } catch (e) {
      await notify("Not saved", (e as Error)?.message ?? "Something went wrong.");
    } finally {
      setSaving(false);
    }
  };

  const header = (
    <View style={styles.header}>
      <FilterGrid>
        {grid.filters.map((f) => (
          <FilterCell key={f.name}>
            <FormControl
              field={{
                name: f.name,
                label: f.label,
                type: f.type as "date" | "select",
                options: f.options,
                placeholder: "All",
                clearLabel: "All",
                filter: true,
              }}
              value={chosen[f.name] ?? f.value ?? ""}
              onChange={(v) => filterBy(f.name, v)}
            />
          </FilterCell>
        ))}
      </FilterGrid>
      {canEdit && rows.length ? (
        <View style={styles.all}>
          <Text style={styles.allLabel}>Mark all</Text>
          {grid.statuses.slice(0, 3).map((status) => (
            <Pressable key={status} onPress={() => setChanges((c) => markAll(c, rows, status))}
              accessibilityRole="button" hitSlop={10}>
              <Text style={styles.link}>{SHORT[status] ?? status}</Text>
            </Pressable>
          ))}
        </View>
      ) : null}
      {canEdit ? null : <Text style={styles.note}>You can view attendance but not mark it.</Text>}
    </View>
  );

  return (
    <View style={styles.screen}>
      <FlatList
        {...scrollProps}
        contentContainerStyle={styles.content}
        data={rows}
        keyExtractor={(row) => String(row.employee_id)}
        keyboardShouldPersistTaps="handled"
        ListHeaderComponent={header}
        ListEmptyComponent={<EmptyOrError icon="👥" message="No employees match these filters." />}
        renderItem={({ item }) => (
          <EmployeeCard
            row={withChanges(item, changes)}
            changed={Boolean(changes[item.employee_id])}
            statuses={grid.statuses}
            disabled={!canEdit || saving}
            onEdit={(patch) => setChanges((c) => edit(c, item, patch))}
          />
        )}
      />
      {canEdit ? (
        <View style={styles.footer}>
          <Button
            title={marked.length ? `Save attendance (${marked.length})` : "Save attendance"}
            onPress={save}
            loading={saving}
            disabled={!marked.length}
          />
          {marked.length && !saving ? (
            <Button title="Cancel" variant="ghost" onPress={() => setChanges({})} />
          ) : null}
        </View>
      ) : null}
    </View>
  );
}

function EmployeeCard({
  row,
  changed,
  statuses,
  disabled,
  onEdit,
}: {
  row: AttendanceRow;
  changed: boolean;
  statuses: string[];
  disabled: boolean;
  onEdit: (patch: Marks) => void;
}) {
  const { colors } = useTheme();
  const styles = useStyles();
  return (
    <Card style={changed ? { ...styles.card, borderColor: colors.tint } : styles.card}>
      <View>
        <Text style={styles.name}>{row.name}</Text>
        <Text style={styles.sub}>
          {[row.code, row.designation].filter(Boolean).join(" · ")}
          {row.status && !statuses.includes(row.status) ? ` · ${row.status}` : ""}
        </Text>
      </View>
      <View style={styles.statuses}>
        {statuses.map((status) => {
          const on = row.status === status;
          return (
            <Pressable
              key={status}
              style={[styles.status, on && styles.statusOn]}
              onPress={() => onEdit({ status })}
              disabled={disabled}
              accessibilityRole="button"
              accessibilityState={{ selected: on, disabled }}
              accessibilityLabel={`${row.name}: ${status}`}
            >
              <Text style={[styles.statusText, on && styles.statusTextOn]} numberOfLines={1}>
                {SHORT[status] ?? status}
              </Text>
            </Pressable>
          );
        })}
      </View>
      {isWorking(row.status) ? (
        <View style={styles.times}>
          <TimeBox label="In" value={row.check_in} disabled={disabled}
            onChange={(check_in) => onEdit({ check_in })} />
          <TimeBox label="Out" value={row.check_out} disabled={disabled}
            onChange={(check_out) => onEdit({ check_out })} />
        </View>
      ) : null}
      {row.status ? (
        <TextInput
          style={styles.remarks}
          value={row.remarks}
          onChangeText={(remarks) => onEdit({ remarks })}
          editable={!disabled}
          placeholder="Remarks"
          placeholderTextColor={colors.textFaint}
          maxLength={255}
        />
      ) : null}
    </Card>
  );
}

function TimeBox({
  label,
  value,
  disabled,
  onChange,
}: {
  label: string;
  value: string;
  disabled: boolean;
  onChange: (value: string) => void;
}) {
  const styles = useStyles();
  const [show, setShow] = useState(false);
  return (
    <View style={styles.time}>
      <Pressable style={styles.timePick} onPress={() => setShow(true)} disabled={disabled}
        accessibilityRole="button" accessibilityLabel={`${label}: ${value || "not set"}`}>
        <Text style={styles.sub}>{label}</Text>
        <Text style={styles.timeValue}>{value || "--:--"}</Text>
      </Pressable>
      {value && !disabled ? (
        <Pressable onPress={() => onChange("")} accessibilityLabel={`Clear ${label} time`} hitSlop={8}>
          <Text style={styles.clear}>✕</Text>
        </Pressable>
      ) : null}
      {show ? (
        <TimePicker
          value={value}
          onPick={(picked) => {
            setShow(false);
            if (picked) onChange(picked);
          }}
        />
      ) : null}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  content: { padding: spacing.md, gap: spacing.sm, paddingBottom: spacing.xl },
  header: { gap: spacing.sm },
  all: { flexDirection: "row", alignItems: "center", gap: spacing.lg },
  allLabel: { ...type.caption, color: colors.textMuted },
  link: { ...type.label, color: colors.tint },
  note: { ...type.caption, color: colors.textMuted },
  card: { gap: spacing.sm },
  name: { ...type.h3, color: colors.text },
  sub: { ...type.caption, color: colors.textMuted },
  statuses: { flexDirection: "row", gap: spacing.xs },
  status: {
    flex: 1,
    minHeight: 38,
    alignItems: "center",
    justifyContent: "center",
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.md,
  },
  statusOn: { backgroundColor: colors.tint, borderColor: colors.tint },
  statusText: { ...type.label, color: colors.text },
  statusTextOn: { color: "#fff" },
  times: { flexDirection: "row", gap: spacing.sm },
  time: {
    flex: 1,
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    minHeight: 40,
    paddingHorizontal: spacing.md,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.md,
  },
  timePick: { flex: 1, flexDirection: "row", alignItems: "center", gap: spacing.sm, alignSelf: "stretch" },
  timeValue: { ...type.label, color: colors.text },
  clear: { ...type.label, color: colors.textMuted },
  remarks: {
    minHeight: 40,
    paddingHorizontal: spacing.md,
    paddingVertical: spacing.xs,
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: radius.md,
    ...type.label,
    color: colors.text,
  },
  footer: { padding: spacing.md, gap: spacing.sm, borderTopWidth: 1, borderTopColor: colors.border, backgroundColor: colors.surface },
}));
