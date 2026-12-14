import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { useInfiniteQuery } from "@tanstack/react-query";
import React, { useEffect, useLayoutEffect, useState } from "react";
import { FlatList, Modal, Pressable, RefreshControl, ScrollView, Text, View } from "react-native";

import { fetchRules, resetRule, RuleRow, saveRule } from "@/api/security";
import { FilterCell, FilterGrid } from "@/components/FilterGrid";
import { FormControl } from "@/components/form";
import { useHideOnScroll } from "@/components/HideOnScroll";
import { attempt, refreshSecurity, useSecurityMe } from "@/components/securityParts";
import { Badge, Button, Card, EmptyOrError, Loading, Screen, SearchBar } from "@/components/ui";
import { ruleProblem, ruleSummary } from "@/domain/security";
import { ModuleStackParams } from "@/navigation/types";
import { makeStyles, spacing, type } from "@/theme";
import { confirm } from "@/ui/confirm";

type Props = NativeStackScreenProps<ModuleStackParams, "SecurityRules">;

const ONLY = [{ value: "ruled", label: "With a rule" }, { value: "locked", label: "Locked to a phone" }];

/** The web's Sign-in Rules tab. */
export function SecurityRulesScreen({ navigation }: Props) {
  const { scrollProps } = useHideOnScroll();
  const styles = useStyles();
  useLayoutEffect(() => navigation.setOptions({ title: "Sign-in Rules" }), [navigation]);

  const [search, setSearch] = useState("");
  const [typed, setTyped] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => setTyped(search), 400);
    return () => clearTimeout(timer);
  }, [search]);
  const [only, setOnly] = useState("");
  const [editing, setEditing] = useState<RuleRow | null>(null);

  const list = useInfiniteQuery({
    queryKey: ["security", "rules", typed, only],
    queryFn: ({ pageParam }) => fetchRules({ search: typed, only, page: pageParam }),
    initialPageParam: 1,
    getNextPageParam: (last) => (last.page < last.pages ? last.page + 1 : undefined),
  });
  const rows = list.data?.pages.flatMap((p) => p.rows) ?? [];

  return (
    <Screen edges={["left", "right"]}>
      <FlatList
        {...scrollProps}
        data={rows}
        keyExtractor={(r) => String(r.user_id)}
        style={styles.screen}
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
        refreshControl={<RefreshControl refreshing={list.isRefetching && !list.isFetchingNextPage}
          onRefresh={() => refreshSecurity()} />}
        ListHeaderComponent={
          <View style={styles.header}>
            <SearchBar value={search} onChangeText={setSearch} placeholder="User or employee" />
            <FilterGrid>
              <FilterCell>
                <FormControl
                  field={{ name: "only", label: "Show", type: "select", filter: true, options: ONLY,
                    clearLabel: "All users", placeholder: "All users" }}
                  value={only} onChange={setOnly} />
              </FilterCell>
            </FilterGrid>
          </View>
        }
        renderItem={({ item: r }) => (
          <Card onPress={() => setEditing(r)} style={styles.card}>
            <View style={styles.head}>
              <Text style={styles.name} numberOfLines={1}>{r.employee || r.username}</Text>
              {r.has_rule
                ? <Badge label={r.is_enabled ? "Enabled" : "Disabled"} tone={r.is_enabled ? "success" : "neutral"} />
                : <Badge label="No rule" tone="neutral" />}
            </View>
            <Text style={styles.meta}>{r.username}</Text>
            <Text style={styles.meta}>{ruleSummary(r)}</Text>
          </Card>
        )}
        onEndReached={() => { if (list.hasNextPage && !list.isFetchingNextPage) void list.fetchNextPage(); }}
        ListFooterComponent={list.isFetchingNextPage ? <Loading /> : null}
        ListEmptyComponent={
          list.isError ? (
            <EmptyOrError icon="⚠️" message={(list.error as Error).message} onRetry={() => list.refetch()} />
          ) : list.isLoading ? <Loading label="Loading…" /> : <EmptyOrError icon="👤" message="No user matches." />
        }
      />
      {editing ? <RuleSheet rule={editing} onClose={() => setEditing(null)} /> : null}
    </Screen>
  );
}

function RuleSheet({ rule, onClose }: { rule: RuleRow; onClose: () => void }) {
  const styles = useStyles();
  const me = useSecurityMe();
  const [on, setOn] = useState({
    is_enabled: rule.is_enabled, lock_to_one_phone: rule.lock_to_one_phone, app_only: rule.app_only,
    web_only: rule.web_only, require_approval: rule.require_approval,
  });
  const [maxDevices, setMaxDevices] = useState(rule.max_devices === null ? "" : String(rule.max_devices));
  const [phone, setPhone] = useState("");
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);

  const send = async (work: () => Promise<unknown>, done: string) => {
    setBusy(true);
    const ok = await attempt(work, done);
    setBusy(false);
    if (ok) onClose();
  };

  const save = () => {
    const wrong = ruleProblem(on.app_only, on.web_only, maxDevices);
    setProblem(wrong);
    if (wrong) return;
    void send(() => saveRule(rule.user_id, {
      ...on,
      max_devices: maxDevices.trim() === "" ? null : Number(maxDevices),
      ...(phone ? { locked_device_id: Number(phone) } : {}),
    }), `Rule saved for ${rule.username}.`);
  };

  const release = async () => {
    if (!(await confirm({
      title: "Release phone",
      message: `${rule.username}'s phones are signed out, and the next one to sign in takes the lock.`,
      confirmLabel: "Release",
    }))) return;
    void send(() => saveRule(rule.user_id, { release: true }), "Phone released.");
  };

  const reset = async () => {
    if (!(await confirm({
      title: "Reset rule", message: `Remove every limit set for ${rule.username}?`,
      confirmLabel: "Remove", destructive: true,
    }))) return;
    void send(() => resetRule(rule.user_id), "Rule removed.");
  };

  const toggle = (name: keyof typeof on, label: string) => (
    <FormControl field={{ name, label, type: "boolean" }} value={on[name] ? "true" : "false"}
      onChange={(v) => { setProblem(""); setOn((was) => ({ ...was, [name]: v === "true" })); }} />
  );

  return (
    <Modal visible animationType="slide" onRequestClose={onClose}>
      <Screen edges={["top", "left", "right", "bottom"]}>
        <View style={styles.sheetHead}>
          <Text style={styles.sheetTitle} numberOfLines={1}>Sign-in rule: {rule.username}</Text>
          <Pressable onPress={onClose} hitSlop={8}><Text style={styles.close}>Close</Text></Pressable>
        </View>
        <ScrollView style={{ flex: 1 }} contentContainerStyle={styles.form} keyboardShouldPersistTaps="handled">
          {toggle("is_enabled", "Rule is enabled")}
          {toggle("lock_to_one_phone", "Lock to one phone")}
          {on.lock_to_one_phone ? (
            <>
              <FormControl
                field={{ name: "locked_device_id", label: "Locked phone", type: "select",
                  options: rule.phones.map((p) => ({ value: String(p.id), label: p.name })),
                  placeholder: rule.locked_device || "The next phone to sign in" }}
                value={phone} onChange={setPhone} />
              {rule.locked_device_id
                ? <Button title="Release this phone" variant="ghost" onPress={release} disabled={busy} />
                : null}
            </>
          ) : null}
          {/* The server refuses it for one's own and a protected account, so it is not offered. */}
          {rule.protected ? null : toggle("app_only", "App only (no website)")}
          {toggle("web_only", "Web only (no app)")}
          <FormControl
            field={{ name: "max_devices", label: "Maximum phones", type: "number",
              placeholder: `As the policy says: ${rule.default_max_devices || "no limit"}` }}
            value={maxDevices} onChange={(v) => { setProblem(""); setMaxDevices(v); }} />
          {toggle("require_approval", "New devices need approval")}
          {problem ? <Text style={styles.problem}>{problem}</Text> : null}
          <Button title="Save" onPress={save} loading={busy} disabled={!me.can("rules.manage")} />
          {rule.has_rule ? <Button title="Reset" variant="danger" onPress={reset} disabled={busy} /> : null}
        </ScrollView>
      </Screen>
    </Modal>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  content: { padding: spacing.md, paddingBottom: spacing.xxl },
  header: { gap: spacing.sm, marginBottom: spacing.sm },
  card: { marginBottom: spacing.sm, padding: spacing.md },
  head: { flexDirection: "row", alignItems: "center", gap: spacing.xs },
  name: { ...type.title, color: colors.text, flex: 1 },
  meta: { ...type.caption, color: colors.textMuted, marginTop: 2 },
  sheetHead: {
    flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm,
    padding: spacing.md, borderBottomWidth: 1, borderBottomColor: colors.border,
  },
  sheetTitle: { ...type.h3, color: colors.text, flex: 1 },
  close: { ...type.title, color: colors.tint },
  form: { padding: spacing.md, gap: spacing.sm },
  problem: { ...type.caption, color: colors.danger },
}));
