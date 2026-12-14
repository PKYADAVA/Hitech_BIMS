import { useQuery } from "@tanstack/react-query";
import React from "react";
import { RefreshControl, ScrollView, Text, View } from "react-native";

import { fetchMine, signOutAll, signOutSessions } from "@/api/security";
import { attempt, LinkButton, toneFor } from "@/components/securityParts";
import { Badge, Card, EmptyOrError, Loading, Screen } from "@/components/ui";
import { useAuthStore } from "@/store/authStore";
import { makeStyles, spacing, type } from "@/theme";
import { confirm } from "@/ui/confirm";

/** A person's own devices and sessions, from their profile. */
export function MyDevicesScreen() {
  const styles = useStyles();
  const userId = useAuthStore((s) => s.user?.id);
  const query = useQuery({ queryKey: ["security", "mine"], queryFn: fetchMine });
  const data = query.data;

  const ask = async (message: string, work: () => Promise<unknown>) => {
    if (!(await confirm({ title: "Sign out", message, confirmLabel: "Sign out", destructive: true }))) return;
    await attempt(work, "Signed out.");
  };

  if (!data) {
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
        <Text style={styles.section}>Where you are signed in</Text>
        {data.sessions.map((s) => (
          <Card key={s.id} style={styles.card}>
            <View style={styles.head}>
              <Text style={styles.name} numberOfLines={1}>{s.device_name || s.client}</Text>
              {s.current ? <Badge label="This one" tone="info" /> : null}
            </View>
            <Text style={styles.meta}>Signed in {s.login_at}  ·  last used {s.last_activity_at}</Text>
            {!s.current ? (
              <View style={styles.actions}>
                <LinkButton title="Sign out" danger
                  onPress={() => ask("Sign out on that device?", () => signOutSessions([s.id]))} />
              </View>
            ) : null}
          </Card>
        ))}
        {data.sessions.length > 1 && userId !== undefined ? (
          <View style={styles.actions}>
            <LinkButton title="Sign out of all other devices" danger
              onPress={() => ask("Every device except this one will have to sign in again.",
                () => signOutAll(Number(userId)))} />
          </View>
        ) : null}

        <Text style={styles.section}>Your registered devices</Text>
        {data.devices.map((d) => (
          <Card key={d.id} style={styles.card}>
            <View style={styles.head}>
              <Text style={styles.name} numberOfLines={1}>{d.device_name || "Device"}</Text>
              <Badge label={d.status_label} tone={toneFor(d.status_label)} />
            </View>
            <Text style={styles.meta}>{[d.device_model, d.os_version].filter(Boolean).join("  ·  ")}</Text>
            <Text style={styles.meta}>Registered {d.registered_at}  ·  seen {d.last_seen_at}</Text>
          </Card>
        ))}
      </ScrollView>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  content: { padding: spacing.md, paddingBottom: spacing.xxl },
  section: { ...type.label, color: colors.textMuted, textTransform: "uppercase", marginVertical: spacing.sm },
  card: { marginBottom: spacing.sm, padding: spacing.md },
  head: { flexDirection: "row", alignItems: "center", gap: spacing.xs },
  name: { ...type.title, color: colors.text, flex: 1 },
  meta: { ...type.caption, color: colors.textMuted, marginTop: 2 },
  actions: { flexDirection: "row", marginTop: spacing.sm },
}));
