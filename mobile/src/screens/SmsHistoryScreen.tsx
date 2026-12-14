import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import React, { useEffect, useLayoutEffect, useState } from "react";
import { FlatList, Modal, Pressable, RefreshControl, ScrollView, Text, View } from "react-native";

import { fetchHistory, retryMessage, SmsMessageRow } from "@/api/sms";
import { FilterCell, FilterGrid, FilterLinks } from "@/components/FilterGrid";
import { FormControl } from "@/components/form";
import { useHideOnScroll } from "@/components/HideOnScroll";
import {
  Badge, BadgeTone, Button, Card, DetailRow, EmptyOrError, Loading, Screen, SearchBar,
} from "@/components/ui";
import { ModuleStackParams } from "@/navigation/types";
import { queryClient } from "@/query/queryClient";
import { makeStyles, spacing, type } from "@/theme";
import { confirm, notify } from "@/ui/confirm";

type Props = NativeStackScreenProps<ModuleStackParams, "SmsHistory">;

/** The web page's badge colours, in the phone's tones. */
const TONE: Record<string, BadgeTone> = {
  accepted: "info", sent: "success", delivered: "success", failed: "danger", rejected: "danger",
  expired: "danger", invalid: "danger", mocked: "info", unknown: "warning",
};

const EMPTY = { from_date: "", to_date: "", module: "", template: "", status: "", mobile: "", q: "" };

/** The web shows the party type and status with a capital first letter. */
const titled = (text: string | null | undefined) =>
  text ? text.charAt(0).toUpperCase() + text.slice(1) : "";

const asOptions = (items: { id: string | number; name: string }[] | undefined) =>
  (items ?? []).map((o) => ({ value: String(o.id), label: o.name }));

/** The web's SMS History: today's figures, its filters, and the log with View and Retry. */
export function SmsHistoryScreen({ navigation }: Props) {
  const { scrollProps } = useHideOnScroll();
  const styles = useStyles();
  useLayoutEffect(() => navigation.setOptions({ title: "SMS History" }), [navigation]);

  const [filters, setFilters] = useState(EMPTY);
  // Typed boxes are sent once the typing pauses.
  const [sent, setSent] = useState(EMPTY);
  useEffect(() => {
    const timer = setTimeout(() => setSent(filters), 400);
    return () => clearTimeout(timer);
  }, [filters]);

  const [viewing, setViewing] = useState<SmsMessageRow | null>(null);
  const [retrying, setRetrying] = useState(false);

  const query = useQuery({
    queryKey: ["sms-history", sent],
    queryFn: () => fetchHistory(Object.fromEntries(Object.entries(sent).filter(([, v]) => v))),
    placeholderData: keepPreviousData,
  });
  const data = query.data;
  const set = (patch: Partial<typeof EMPTY>) => setFilters((was) => ({ ...was, ...patch }));
  // Dates and the search stay in view; the rest wait behind "More filters".
  const [more, setMore] = useState(false);
  const hidden = [filters.module, filters.template, filters.status, filters.mobile].filter(Boolean).length;
  const changed = Object.values(filters).some(Boolean);

  const retry = async (m: SmsMessageRow) => {
    if (!(await confirm({
      title: "Retry SMS",
      message: "Retry this SMS with the same message and mobile number?",
      confirmLabel: "Retry",
    }))) return;
    setRetrying(true);
    try {
      const res = await retryMessage(m.id);
      setViewing(null);
      notify(res.sent ? "Retried" : "Retry failed", res.sent ? `Status: ${res.status}` : res.error || res.status);
    } catch (e) {
      notify("Retry failed", (e as Error)?.message);
    } finally {
      setRetrying(false);
      queryClient.invalidateQueries({ queryKey: ["sms-history"] });
    }
  };

  const stats = data?.stats;
  const tiles: [string, string][] = [
    ["Today's SMS", String(stats?.today ?? 0)],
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
        <SearchBar value={filters.q} onChangeText={(q) => set({ q })} placeholder="Party / document / message / gateway ID" />
      </View>
      <FilterLinks open={more} onToggle={() => setMore((o) => !o)} set={hidden}
        onClear={changed ? () => setFilters(EMPTY) : undefined} />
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
            <EmptyOrError icon="💬" message="No SMS records" />
          )
        }
        renderItem={({ item: m }) => (
          <Card onPress={() => setViewing(m)} style={styles.card}>
            <View style={styles.cardHead}>
              <Text style={styles.party} numberOfLines={1}>{m.party_name || m.mobile}</Text>
              <Badge label={titled(m.status)} tone={TONE[m.status] ?? "neutral"} />
            </View>
            <Text style={styles.meta}>{m.created_at}  ·  {m.mobile}  ·  {titled(m.party_type)}</Text>
            <Text style={styles.meta}>
              {m.module_label}  ·  {m.document_no || "-"}  ·  {m.template_name || "-"}
            </Text>
            <Text style={styles.message} numberOfLines={2}>{m.message}</Text>
            <Text style={styles.meta}>
              Parts {m.sms_parts}{m.is_unicode ? " (U)" : ""}  ·  Retries {m.retry_count}  ·  {m.sent_by || "-"}
            </Text>
          </Card>
        )}
      />

      {viewing ? (
        <Modal visible animationType="slide" onRequestClose={() => setViewing(null)}>
          <Screen edges={["top", "left", "right", "bottom"]}>
            <View style={styles.sheetHead}>
              <Text style={styles.sheetTitle}>SMS Details</Text>
              <Pressable onPress={() => setViewing(null)} hitSlop={8}>
                <Text style={styles.sheetClose}>Close</Text>
              </Pressable>
            </View>
            <ScrollView style={{ flex: 1 }} contentContainerStyle={{ padding: spacing.md }}>
              <Card>
                <DetailRow label="Transaction ID" value={String(viewing.id)} />
                <DetailRow label="Date" value={viewing.created_at} />
                <DetailRow label="Party" value={`${viewing.party_name} (${titled(viewing.party_type)})`} />
                <DetailRow label="Mobile" value={viewing.mobile} />
                <DetailRow label="Module / Document" value={`${viewing.module_label} / ${viewing.document_no || "-"}`} />
                <DetailRow label="Template" value={viewing.template_name || "-"} />
                <DetailRow label="Characters / Parts"
                  value={`${viewing.char_count} chars, ${viewing.sms_parts} part(s), ${viewing.is_unicode ? "Unicode (UCS-2)" : "GSM"}`} />
                <DetailRow label="Status" value={titled(viewing.status)} />
                {viewing.error_message ? <Text style={styles.error}>{viewing.error_message}</Text> : null}
                <DetailRow label="Gateway Message ID" value={viewing.gateway_message_id || "-"} />
                <DetailRow label="Retry Count"
                  value={`${viewing.retry_count}${viewing.retry_of ? ` (retry of #${viewing.retry_of})` : ""}`} />
                <DetailRow label="Sent By" value={viewing.sent_by || "-"} />
                <DetailRow label="Delivery Time" value={viewing.delivery_time || "-"} />
              </Card>
              <Text style={styles.section}>Message</Text>
              <Card><Text style={styles.message} selectable>{viewing.message}</Text></Card>
              <Text style={styles.section}>Gateway Response</Text>
              <Card>
                <Text style={styles.meta} selectable>
                  {viewing.gateway_response ? JSON.stringify(viewing.gateway_response, null, 2) : "-"}
                </Text>
              </Card>
            </ScrollView>
            {viewing.can_retry && data?.may_retry ? (
              <View style={{ padding: spacing.md }}>
                <Button title="Retry send" loading={retrying} onPress={() => retry(viewing)} />
              </View>
            ) : null}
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
  card: { marginBottom: spacing.sm, padding: spacing.md },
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
}));
