import React, { useState } from "react";
import { ActivityIndicator, Image, Linking, Pressable, RefreshControl, ScrollView, Text, View } from "react-native";

import { useHideOnScroll } from "@/components/HideOnScroll";
import { PunchEvent } from "@/api/myAttendance";
import { selfieMode } from "@/attendance/selfie";
import { offlineLine, useAttendance, useOnline } from "@/attendance/useAttendance";
import { PUNCH_IN_COLOUR, PUNCH_NAMES, punchWords, usePunch } from "@/attendance/usePunch";
import { WorkedTime } from "@/attendance/WorkedTime";
import { AppIcon } from "@/components/AppIcon";
import { describeDay } from "@/components/AttendanceCard";
import { FormControl } from "@/components/form";
import { PictureViewer } from "@/components/PictureViewer";
import { Badge, withAlpha } from "@/components/ui";
import { MEDIA_BASE_URL } from "@/config";
import { fileUrl } from "@/layer/files";
import { useAuthStore } from "@/store/authStore";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";
import { allowAlways, allowRouteRecording, refreshRouteRecording, useRouteStore } from "@/tracking/routeRecording";
import { formatDate } from "@/utils/format";

/** How a day went, as a colour that can be read at a glance. */
function dayTone(status: string) {
  if (/absent/i.test(status)) return "danger" as const;
  if (/not punched|late|half/i.test(status)) return "warning" as const;
  return /present|on duty/i.test(status) ? "success" as const : "neutral" as const;
}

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
  const [noting, setNoting] = useState(false);
  const [viewing, setViewing] = useState<{ uri: string; label: string } | null>(null);
  const { query, data, waiting } = useAttendance();
  const online = useOnline();
  const { busy, record } = usePunch(data, () => query.refetch());
  const userId = useAuthStore((s) => String(s.user?.id ?? ""));
  const route = useRouteStore((s) => s.state);
  const batteryLimited = useRouteStore((s) => s.batteryRestricted);
  const routeProblem = useRouteStore((s) => s.problem);
  const whileUsingOnly = useRouteStore((s) => s.whileUsingOnly);
  const locationAllowed = useRouteStore((s) => s.locationAllowed);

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
          Your account has no linked Employee record, so there is nothing to punch in against.
          Contact HR if this is unexpected.
        </Text>
      </View>
    );
  }

  const { today, month } = data;
  const figures = [
    ["Present", month.present, colors.successLight, colors.success],
    ["Late", month.late, colors.warningLight, "#b45309"],
    ["Half Day", month.half_day, colors.warningLight, "#b45309"],
    ["Absent", month.absent, colors.dangerLight, colors.danger],
  ] as const;
  // Headed and tinted as the Home card is, so the two never disagree.
  const view = describeDay(data);
  const since = data.can_check_out ? `Since ${today.since || today.check_in}` : "";
  const status = today.status === "Not Checked In" ? "Not punched in" : punchWords(today.status);
  const typeName = data.types.find((t) => t.value === today.attendance_type)?.label || "";
  // Only the one that can be done now is offered.
  const next = data.can_check_out
    ? { event: "check_out" as PunchEvent, colour: "#d97706", icon: "logout" as const }
    : data.can_check_in
      ? { event: "check_in" as PunchEvent, colour: PUNCH_IN_COLOUR, icon: "login" as const }
      : null;
  const punch = (event: PunchEvent) => record(event, { attendance_type: kind, remarks }, () => {
    setRemarks("");
    setNoting(false);
  });

  return (
    <ScrollView {...scrollProps} style={styles.screen} contentContainerStyle={styles.content}
                keyboardShouldPersistTaps="handled"
                refreshControl={<RefreshControl refreshing={query.isRefetching} onRefresh={() => query.refetch()} />}>
      <View style={styles.who}>
        <View style={styles.dateRow}>
          <AppIcon name="account-outline" size={18} color={colors.tint} />
          <Text style={[styles.person, styles.grow]}>{data.name}</Text>
        </View>
        {data.designation || data.branch ? (
          <Text style={styles.muted}>{[data.designation, data.branch].filter(Boolean).join("  ·  ")}</Text>
        ) : null}
        <View style={styles.dateRow}>
          <AppIcon name="calendar-month-outline" size={18} color={colors.tint} />
          <Text style={styles.date}>{[formatDate(data.date), data.shift].filter(Boolean).join("  ·  ")}</Text>
        </View>
      </View>

      <View style={[styles.card, {
        borderColor: withAlpha(view.colour, 0.45), backgroundColor: withAlpha(view.colour, 0.07),
      }]}>
        <View style={styles.dayHead}>
          <View style={[styles.icon, { backgroundColor: withAlpha(view.colour, 0.14) }]}>
            <AppIcon name={view.icon} size={18} color={view.colour} />
          </View>
          <View style={styles.grow}>
            <Text style={styles.title}>{view.title}</Text>
            {since ? <Text style={styles.muted}>{since}</Text> : null}
          </View>
          <Badge label={status + (today.pending ? " (pending approval)" : "")} tone={dayTone(status)} />
        </View>
        <View style={styles.duration}>
          <Text style={styles.muted}>Duration</Text>
          {today.check_in
            ? <WorkedTime data={data} fetchedAt={query.dataUpdatedAt} style={styles.clock} />
            : <Text style={[styles.clock, styles.clockIdle]}>00h 00m 00s</Text>}
        </View>
        {today.pending && today.pending_reason ? <Text style={styles.muted}>{today.pending_reason}</Text> : null}
        {today.remarks ? <Text style={styles.muted}>Remarks: {today.remarks}</Text> : null}
        {today.photos.length ? (
          <View style={styles.photos}>
            {today.photos.map((photo) => {
              const uri = fileUrl(MEDIA_BASE_URL, photo.url);
              return (
                <Pressable key={photo.label} onPress={() => setViewing({ uri, label: punchWords(photo.label) })}
                           accessibilityRole="button" accessibilityLabel={`Open ${punchWords(photo.label)} selfie`}>
                  <Image source={{ uri }} style={styles.thumb} />
                  <Text style={styles.label}>{punchWords(photo.label)}</Text>
                </Pressable>
              );
            })}
          </View>
        ) : null}

        {next ? (
          <>
            <View style={styles.extras}>
              <View style={styles.grow}>
                {data.can_check_out ? (!typeName ? null : (
                  // Fixed at Punch In: Punch Out does not change what kind of day it is.
                  <View style={styles.locked} accessibilityLabel={`Attendance Type ${typeName}, locked`}>
                    <View style={styles.grow}>
                      <Text style={styles.label}>Attendance Type</Text>
                      <Text style={styles.value}>{typeName}</Text>
                    </View>
                    <AppIcon name="lock-outline" size={16} color={colors.textFaint} />
                  </View>
                )) : (
                  <FormControl field={{ name: "attendance_type", label: "Attendance Type", type: "select",
                                        options: data.types, filter: true, required: true }}
                               value={kind} onChange={setKind} />
                )}
              </View>
              {noting ? null : (
                <Pressable onPress={() => setNoting(true)} accessibilityRole="button" hitSlop={8}>
                  <Text style={styles.retryText}>Add remark</Text>
                </Pressable>
              )}
            </View>
            {noting ? (
              <FormControl field={{ name: "remarks", label: "Remarks (optional)", type: "text" }}
                           value={remarks} onChange={setRemarks} />
            ) : null}
            <Pressable style={[styles.punch, { backgroundColor: next.colour }, !!busy && styles.off]}
                       disabled={!!busy} onPress={() => punch(next.event)}
                       accessibilityRole="button" accessibilityState={{ disabled: !!busy, busy: !!busy }}>
              {busy ? <ActivityIndicator size="small" color="#fff" />
                : <AppIcon name={next.icon} size={20} color="#fff" />}
              <Text style={styles.punchText}>{busy || PUNCH_NAMES[next.event]}</Text>
            </Pressable>
            {selfieMode(data) === "mandatory" ? (
              <Text style={styles.muted}>A selfie is needed to punch in or out.</Text>
            ) : null}
          </>
        ) : null}
      </View>

      {data.blocked ?<Text style={styles.warning}>{punchWords(data.blocked)}</Text> : null}
      {waiting ? (
        <Text style={styles.warning}>
          Your Punch Out is saved on this phone and will be sent when you are online.
        </Text>
      ) : null}
      {offlineLine(online, data.can_check_out, route === "on") ? (
        <Text style={styles.warning}>{offlineLine(online, data.can_check_out, route === "on")}</Text>
      ) : null}

      {/* Recording as it should says nothing: only a problem is shown. */}
      {route !== "off" && (route !== "on" || batteryLimited) ? (
        <View style={styles.card}>
          <Text style={styles.heading}>ROUTE RECORDING</Text>
          {route !== "on" ? (
            <Text style={styles.value}>
              {route === "update_app" ? "Install the latest app to record your route"
                : route === "failed" ? "Not recording: it could not start"
                  : "Off: location is not allowed"}
            </Text>
          ) : null}
          {route === "failed" ? (
            <>
              <Text style={styles.muted}>{routeProblem}</Text>
              <Pressable style={styles.retry} onPress={() => refreshRouteRecording(userId)} accessibilityRole="button">
                <Text style={styles.retryText}>Try again</Text>
              </Pressable>
            </>
          ) : null}
          {route === "needs_permission" ? (
            <>
              <Pressable style={styles.retry} onPress={() => allowRouteRecording(userId)} accessibilityRole="button">
                <Text style={styles.retryText}>Turn on</Text>
              </Pressable>
              <Pressable style={styles.retry} onPress={() => Linking.openSettings()} accessibilityRole="button">
                <Text style={styles.retryText}>Open app settings</Text>
              </Pressable>
            </>
          ) : null}
          {route !== "update_app" && batteryLimited ? (
            <>
              <Text style={styles.value}>
                Battery saving may stop recording. In app settings, set Battery to Unrestricted.
              </Text>
              <Pressable style={styles.retry} onPress={() => Linking.openSettings()} accessibilityRole="button">
                <Text style={styles.retryText}>Battery settings</Text>
              </Pressable>
            </>
          ) : null}
        </View>
      ) : null}

      {whileUsingOnly && route !== "needs_permission" && route !== "update_app" ? (
        <View style={styles.card}>
          <Text style={styles.heading}>LOCATION PERMISSION</Text>
          <View style={styles.pairs}>
            {([["Current", locationAllowed ? "While using the app" : "Not allowed"],
               ["Recommended", "All the time"]] as const).map(([label, value]) => (
              <View key={label} style={styles.pair}>
                <Text style={styles.label}>{label}</Text>
                <Text style={styles.value}>{value}</Text>
              </View>
            ))}
          </View>
          <Pressable style={styles.retry} onPress={() => allowAlways()} accessibilityRole="button">
            <Text style={styles.retryText}>Allow all the time</Text>
          </Pressable>
          <Text style={styles.muted}>Tap Permissions, then Location, then Allow all the time.</Text>
        </View>
      ) : null}

      <View style={styles.card}>
        <View style={styles.dayHead}>
          <Text style={styles.heading}>THIS MONTH</Text>
          <Text style={styles.muted}>
            {month.rate}% present  ·  {month.present} of {month.working_days} shifts
          </Text>
        </View>
        <View style={styles.figures}>
          {figures.map(([label, value, background, foreground]) => (
            <View key={label} style={[styles.figure, { backgroundColor: background }]}>
              <Text style={[styles.name, { color: foreground }]}>{value}</Text>
              <Text style={[styles.label, { color: foreground }]}>{label}</Text>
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
              <Badge label={punchWords(day.status)} tone={dayTone(day.status)} />
            </View>
            <View style={styles.dayHead}>
              <Text style={[styles.muted, styles.grow]}>
                In {day.check_in_display}  ·  {day.check_out_display === "In Progress"
                  ? "Still on duty" : `Out ${day.check_out_display}`}
              </Text>
              <Text style={styles.value}>{day.hours_display}</Text>
            </View>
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
  grow: { flex: 1 },
  icon: { width: 34, height: 34, borderRadius: radius.sm, alignItems: "center", justifyContent: "center" },
  title: { ...type.title, color: colors.text },
  who: { gap: spacing.xs },
  person: { ...type.h2, color: colors.text },
  dateRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  date: { ...type.title, color: colors.text },
  duration: { flexDirection: "row", alignItems: "baseline", justifyContent: "center", gap: spacing.sm },
  clock: { fontSize: 36, lineHeight: 44, fontWeight: "800", letterSpacing: -0.5, color: colors.text },
  clockIdle: { color: colors.textFaint },
  locked: {
    flexDirection: "row", alignItems: "center", gap: spacing.sm, borderWidth: 1, borderColor: colors.border,
    borderRadius: radius.md, backgroundColor: colors.surfaceAlt,
    paddingHorizontal: spacing.md, paddingVertical: spacing.sm,
  },
  extras: { flexDirection: "row", alignItems: "center", gap: spacing.md },
  punch: {
    flexDirection: "row", alignItems: "center", justifyContent: "center",
    gap: spacing.sm, height: 52, borderRadius: radius.pill,
  },
  punchText: { ...type.title, color: "#fff", fontWeight: "800" },
  off: { opacity: 0.4 },
  figures: { flexDirection: "row", gap: spacing.sm },
  figure: { flex: 1, alignItems: "center", borderRadius: radius.md, paddingVertical: spacing.sm },
  day: { borderTopWidth: 1, borderTopColor: colors.border, paddingTop: spacing.sm, gap: 2 },
  dayHead: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: spacing.sm },
  retry: { borderWidth: 1, borderColor: colors.border, borderRadius: radius.md, padding: spacing.md },
  retryText: { ...type.label, color: colors.tint },
}));
