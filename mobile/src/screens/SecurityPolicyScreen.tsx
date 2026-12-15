import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { useQuery } from "@tanstack/react-query";
import React, { useEffect, useLayoutEffect, useState } from "react";
import { ScrollView, Text, View } from "react-native";

import {
  fetchPolicy, fetchRolePermissions, PolicyData, resetPolicy, savePolicy, saveRolePermissions,
} from "@/api/security";
import { FormControl } from "@/components/form";
import { attempt, useSecurityMe } from "@/components/securityParts";
import { Button, Card, EmptyOrError, Loading, Screen } from "@/components/ui";
import { ModuleStackParams } from "@/navigation/types";
import { makeStyles, spacing, type } from "@/theme";
import { confirm } from "@/ui/confirm";

type Props = NativeStackScreenProps<ModuleStackParams, "SecurityPolicy">;

/** The web's Device Policy tab, with the role permissions for administrators. */
export function SecurityPolicyScreen({ navigation }: Props) {
  const styles = useStyles();
  useLayoutEffect(() => navigation.setOptions({ title: "Device Policy" }), [navigation]);
  const query = useQuery({ queryKey: ["security", "policy"], queryFn: fetchPolicy });
  const [values, setValues] = useState<PolicyData["values"]>({});
  const [busy, setBusy] = useState(false);
  const me = useSecurityMe();
  useEffect(() => { if (query.data) setValues(query.data.values); }, [query.data]);

  if (!query.data) {
    return (
      <Screen edges={["left", "right"]}>
        {query.isError
          ? <EmptyOrError icon="⚠️" message={(query.error as Error).message} onRetry={() => query.refetch()} />
          : <Loading />}
      </Screen>
    );
  }

  const send = async (title: string, message: string, work: () => Promise<unknown>, done: string) => {
    if (!(await confirm({ title, message, confirmLabel: title }))) return;
    setBusy(true);
    await attempt(work, done);
    setBusy(false);
  };

  return (
    <Screen edges={["left", "right"]}>
      <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
        <Card>
          {query.data.settings.map((s) => (
            <View key={s.key} style={styles.setting}>
              <FormControl
                field={{ name: s.key, label: s.label,
                  type: s.kind === "bool" ? "boolean" : s.kind === "int" ? "number" : "text" }}
                value={s.kind === "bool" ? String(values[s.key] === true) : String(values[s.key] ?? "")}
                onChange={(v) => setValues((was) => ({ ...was, [s.key]: s.kind === "bool" ? v === "true" : v }))} />
              <Text style={styles.help}>{s.help}</Text>
            </View>
          ))}
        </Card>
        <Button title="Save Policy" loading={busy} onPress={() => send(
          "Save Policy", "These settings apply to everyone. People who no longer meet them are signed out.",
          () => savePolicy(Object.fromEntries(query.data.settings.map((s) =>
            [s.key, s.kind === "int" ? Number(values[s.key] || 0) : values[s.key]]))),
          "Policy saved.")} />
        <Button title="Reset to Defaults" variant="ghost" disabled={busy} onPress={() => send(
          "Reset to Defaults", "Put every setting back to how it was before this module?",
          resetPolicy, "Defaults restored.")} />
        {me.data?.is_admin ? <RolePermissionsCard /> : null}
      </ScrollView>
    </Screen>
  );
}

/** Which of the module's permissions each role holds. */
function RolePermissionsCard() {
  const styles = useStyles();
  const query = useQuery({ queryKey: ["security", "roles"], queryFn: fetchRolePermissions });
  const [role, setRole] = useState("");
  const [codes, setCodes] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const data = query.data;
  const chosen = data?.roles.find((r) => String(r.id) === role) ?? data?.roles[0];
  // The ticks follow the role on screen, and what the server says it holds.
  const held = chosen?.codes.join(",") ?? "";
  useEffect(() => { setCodes(held ? held.split(",") : []); }, [chosen?.id, held]);

  if (query.isError) {
    return <EmptyOrError icon="⚠️" message={(query.error as Error).message} onRetry={() => query.refetch()} />;
  }
  if (!data) return <Loading />;

  const save = async () => {
    if (!chosen) return;
    setBusy(true);
    await attempt(() => saveRolePermissions(chosen.id, codes), `Permissions saved for ${chosen.name}.`);
    setBusy(false);
  };

  return (
    <Card>
      <Text style={styles.title}>Role permissions</Text>
      <Text style={styles.help}>Superusers and Admin roles may do everything.</Text>
      {chosen ? (
        <>
          <FormControl
            field={{ name: "role", label: "Role", type: "select",
              options: data.roles.map((r) => ({ value: String(r.id), label: r.name })) }}
            value={String(chosen.id)} onChange={setRole} />
          {data.permissions.map((p) => (
            <FormControl key={p.code} field={{ name: p.code, label: p.label, type: "boolean" }}
              value={String(codes.includes(p.code))}
              onChange={(v) => setCodes((was) =>
                v === "true" ? [...was.filter((c) => c !== p.code), p.code] : was.filter((c) => c !== p.code))} />
          ))}
          {chosen.suggested.length
            ? <Button title="Tick the suggested ones" variant="ghost" onPress={() => setCodes(chosen.suggested)} />
            : null}
          <Button title="Save permissions" onPress={save} loading={busy} />
        </>
      ) : <Text style={styles.help}>No roles yet.</Text>}
    </Card>
  );
}

const useStyles = makeStyles((colors) => ({
  content: { padding: spacing.md, paddingBottom: spacing.xxl, gap: spacing.sm },
  setting: { marginBottom: spacing.sm },
  title: { ...type.h3, color: colors.text },
  help: { ...type.caption, color: colors.textMuted },
}));
