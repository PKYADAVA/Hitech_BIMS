import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import React, { useEffect, useLayoutEffect, useState } from "react";
import { FlatList, Modal, Pressable, RefreshControl, ScrollView, Text, View } from "react-native";

import {
  fetchWhatsappHistory,
  refreshPendingWhatsapp,
  refreshWhatsappStatus,
  retryWhatsapp,
  WhatsappMessageRow,
} from "@/api/whatsapp";
import { FilterCell, FilterGrid, FilterLink, FilterLinks } from "@/components/FilterGrid";
import { FormControl } from "@/components/form";
import { useHideOnScroll } from "@/components/HideOnScroll";
import {
  Badge, BadgeTone, Button, Card, DetailRow, EmptyOrError, Loading, Screen, SearchBar,
} from "@/components/ui";
import { ModuleStackParams } from "@/navigation/types";
import { queryClient } from "@/query/queryClient";
import { makeStyles, spacing, type } from "@/theme";
import { confirm, notify } from "@/ui/confirm";

type Props = NativeStackScreenProps<ModuleStackParams, "WhatsappHistory">;

/** The web page's badge colours, in the phone's tones. */
const TONE: Record<string, BadgeTone> = {
  queued: "neutral", sent: "success", delivered: "success", read: "success",
  failed: "danger", invalid: "danger", disabled: "neutral", mocked: "info", unknown: "warning",
};

const EMPTY = { from_date: "", to_date: "", module: "", template: "", status: "", mobile: "", q: "" };

const titled = (text: string | null | undefined) =>
  text ? text.charAt(0).toUpperCase() + text.slice(1) : "";

const asOptions = (items: { id: string | number; name: string }[] | undefined) =>
  (items ?? []).map((o) => ({ value: String(o.id), label: o.name }));

const filled = (values: typeof EMPTY) =>
  Object.fromEntries(Object.entries(values).filter(([, v]) => v));

/** The web's Status Check line. */
const statusCheck = (m: WhatsappMessageRow) =>
  m.can_refresh ? "Available"
    : m.has_provider_id ? "Status is final" : "Not available (sent before this feature)";

/**
 * The web's WhatsApp History: today's figures, its filters, the log, and on each
 * message View, Check status and Retry.
 */
export function WhatsappHistoryScreen({ navigation }: Props) {
  const { scrollProps } = useHideOnScroll();
  const styles = useStyles();
  useLayoutEffect(() => navigation.setOptions({ title: "WhatsApp History" }), [navigation]);

  const [filters, setFilters] = useState(EMPTY);
  // Typed boxes are sent once the typing pauses.
  const [applied, setApplied] = useState(EMPTY);
  useEffect(() => {
    const timer = setTimeout(() => setApplied(filters), 400);
    return () => clearTimeout(timer);
  }, [filters]);

  const [viewing, setViewing] = useState<WhatsappMessageRow | null>(null);
  const [busy, setBusy] = useState<"retry" | "status" | "pending" | null>(null);

  const query = useQuery({
    queryKey: ["wa-history", applied],
    queryFn: () => fetchWhatsappHistory(filled(applied)),
    placeholderData: keepPreviousData,
  });
  const data = query.data;
  const set = (patch: Partial<typeof EMPTY>) => setFilters((was) => ({ ...was, ...patch }));
  // Dates and the search stay in view; the rest wait behind "More filters".
  const [more, setMore] = useState(false);
  const hidden = [filters.module, filters.template, filters.status, filters.mobile].filter(Boolean).length;
  const changed = Object.values(filters).some(Boolean);

  const run = async (kind: NonNullable<typeof busy>, failure: string, work: () => Promise<void>) => {
    setBusy(kind);
    try {
      await work();
    } catch (e) {
      notify(failure, (e as Error)?.message);
    } finally {
      setBusy(null);
      queryClient.invalidateQueries({ queryKey: ["wa-history"] });
    }
  };

  const retry = async (m: WhatsappMessageRow) => {
    if (!(await confirm({
      title: "Retry WhatsApp",
      message: "Retry this WhatsApp message with the same template and document?",
      confirmLabel: "Retry",
    }))) return;
    await run("retry", "Retry failed", async () => {
      const res = await retryWhatsapp(m.id);
      setViewing(null);
      notify(res.sent ? "Retried" : "Retry failed", res.sent ? `Status: ${res.status}` : res.error || res.status);
    });
  };

  const check = (m: WhatsappMessageRow) =>
    run("status", "Could not check status", async () => {
      const res = await refreshWhatsappStatus(m.id);
      setViewing(null);
      notify("Status", titled(res.status));
    });

  const checkPending = () =>
    run("pending", "Could not refresh pending statuses", async () => {
      const res = await refreshPendingWhatsapp(filled(filters));
      notify("Refresh Pending Status", res.checked === 0
        ? "No pending messages to check."
        : `Checked ${res.checked}: ${res.updated} updated, ${res.unchanged} unchanged, ${res.failed} couldn't be reached.${
          res.more_pending ? " More pending, run again for the next batch." : ""}`);
    });

  const stats = data?.stats;
  const tiles: [string, string][] = [
    ["Today's WhatsApp", String(stats?.today ?? 0)],
    ["Delivered/Sent", String(stats?.delivered ?? 0)],
    ["Failed", String(stats?.failed ?? 0)],
    ["Pending", String(stats?.pending ?? 0)],
    ["Success %", `${stats?.success_rate ?? 0}%`],
    ["This Month", String(stats?.month ?? 0)],
  ];

  const header = (
    <View>
      <View style={styles.tiles}>
        {tiles.map(([label, value]) => (
          <View key={label} style={styles.tile}>
            <Text style={styles.tileLabel} numberOfLines={1}>{label}</Text>
            <Text style={styles.tileValue}>{value}</Text>
          </View>
        ))}
      </View>
      <FilterGrid>
        <FilterCell>
          <FormControl field={{ name: "from_date", label: "From Date", type: "date", filter: true }}
            value={filters.from_date} onChange={(from_date) => set({ from_date })} />
        </FilterCell>
        <FilterCell>
          <FormControl field={{ name: "to_date", label: "To Date", type: "date", filter: true }}
            value={filters.to_date} onChange={(to_date) => set({ to_date })} />
        </FilterCell>
      </FilterGrid>
      {more ? (
        <View style={styles.more}>
          <FilterGrid>
            {([
              ["module", "Module", data?.filters.modules],
              ["template", "Template", data?.filters.templates],
              ["status", "Status", data?.filters.statuses],
            ] as const).map(([name, label, items]) => (
              <FilterCell key={name}>
                <FormControl
                  field={{ name, label, type: "select", filter: true, clearLabel: "-All-",
                    placeholder: "-All-", options: asOptions(items) }}
                  value={filters[name]} onChange={(v) => set({ [name]: v })} />
              </FilterCell>
            ))}
          </FilterGrid>
          <SearchBar value={filters.mobile} onChangeText={(mobile) => set({ mobile })} placeholder="Mobile number contains…" />
        </View>
      ) : null}
      <View style={styles.searches}>
        <SearchBar value={filters.q} onChangeText={(q) => set({ q })} placeholder="Party / document / WAMID" />
      </View>
      <FilterLinks open={more} onToggle={() => setMore((o) => !o)} set={hidden}
        onClear={changed ? () => setFilters(EMPTY) : undefined}>
        <FilterLink title={busy === "pending" ? "Checking…" : "Refresh Pending Status"}
          disabled={busy === "pending"} onPress={checkPending} />
      </FilterLinks>
    </View>
  );

  return (
    <Screen edges={["left", "right"]}>
      <FlatList
        {...scrollProps}
        data={data?.rows ?? []}
        keyExtractor={(m) => String(m.id)}
        style={styles.screen}
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
        refreshControl={<RefreshControl refreshing={query.isRefetching} onRefresh={() => query.refetch()} />}
        ListHeaderComponent={header}
        ListEmptyComponent={
          query.isError ? (
            <EmptyOrError icon="⚠️" message={(query.error as Error)?.message ?? "Could not load the history."}
              onRetry={() => query.refetch()} />
          ) : query.isLoading ? (
            <Loading label="Loading history…" />
          ) : (
            <EmptyOrError icon="💬" message="No WhatsApp records" />
          )
        }
        renderItem={({ item: m }) => (
          <Card onPress={() => setViewing(m)} style={styles.card}>
            <View style={styles.cardHead}>
              <Text style={styles.party} numberOfLines={1}>{m.party_name || m.mobile}</Text>
              <Badge label={titled(m.status)} tone={TONE[m.status] ?? "neutral"} />
            </View>
            <Text style={styles.meta}>
              {[m.created_at, m.mobile, titled(m.party_type)].filter(Boolean).join("  ·  ")}
            </Text>
            <Text style={styles.meta}>
              {m.module_label || "-"}  ·  {m.document_no || "-"}  ·  {m.template_name || "-"}
            </Text>
            <Text style={styles.message} numberOfLines={2}>{m.sent_content || "-"}</Text>
            <Text style={styles.meta}>Retries {m.retry_count}  ·  {m.sent_by || "-"}</Text>
          </Card>
        )}
      />

      {viewing ? (
        <Modal visible animationType="slide" onRequestClose={() => setViewing(null)}>
          <Screen edges={["top", "left", "right", "bottom"]}>
            <View style={styles.sheetHead}>
              <Text style={styles.sheetTitle}>WhatsApp Details</Text>
              <Pressable onPress={() => setViewing(null)} hitSlop={8}>
                <Text style={styles.sheetClose}>Close</Text>
              </Pressable>
            </View>
            <ScrollView style={{ flex: 1 }} contentContainerStyle={{ padding: spacing.md }}>
              <Card>
                <DetailRow label="Transaction ID" value={String(viewing.id)} />
                <DetailRow label="Date" value={viewing.created_at} />
                <DetailRow label="Party"
                  value={`${viewing.party_name || "-"}${viewing.party_type ? ` (${titled(viewing.party_type)})` : ""}`} />
                <DetailRow label="Mobile" value={viewing.mobile} />
                <DetailRow label="Module / Document"
                  value={`${viewing.module_label || "-"} / ${viewing.document_no || "-"}`} />
                <DetailRow label="Template" value={viewing.template_name || "-"} />
                <DetailRow label="Sent Message Details" value={viewing.sent_content || "-"} />
                <DetailRow label="Status" value={titled(viewing.status)} />
                {viewing.error_message ? <Text style={styles.error}>{viewing.error_message}</Text> : null}
                <DetailRow label="WhatsApp Message ID" value={viewing.wamid || "-"} />
                <DetailRow label="Status Check" value={statusCheck(viewing)} />
                <DetailRow label="Retry Count"
                  value={`${viewing.retry_count}${viewing.retry_of ? ` (retry of #${viewing.retry_of})` : ""}`} />
                <DetailRow label="Sent By" value={viewing.sent_by || "-"} />
              </Card>
              <Text style={styles.section}>Gateway Response</Text>
              <Card>
                <Text style={styles.meta} selectable>
                  {viewing.gateway_response ? JSON.stringify(viewing.gateway_response, null, 2) : "-"}
                </Text>
              </Card>
            </ScrollView>
            <View style={styles.actions}>
              {viewing.can_refresh ? (
                <Button title="Check delivery status" variant="ghost" loading={busy === "status"}
                  onPress={() => check(viewing)} />
              ) : null}
              {viewing.can_retry && data?.may_retry ? (
                <Button title="Retry send" loading={busy === "retry"} onPress={() => retry(viewing)} />
              ) : null}
            </View>
          </Screen>
        </Modal>
      ) : null}
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  content: { padding: spacing.md, paddingBottom: spacing.xxl },
  tiles: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs, marginBottom: spacing.sm },
  tile: {
    flexGrow: 1, flexBasis: "30%", alignItems: "center", paddingVertical: 2,
    borderWidth: 1, borderColor: colors.border, borderRadius: 8, backgroundColor: colors.surface,
  },
  tileLabel: { ...type.caption, color: colors.textMuted },
  tileValue: { ...type.title, color: colors.text },
  more: { gap: spacing.sm, marginTop: spacing.sm },
  searches: { marginTop: spacing.sm },
  card: { marginTop: spacing.sm, padding: spacing.md },
  cardHead: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", gap: spacing.sm },
  party: { ...type.title, color: colors.text, flexShrink: 1, textTransform: "capitalize" },
  meta: { ...type.caption, color: colors.textMuted, marginTop: 2 },
  message: { ...type.body, color: colors.text, marginTop: 2 },
  error: { ...type.caption, color: colors.danger },
  section: { ...type.label, color: colors.textMuted, textTransform: "uppercase", marginVertical: spacing.sm },
  sheetHead: {
    flexDirection: "row", alignItems: "center", justifyContent: "space-between",
    padding: spacing.md, borderBottomWidth: 1, borderBottomColor: colors.border,
  },
  sheetTitle: { ...type.h3, color: colors.text },
  sheetClose: { ...type.title, color: colors.tint },
  actions: { paddingHorizontal: spacing.md, paddingBottom: spacing.md, gap: spacing.sm },
}));
