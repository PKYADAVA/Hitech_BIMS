import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { useQuery } from "@tanstack/react-query";
import React, { useLayoutEffect } from "react";
import { RefreshControl, ScrollView, Text, View } from "react-native";

import { fetchDevice } from "@/api/security";
import { DeviceButtons, toneFor, useSecurityMe } from "@/components/securityParts";
import { Badge, Card, DetailRow, EmptyOrError, Loading, Screen } from "@/components/ui";
import { ModuleStackParams } from "@/navigation/types";
import { makeStyles, spacing, type } from "@/theme";

type Props = NativeStackScreenProps<ModuleStackParams, "SecurityDevice">;

/** One device: what it is, what can be done to it, its sessions and its history. */
export function SecurityDeviceScreen({ navigation, route }: Props) {
  const styles = useStyles();
  useLayoutEffect(() => navigation.setOptions({ title: "Device details" }), [navigation]);
  const me = useSecurityMe();
  const { id } = route.params;
  const query = useQuery({ queryKey: ["security", "device", id], queryFn: () => fetchDevice(id) });
  const d = query.data;

  if (!d) {
    return (
      <Screen edges={["left", "right"]}>
        {query.isError
          ? <EmptyOrError icon="⚠️" message={(query.error as Error).message} onRetry={() => query.refetch()} />
          : <Loading />}
      </Screen>
    );
  }

  return (
    <Screen edges={["left", "right"]}>
      <ScrollView contentContainerStyle={styles.content}
        refreshControl={<RefreshControl refreshing={query.isRefetching} onRefresh={() => query.refetch()} />}>
        <Card>
          <View style={styles.head}>
            <Text style={styles.name}>{d.device_name || "Device"}</Text>
            <Badge label={d.status_label} tone={toneFor(d.status_label)} />
          </View>
          <DetailRow label="User" value={d.username} />
          <DetailRow label="Employee" value={d.employee || "—"} />
          <DetailRow label="Device Model" value={d.device_model || "—"} />
          <DetailRow label="Operating System" value={d.os_version || "—"} />
          <DetailRow label="App Version" value={d.app_version || "—"} />
          {d.platform !== "web" ? <DetailRow label="Push alerts" value={d.push ? "On" : "Off"} /> : null}
          <DetailRow label="Registered On" value={d.registered_at} />
          <DetailRow label="Last Seen" value={d.last_seen_at} />
          <DeviceButtons deviceId={d.id} status={d.status} trusted={d.is_trusted} own={d.current} permissions={me.permissions} />
        </Card>

        <Text style={styles.section}>Recent sessions</Text>
        {d.sessions.map((s) => (
          <Card key={s.id} style={styles.card}>
            <View style={styles.head}>
              <Text style={styles.line}>{s.login_at}</Text>
              <Badge label={s.status_label} tone={toneFor(s.status)} />
            </View>
            <Text style={styles.meta}>Last used {s.last_activity_at}  ·  {s.ip_address}</Text>
            {s.reason ? <Text style={styles.meta}>{s.reason}</Text> : null}
          </Card>
        ))}

        {d.history ? (
          <>
            <Text style={styles.section}>History</Text>
            {d.history.map((h) => (
              <Card key={h.id} style={styles.card}>
                <Text style={styles.line}>{h.event.replace(/_/g, " ")}</Text>
                <Text style={styles.meta}>{h.time}  ·  {h.ip_address}</Text>
                {h.details ? <Text style={styles.meta}>{h.details}</Text> : null}
              </Card>
            ))}
          </>
        ) : null}
      </ScrollView>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  content: { padding: spacing.md, paddingBottom: spacing.xxl },
  head: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  name: { ...type.h3, color: colors.text, flex: 1 },
  section: { ...type.label, color: colors.textMuted, textTransform: "uppercase", marginVertical: spacing.sm },
  card: { marginBottom: spacing.sm, padding: spacing.md },
  line: { ...type.body, color: colors.text, flex: 1 },
  meta: { ...type.caption, color: colors.textMuted, marginTop: 2 },
}));
