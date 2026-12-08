import { useQuery } from "@tanstack/react-query";
import React, { useState } from "react";
import { ActivityIndicator, Image, Pressable, RefreshControl, ScrollView, Text, View } from "react-native";

import { useHideOnScroll } from "@/components/HideOnScroll";
import { fetchMyAttendance, punch, PunchEvent } from "@/api/myAttendance";
import { capturePhoto, CapturePermissionError, LocationUnavailableError, requireLocation } from "@/capture";
import { AppIcon } from "@/components/AppIcon";
import { FormControl } from "@/components/form";
import { PictureViewer } from "@/components/PictureViewer";
import { MEDIA_BASE_URL } from "@/config";
import { fileUrl } from "@/layer/files";
import { queryClient } from "@/query/queryClient";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";
import { confirm, notify } from "@/ui/confirm";
import { formatDate } from "@/utils/format";

const NAMES: Record<PunchEvent, string> = { check_in: "Check In", check_out: "Check Out" };

/**
 * The signed-in person's own attendance, as the web page has it: check in and
 * out with the phone's location and a selfie, today's status, the month so far
 * and the last seven days. It needs a connection.
 */
export function MyAttendanceScreen() {
  const { scrollProps } = useHideOnScroll();
  const styles = useStyles();
  const { colors } = useTheme();
  const [kind, setKind] = useState("regular");
  const [remarks, setRemarks] = useState("");
  const [busy, setBusy] = useState("");
  const [viewing, setViewing] = useState<{ uri: string; label: string } | null>(null);
  const query = useQuery({ queryKey: ["my-attendance"], queryFn: fetchMyAttendance });
  const data = query.data;

  const record = async (event: PunchEvent) => {
    if (!data || busy) return;
    try {
      setBusy("Finding your location…");
      const point = await requireLocation();
      setBusy("Taking your selfie…");
      const shot = await capturePhoto({ front: true });
      if (!shot && data.selfie_required) {
        notify("Selfie needed", `A selfie is required to ${NAMES[event].toLowerCase()}.`);
        return;
      }
      if (!(await confirm({
        title: `${NAMES[event]}?`,
        message: `Location ${point.latitude}, ${point.longitude}`
          + (shot ? " and your selfie will be sent." : " will be sent, without a selfie."),
        confirmLabel: NAMES[event],
      }))) return;
      setBusy("Sending…");
      const done = await punch(event, {
        latitude: point.latitude, longitude: point.longitude,
        attendance_type: kind, remarks, photo: shot?.uri,
      });
      setRemarks("");
      notify(done.message, `${done.date} ${done.time}`);
      queryClient.invalidateQueries({ queryKey: ["resource"] });
      await query.refetch();
    } catch (e) {
      if (e instanceof LocationUnavailableError) {
        notify("Location needed", "Turn on location and allow this app to use it, then try again.");
      } else if (e instanceof CapturePermissionError) {
        notify("Camera needed", "Allow this app to use the camera, then try again.");
      } else {
        notify("Not recorded", (e as Error).message);
      }
    } finally {
      setBusy("");
    }
  };

  if (!data) {
    return (
      <View style={styles.center}>
        {query.isError ? (
          <>
            <Text style={styles.warning}>{(query.error as Error).message}</Text>
            <Pressable style={styles.retry} onPress={() => query.refetch()} accessibilityRole="button">
              <Text style={styles.retryText}>Try again</Text>
            </Pressable>
          </>
        ) : <ActivityIndicator color={colors.tint} />}
      </View>
    );
  }

  if (data.no_employee) {
    return (
      <View style={styles.center}>
        <Text style={styles.muted}>
          Your account has no linked Employee record, so there is nothing to check in against.
          Contact HR if this is unexpected.
        </Text>
      </View>
    );
  }

  const { today, month } = data;
  const figures: [string, string][] = [
    ["Present", String(month.present)], ["Late", String(month.late)],
    ["Half Day", String(month.half_day)], ["Absent", String(month.absent)],
  ];
  const button = (event: PunchEvent, enabled: boolean, colour: string, icon: "login" | "logout") => (
    <Pressable style={[styles.punch, { backgroundColor: colour }, (!enabled || !!busy) && styles.off]}
               disabled={!enabled || !!busy} onPress={() => record(event)}
               accessibilityRole="button" accessibilityState={{ disabled: !enabled || !!busy }}>
      <AppIcon name={icon} size={20} color="#fff" />
      <Text style={styles.punchText}>{NAMES[event]}</Text>
    </Pressable>
  );

  return (
    <ScrollView {...scrollProps} style={styles.screen} contentContainerStyle={styles.content}
                keyboardShouldPersistTaps="handled"
                refreshControl={<RefreshControl refreshing={query.isRefetching} onRefresh={() => query.refetch()} />}>
      <View style={styles.card}>
        <Text style={styles.name}>{data.name}</Text>
        <Text style={styles.muted}>{[data.designation, data.branch].filter(Boolean).join("  ·  ")}</Text>
        <Text style={styles.muted}>{[formatDate(data.date), data.shift].filter(Boolean).join("  ·  ")}</Text>
      </View>

      <View style={styles.card}>
        <Text style={styles.heading}>TODAY</Text>
        <View style={styles.pairs}>
          {([["Status", today.status + (today.pending ? " (pending approval)" : "")],
             ["Working Hours", today.hours || "-"],
             ["Check In", today.check_in || "-"],
             ["Check Out", today.check_out || "-"]] as const).map(([label, value]) => (
            <View key={label} style={styles.pair}>
              <Text style={styles.label}>{label}</Text>
              <Text style={styles.value}>{value}</Text>
            </View>
          ))}
        </View>
        {today.pending && today.pending_reason ? <Text style={styles.muted}>{today.pending_reason}</Text> : null}
        {today.remarks ? <Text style={styles.muted}>Remarks: {today.remarks}</Text> : null}
        {today.photos.length ? (
          <View style={styles.photos}>
            {today.photos.map((photo) => {
              const uri = fileUrl(MEDIA_BASE_URL, photo.url);
              return (
                <Pressable key={photo.label} onPress={() => setViewing({ uri, label: photo.label })}
                           accessibilityRole="button" accessibilityLabel={`Open ${photo.label} selfie`}>
                  <Image source={{ uri }} style={styles.thumb} />
                  <Text style={styles.label}>{photo.label}</Text>
                </Pressable>
              );
            })}
          </View>
        ) : null}
      </View>

      {data.blocked ? <Text style={styles.warning}>{data.blocked}</Text> : null}

      {data.can_check_in || data.can_check_out ? (
        <View style={styles.card}>
          <FormControl field={{ name: "attendance_type", label: "Attendance Type", type: "select",
                                options: data.types }}
                       value={kind} onChange={setKind} />
          <FormControl field={{ name: "remarks", label: "Remarks (optional)", type: "text" }}
                       value={remarks} onChange={setRemarks} />
        </View>
      ) : null}

      <View style={styles.punches}>
        {button("check_in", data.can_check_in, "#0f9d58", "login")}
        {button("check_out", data.can_check_out, "#d97706", "logout")}
      </View>
      <Text style={styles.muted}>
        {busy || `Your location${data.selfie_required ? " and a selfie are" : " is"} needed to check in or out.`}
      </Text>

      <View style={styles.card}>
        <Text style={styles.heading}>THIS MONTH</Text>
        <Text style={styles.value}>
          {month.rate}% present  ·  {month.present} of {month.working_days} shifts
        </Text>
        <View style={styles.figures}>
          {figures.map(([label, value]) => (
            <View key={label} style={styles.figure}>
              <Text style={styles.name}>{value}</Text>
              <Text style={styles.label}>{label}</Text>
            </View>
          ))}
        </View>
      </View>

      <View style={styles.card}>
        <Text style={styles.heading}>LAST 7 DAYS</Text>
        {data.week.length === 0 ? <Text style={styles.muted}>No attendance yet.</Text> : null}
        {data.week.map((day) => (
          <View key={day.date_display} style={styles.day}>
            <View style={styles.dayHead}>
              <Text style={styles.value}>{day.date_display}</Text>
              <Text style={styles.value}>{day.status}</Text>
            </View>
            <Text style={styles.muted}>
              In {day.check_in_display}  ·  Out {day.check_out_display}  ·  {day.hours_display}
            </Text>
          </View>
        ))}
      </View>
      <PictureViewer picture={viewing} onClose={() => setViewing(null)} />
    </ScrollView>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  center: { flex: 1, alignItems: "center", justifyContent: "center", padding: spacing.lg, gap: spacing.md },
  content: { padding: spacing.md, gap: spacing.md, paddingBottom: spacing.xl },
  card: {
    backgroundColor: colors.surface, borderRadius: radius.lg, borderWidth: 1,
    borderColor: colors.border, padding: spacing.md, gap: spacing.sm,
  },
  name: { ...type.h3, color: colors.text },
  muted: { ...type.caption, color: colors.textMuted },
  warning: { ...type.label, color: colors.danger },
  heading: { ...type.caption, fontWeight: "700", color: colors.textFaint },
  pairs: { flexDirection: "row", flexWrap: "wrap", justifyContent: "space-between", rowGap: spacing.sm },
  pair: { width: "48%" },
  label: { ...type.caption, fontSize: 11, lineHeight: 14, color: colors.textMuted },
  value: { ...type.label, color: colors.text },
  photos: { flexDirection: "row", gap: spacing.md },
  thumb: { width: 72, height: 72, borderRadius: radius.md, backgroundColor: colors.surfaceAlt },
  punches: { flexDirection: "row", gap: spacing.md },
  punch: {
    flex: 1, flexDirection: "row", alignItems: "center", justifyContent: "center",
    gap: spacing.sm, height: 52, borderRadius: radius.md,
  },
  punchText: { ...type.title, color: "#fff", fontWeight: "800" },
  off: { opacity: 0.4 },
  figures: { flexDirection: "row" },
  figure: { flex: 1, alignItems: "center" },
  day: { borderTopWidth: 1, borderTopColor: colors.border, paddingTop: spacing.sm, gap: 2 },
  dayHead: { flexDirection: "row", justifyContent: "space-between" },
  retry: { borderWidth: 1, borderColor: colors.border, borderRadius: radius.md, padding: spacing.md },
  retryText: { ...type.label, color: colors.tint },
}));
