import { useFocusEffect } from "@react-navigation/native";
import React, { useCallback } from "react";
import { ActivityIndicator, Pressable, Text, View } from "react-native";

import { MyAttendance, PunchEvent } from "@/api/myAttendance";
import { offlineLine, useAttendance, useOnline } from "@/attendance/useAttendance";
import { PUNCH_IN_COLOUR, PUNCH_NAMES, punchWords, usePunch } from "@/attendance/usePunch";
import { WorkedTime } from "@/attendance/WorkedTime";
import { AppIcon } from "@/components/AppIcon";
import { Badge, Card, SectionHeader, withAlpha } from "@/components/ui";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";
import { useRouteStore } from "@/tracking/routeRecording";
import { formatDate } from "@/utils/format";

/** Only what is wrong with route recording: working as it should, it says nothing. */
const ROUTE_LINES: Record<string, string> = {
  needs_permission: "Route not recording: location is not allowed",
  failed: "Route not recording: it could not start",
  update_app: "Install the latest app to record your route",
};

const GREEN = "#0f9d58";
const AMBER = "#d97706";

/** What the day looks like, and the one thing to do next. My Attendance heads its day the same way. */
export function describeDay(data: MyAttendance) {
  const { today } = data;
  const note = today.pending ? " (pending approval)" : "";
  if (data.can_check_out) {
    return {
      title: "You are punched in", detail: `Since ${today.since || today.check_in}${note}`, colour: GREEN, icon: "clock-outline" as const,
      badge: { label: today.status, tone: /late|half|absent/i.test(today.status) ? "warning" as const : "success" as const },
      next: { event: "check_out" as PunchEvent, colour: AMBER },
    };
  }
  const punchIn = data.can_check_in ? { event: "check_in" as PunchEvent, colour: PUNCH_IN_COLOUR } : null;
  if (today.check_out) {
    return {
      title: "Punched out", detail: `${today.status}${note}`, colour: GREEN, icon: "check-circle-outline" as const,
      badge: { label: "out", tone: "neutral" as const }, next: punchIn,
    };
  }
  if (data.blocked) {
    return {
      title: "Punch In blocked", detail: punchWords(data.blocked), colour: AMBER, icon: "alert-circle-outline" as const,
      badge: { label: "blocked", tone: "danger" as const }, next: null,
    };
  }
  return {
    title: "Not punched in", detail: data.shift || "Your day has not started.", colour: AMBER,
    icon: "clock-outline" as const, badge: { label: "not started", tone: "warning" as const },
    next: punchIn,
  };
}

/**
 * Punch In and Punch Out on Home, so the day can be started and ended without
 * going through HR. Attendance type and remarks stay on My Attendance.
 */
export function AttendanceCard({ onOpen }: { onOpen: () => void }) {
  const styles = useStyles();
  const { colors } = useTheme();
  const { query, data, waiting } = useAttendance();
  const online = useOnline();
  const { refetch } = query;
  const { busy, record } = usePunch(data, refetch);
  const route = useRouteStore((s) => s.state);

  // Home stays mounted, so a punch made elsewhere or a new day must be re-read.
  useFocusEffect(useCallback(() => {
    refetch();
  }, [refetch]));

  // Nothing to check in against, or not yet known: no card rather than a dead one.
  if (!data || data.no_employee) return null;

  const { today } = data;
  const view = describeDay(data);
  if (waiting) view.detail = "Waiting to send: connect to the internet";
  const next = view.next;
  const offline = offlineLine(online, data.can_check_out, route === "on");

  return (
    <View>
      <SectionHeader widget title="My Attendance" subtitle={formatDate(data.date)} />
      <Card own style={styles.card}>
        <View style={styles.top}>
          <View style={[styles.icon, { backgroundColor: withAlpha(view.colour, 0.14) }]}>
            <AppIcon name={view.icon} size={18} color={view.colour} />
          </View>
          <View style={styles.main}>
            <Text style={styles.title}>{view.title}</Text>
            <Text style={styles.muted} numberOfLines={3}>{view.detail}</Text>
          </View>
          <Badge label={view.badge.label} tone={view.badge.tone} />
        </View>

        <View style={styles.times}>
          {([["Punch In", today.check_in], ["Punch Out", today.check_out]] as const)
            .map(([label, value], index) => (
              <View key={label} style={[styles.time, index > 0 && styles.divider]}>
                <Text style={styles.label}>{label}</Text>
                <Text style={styles.value}>{value || "-"}</Text>
              </View>
            ))}
          <View style={[styles.time, styles.divider, styles.duration]}>
            <Text style={styles.label}>Duration</Text>
            <WorkedTime data={data} fetchedAt={query.dataUpdatedAt} style={styles.value} />
          </View>
        </View>

        {offline ? (
          <View style={styles.route}>
            <AppIcon name="wifi-off" size={14} color={AMBER} />
            <Text style={[styles.routeText, { color: AMBER }]}>{offline}</Text>
          </View>
        ) : null}

        {ROUTE_LINES[route] ? (
          <View style={styles.route}>
            <AppIcon name="map-marker-path" size={14} color={colors.danger} />
            <Text style={[styles.routeText, { color: colors.danger }]}>{ROUTE_LINES[route]}</Text>
          </View>
        ) : null}

        {next ? (
          <Pressable style={({ pressed }) => [styles.punch, { backgroundColor: next.colour }, (!!busy || pressed) && styles.dim]}
                     disabled={!!busy}
                     onPress={() => record(next.event, { attendance_type: "regular", remarks: "" })}
                     accessibilityRole="button" accessibilityState={{ disabled: !!busy, busy: !!busy }}>
            {busy ? <ActivityIndicator size="small" color="#fff" /> : null}
            <Text style={styles.punchText}>{busy || PUNCH_NAMES[next.event]}</Text>
          </Pressable>
        ) : null}

        <Pressable style={styles.more} onPress={onOpen} accessibilityRole="button" hitSlop={8}>
          <Text style={styles.link}>Open My Attendance</Text>
          <AppIcon name="chevron-right" size={16} color={colors.tint} />
        </Pressable>
      </Card>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  card: { padding: spacing.sm + 2, gap: spacing.sm },
  top: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  icon: { width: 34, height: 34, borderRadius: radius.sm, alignItems: "center", justifyContent: "center" },
  main: { flex: 1 },
  title: { ...type.label, color: colors.text, fontWeight: "700" },
  muted: { ...type.caption, fontSize: 11, lineHeight: 15, color: colors.textMuted },
  times: { flexDirection: "row", backgroundColor: colors.surface, borderRadius: radius.sm, paddingVertical: spacing.xs },
  time: { flex: 1, alignItems: "center" },
  divider: { borderLeftWidth: 1, borderLeftColor: colors.border },
  // Wider than the two times: it carries seconds.
  duration: { flex: 1.4 },
  label: { ...type.caption, fontSize: 11, lineHeight: 14, color: colors.textMuted },
  value: { ...type.label, color: colors.text },
  route: { flexDirection: "row", alignItems: "center", gap: spacing.xs },
  routeText: { ...type.caption, fontSize: 11, color: colors.textMuted, flex: 1 },
  // A centred pill. It widens while it is saying what it is waiting for.
  punch: {
    flexDirection: "row", alignItems: "center", justifyContent: "center", alignSelf: "center",
    gap: spacing.sm, height: 44, minWidth: 144, paddingHorizontal: spacing.xl, borderRadius: radius.pill,
  },
  punchText: { ...type.title, color: "#fff", fontWeight: "600" },
  dim: { opacity: 0.7 },
  more: { flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 2 },
  link: { ...type.caption, color: colors.tint, fontWeight: "600" },
}));
