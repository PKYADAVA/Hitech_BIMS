import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { useQuery } from "@tanstack/react-query";
import React, { useEffect, useLayoutEffect, useState } from "react";
import { FlatList, Modal, Pressable, RefreshControl, ScrollView, Text, View } from "react-native";

import {
  fetchTransactionDocuments,
  fetchTransactionOptions,
  sendTransactionDocument,
  SmsDocRow,
} from "@/api/sms";
import {
  checkContact,
  fetchWhatsappTransactionDocuments,
  fetchWhatsappTransactionOptions,
  sendWhatsappTransaction,
  WhatsappTransactionTemplate,
} from "@/api/whatsapp";
import { AppIcon } from "@/components/AppIcon";
import { FilterCell, FilterGrid, FilterLinks } from "@/components/FilterGrid";
import { FormControl } from "@/components/form";
import { useHideOnScroll } from "@/components/HideOnScroll";
import { Button, Card, EmptyOrError, Loading, Screen, SearchBar } from "@/components/ui";
import {
  Channel,
  inSendOrder,
  messageSegments,
  metricsLine,
  missingNames,
  missingParameters,
  parameterValues,
  QUICK_RANGES,
  quickRange,
  sentViaLines,
  templateFits,
  templateForRow,
} from "@/domain/sms";
import { ModuleStackParams } from "@/navigation/types";
import { queryClient } from "@/query/queryClient";
import { usePermissionsStore } from "@/store/permissionsStore";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";
import { confirm, notify } from "@/ui/confirm";
import { formatDate, formatMoney } from "@/utils/format";

type Props = NativeStackScreenProps<ModuleStackParams, "SmsTransaction">;

const rowKey = (r: SmsDocRow) => `${r.module}:${r.doc_id}`;
const asOptions = (items: { id: string | number; name: string }[]) =>
  items.map((o) => ({ value: String(o.id), label: o.name }));

/** The message a document would get, with the gaps marked. */
function Message({ body, context }: { body: string; context: Record<string, string> }) {
  const styles = useStyles();
  const gone = missingNames(body, context);
  const segments = messageSegments(body, context);
  return (
    <>
      {gone.length ? <Text style={styles.missing}>✕ missing {gone.join(", ")}</Text> : null}
      <Text style={styles.message}>
        {segments.map((s, i) => (
          <Text key={i} style={s.missing ? styles.missing : undefined}>{s.text}</Text>
        ))}
      </Text>
      <Text style={styles.meta}>{metricsLine(segments.map((s) => s.text).join(""))}</Text>
    </>
  );
}

/**
 * What a WhatsApp template would carry for one document: the approved template's
 * name and the fields going into it. The wording itself lives with WhatsApp.
 */
function Parameters({ template, context, numbered }: {
  template: WhatsappTransactionTemplate; context: Record<string, string>; numbered?: boolean;
}) {
  const styles = useStyles();
  const values = parameterValues(template.parameter_map, context);
  const gone = missingParameters(values);
  return (
    <>
      <Text style={styles.message}>Template: {template.template_name}</Text>
      {gone.length ? <Text style={styles.missing}>✕ missing {gone.join(", ")}</Text> : null}
      {values.length === 0 ? <Text style={styles.meta}>No parameters.</Text> : null}
      {values.map((v, i) => (
        <Text key={`${v.name}-${i}`} style={styles.message}>
          <Text style={styles.paramName}>{numbered ? `{{${i + 1}}} ` : ""}{v.name}: </Text>
          <Text style={v.value ? undefined : styles.missing}>{v.value || "✕"}</Text>
        </Text>
      ))}
    </>
  );
}

type AnyTemplate = {
  id: number; name: string; module: string; module_display: string; transaction: string;
  body?: string; template_name?: string; parameter_map?: string[];
};

/**
 * The web's Transaction Messaging page: one filter bar and list, a switch for
 * SMS or WhatsApp, the same rows with what has already gone out and what each
 * would receive, and Preview and Send for the ticked ones.
 */
export function SmsTransactionScreen({ navigation }: Props) {
  const { scrollProps } = useHideOnScroll();
  const { colors } = useTheme();
  const styles = useStyles();
  useLayoutEffect(() => navigation.setOptions({ title: "Transaction Messaging" }), [navigation]);

  const canTab = usePermissionsStore((s) => s.canTab);
  const channels: Channel[] = [
    ...(canTab("sms_transaction") ? ["sms" as const] : []),
    ...(canTab("whatsapp_transaction") ? ["whatsapp" as const] : []),
  ];
  const [wanted, setWanted] = useState<Channel>("sms");
  const channel: Channel = channels.includes(wanted) ? wanted : channels[0] ?? "sms";
  const channelName = channel === "sms" ? "SMS" : "WhatsApp";
  const open = channels.includes(channel);

  const [dates, setDates] = useState(() => quickRange("7"));
  const [moduleKey, setModuleKey] = useState("");
  const [partyType, setPartyType] = useState("");
  const [partyId, setPartyId] = useState("");
  const [location, setLocation] = useState("");
  const [templateId, setTemplateId] = useState("");
  const [search, setSearch] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [previewing, setPreviewing] = useState<SmsDocRow[] | null>(null);
  // Set while WhatsApp numbers are looked up, so Send cannot be started twice.
  const [checking, setChecking] = useState(false);
  const [progress, setProgress] = useState<
    { current: number; total: number; partyName: string; ok: number; failed: number; skipped: number } | null
  >(null);

  const smsQ = useQuery({
    queryKey: ["sms-txn-options"], queryFn: fetchTransactionOptions,
    enabled: channels.includes("sms"),
  });
  const waQ = useQuery({
    queryKey: ["wa-txn-options"], queryFn: fetchWhatsappTransactionOptions,
    enabled: channels.includes("whatsapp"),
  });
  const optionsQ = channel === "sms" ? smsQ : waQ;
  const options = optionsQ.data;
  const sources = options?.sources ?? [];
  const source = sources.find((s) => s.key === moduleKey);
  // Party ids repeat across the party tables, so a name can only be picked
  // once a Module says which table it comes from.
  const partyGroup = options?.party_types.find((p) => p.key === source?.party_type);
  const locationSupported = !source || source.has_location;

  const params = {
    module: moduleKey || undefined,
    party: moduleKey && partyId ? partyId : undefined,
    location: locationSupported && location ? location : undefined,
    from_date: dates.from || undefined,
    to_date: dates.to || undefined,
  };
  const docsQ = useQuery({
    queryKey: ["transaction-documents", channel, params],
    queryFn: () => channel === "sms"
      ? fetchTransactionDocuments(params)
      : fetchWhatsappTransactionDocuments(params),
    enabled: open,
  });
  // New documents: a tick made on the old list means nothing on this one.
  useEffect(() => setPicked(new Set()), [docsQ.data]);

  const templates: AnyTemplate[] = options?.templates ?? [];
  const offered = templates.filter((t) => templateFits(t, source));
  const template = offered.find((t) => String(t.id) === templateId);

  const needle = search.trim().toLowerCase();
  const rows = (docsQ.data?.rows ?? []).filter((r) => {
    if (partyType && r.party_type !== partyType) return false;
    if (template && !templateFits(template, sources.find((s) => s.key === r.module))) return false;
    return !needle
      || [r.party_name, r.mobile, r.doc_no].some((v) => String(v).toLowerCase().includes(needle));
  });
  const selectable = rows.filter((r) => !!r.mobile);
  const selected = selectable.filter((r) => picked.has(rowKey(r)));
  const allSelected = selectable.length > 0 && selected.length === selectable.length;

  const toggle = (r: SmsDocRow) => {
    if (!r.mobile) return;
    setPicked((was) => {
      const next = new Set(was);
      if (!next.delete(rowKey(r))) next.add(rowKey(r));
      return next;
    });
  };
  const toggleAll = () =>
    setPicked((was) => {
      const next = new Set(was);
      for (const r of selectable) {
        if (allSelected) next.delete(rowKey(r));
        else next.add(rowKey(r));
      }
      return next;
    });

  // As on the web, the chosen template's place carries across: the other
  // channel's template for the same module and transaction, when it has one.
  const switchTo = (next: Channel) => {
    if (next === channel) return;
    const there: AnyTemplate[] = (next === "sms" ? smsQ : waQ).data?.templates ?? [];
    const same = template && there.find(
      (t) => t.module === template.module && t.transaction === template.transaction);
    setTemplateId(same ? String(same.id) : "");
    setPicked(new Set());
    setWanted(next);
  };

  const clear = () => {
    setDates(quickRange("7"));
    setModuleKey("");
    setPartyType("");
    setPartyId("");
    setLocation("");
    setTemplateId("");
    setSearch("");
  };
  // Dates, Template and the search stay in view; the rest wait behind "More filters".
  const [more, setMore] = useState(false);
  const hidden = [moduleKey, partyType, partyGroup ? partyId : "", locationSupported ? location : ""]
    .filter(Boolean).length;
  const week = quickRange("7");
  const changed = !!(moduleKey || partyType || partyId || location || templateId || search)
    || dates.from !== week.from || dates.to !== week.to;

  const chosen = (): SmsDocRow[] | null => {
    if (!template) {
      notify("Choose a template", "Select a template first.");
      return null;
    }
    if (selected.length === 0) {
      notify("Nothing selected", "Select at least one record.");
      return null;
    }
    return inSendOrder(selected);
  };

  const send = async () => {
    let targets = chosen();
    if (!targets || !template) return;
    const sentThis = (r: SmsDocRow) => r.sent_history.some((h) => h.template_id === template.id);

    const already = targets.filter(sentThis);
    if (already.length) {
      const names = already.slice(0, 5).map((r) => r.doc_no).join(", ");
      const again = await confirm({
        title: "Already sent",
        message: `${already.length} of the selected document(s) already received this template successfully (${names}${
          already.length > 5 ? ", …" : ""
        }).`,
        confirmLabel: "Send Again",
        cancelLabel: "Skip Them",
      });
      if (!again) {
        targets = targets.filter((r) => !sentThis(r));
        if (targets.length === 0) {
          notify("Nothing to send", `All selected documents already received this ${channelName}.`);
          return;
        }
      }
    }
    if (channel === "whatsapp") {
      // A hint only: WhatsApp cannot be asked whether a number uses it.
      setChecking(true);
      const known = await Promise.all(
        targets.map((r) => checkContact(r.mobile).catch(() => null)));
      setChecking(false);
      const unknown = targets.filter((_, i) => known[i] === false);
      if (unknown.length) {
        const names = unknown.slice(0, 5).map((r) => r.party_name).join(", ");
        if (!(await confirm({
          title: "Unverified numbers",
          message: `${unknown.length} of the selected number(s) have no prior record with the WhatsApp provider (${names}${
            unknown.length > 5 ? ", …" : ""
          }). This isn't a guarantee they lack WhatsApp — just unverified.`,
          confirmLabel: "Send anyway",
          cancelLabel: "Go back",
        }))) return;
      }
    }
    if (!(await confirm({
      title: `Send ${channelName}`,
      message: `Send "${template.name}" to ${targets.length} recipient(s)?`,
      confirmLabel: "Send",
    }))) return;

    let ok = 0, failed = 0, skipped = 0;
    const deliver = channel === "sms" ? sendTransactionDocument : sendWhatsappTransaction;
    try {
      for (let i = 0; i < targets.length; i++) {
        const r = targets[i];
        setProgress({ current: i + 1, total: targets.length, partyName: r.party_name, ok, failed, skipped });
        const body = { module: r.module, doc_id: r.doc_id, template_id: template.id };
        try {
          let res = await deliver(body);
          if (res.duplicate) {
            const again = await confirm({
              title: "Already sent",
              message: `${r.party_name} (${r.doc_no}): ${res.error || `This ${channelName} was already sent recently.`}`,
              confirmLabel: "Send Again",
              cancelLabel: "Skip",
            });
            if (!again) {
              skipped++;
              continue;
            }
            res = await deliver({ ...body, force: true });
          }
          if (res.sent) ok++;
          else failed++;
        } catch {
          failed++;
        }
      }
    } finally {
      setProgress(null);
      setPicked(new Set());
      docsQ.refetch();
      queryClient.invalidateQueries({ queryKey: [channel === "sms" ? "sms-history" : "wa-history"] });
      queryClient.invalidateQueries({ queryKey: ["stats-overview"] });
    }
    const parts = [`Sent: ${ok}`];
    if (failed) parts.push(`Failed: ${failed}`);
    if (skipped) parts.push(`Skipped: ${skipped}`);
    notify(failed ? "Some messages failed" : "Done", parts.join("  ·  "));
  };

  const header = (
    <View>
      {channels.length > 1 ? (
        <View style={styles.channels}>
          {channels.map((c) => {
            const on = c === channel;
            return (
              <Pressable key={c} style={[styles.channel, on && styles.chipOn]} onPress={() => switchTo(c)}
                accessibilityRole="tab" accessibilityState={{ selected: on }}>
                <AppIcon name={c === "sms" ? "message-text" : "whatsapp"} size={16}
                  color={on ? "#fff" : colors.textMuted} />
                <Text style={[styles.channelText, on && styles.chipTextOn]}>
                  {c === "sms" ? "SMS" : "WhatsApp"}
                </Text>
              </Pressable>
            );
          })}
        </View>
      ) : null}
      <FilterGrid>
        <FilterCell>
          <FormControl field={{ name: "from", label: "From Date", type: "date", filter: true }}
            value={dates.from} onChange={(from) => setDates((was) => ({ ...was, from }))} />
        </FilterCell>
        <FilterCell>
          <FormControl field={{ name: "to", label: "To Date", type: "date", filter: true }}
            value={dates.to} onChange={(to) => setDates((was) => ({ ...was, to }))} />
        </FilterCell>
      </FilterGrid>

      <View style={styles.chips}>
        {QUICK_RANGES.map((q) => {
          const range = quickRange(q.key);
          const on = range.from === dates.from && range.to === dates.to;
          return (
            <Pressable key={q.key} style={[styles.chip, on && styles.chipOn]} onPress={() => setDates(range)}>
              <Text style={[styles.chipText, on && styles.chipTextOn]}>{q.label}</Text>
            </Pressable>
          );
        })}
      </View>

      {more ? (
        <View style={styles.more}>
          <FilterGrid>
            <FilterCell>
              <FormControl
                field={{ name: "module", label: "Module", type: "select", filter: true, clearLabel: "All",
                  options: sources.map((s) => ({ value: s.key, label: s.label })) }}
                value={moduleKey}
                onChange={(v) => { setModuleKey(v); setPartyId(""); }} />
            </FilterCell>
            <FilterCell>
              <FormControl
                field={{ name: "party_type", label: "Party Type", type: "select", filter: true, clearLabel: "All",
                  options: (options?.party_types ?? []).map((p) => ({ value: p.key, label: p.label })) }}
                value={partyType} onChange={setPartyType} />
            </FilterCell>
            <FilterCell>
              <FormControl
                field={{ name: "party", label: partyGroup?.label ?? "Party Name", type: "select", filter: true,
                  clearLabel: "-All-", disabled: !partyGroup, placeholder: partyGroup ? "-All-" : "Pick a Module",
                  options: asOptions(partyGroup?.options ?? []) }}
                value={partyGroup ? partyId : ""} onChange={setPartyId} />
            </FilterCell>
            <FilterCell>
              <FormControl
                field={{ name: "location", label: "Branch / Location", type: "select", filter: true,
                  clearLabel: "-All-", disabled: !locationSupported,
                  placeholder: locationSupported ? "-All-" : "No branch",
                  options: (options?.locations ?? []).flatMap((g) =>
                    g.options.map((o) => ({ value: String(o.id), label: `${o.name} — ${g.label}` }))) }}
                value={locationSupported ? location : ""} onChange={setLocation} />
            </FilterCell>
          </FilterGrid>
        </View>
      ) : null}
      <FormControl
        field={{ name: "template", label: "Template *", type: "select", filter: true, clearLabel: "All",
          options: offered.map((t) => ({ value: String(t.id), label: `${t.name} (${t.module_display})` })) }}
        value={template ? templateId : ""} onChange={setTemplateId} />
      <FilterLinks open={more} onToggle={() => setMore((o) => !o)} set={hidden}
        onClear={changed ? clear : undefined} />

      <SearchBar value={search} onChangeText={setSearch} placeholder="Search name, mobile, document" />
      <View style={styles.listHead}>
        <Text style={styles.listTitle}>Documents ({rows.length})</Text>
        {selectable.length > 0 ? (
          <Pressable style={styles.selectAll} onPress={toggleAll} hitSlop={8}>
            <AppIcon name={allSelected ? "checkbox-marked" : "checkbox-blank-outline"} size={20}
              color={allSelected ? colors.tint : colors.textFaint} />
            <Text style={styles.selectAllText}>Select All</Text>
          </Pressable>
        ) : null}
      </View>
    </View>
  );

  if (!open) {
    return <EmptyOrError icon="🔒" message="You do not have access to SMS or WhatsApp sending." />;
  }

  return (
    <Screen edges={["left", "right"]}>
      <FlatList
        {...scrollProps}
        data={rows}
        keyExtractor={rowKey}
        style={styles.screen}
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
        refreshControl={<RefreshControl refreshing={docsQ.isRefetching} onRefresh={() => docsQ.refetch()} />}
        ListHeaderComponent={header}
        ListEmptyComponent={
          optionsQ.isError || docsQ.isError ? (
            <EmptyOrError icon="⚠️"
              message={((optionsQ.error ?? docsQ.error) as Error)?.message ?? "Could not load documents."}
              onRetry={() => { optionsQ.refetch(); docsQ.refetch(); }} />
          ) : docsQ.isLoading ? (
            <Loading label="Loading documents…" />
          ) : (
            <EmptyOrError icon="💬" message="No documents match the filters" />
          )
        }
        renderItem={({ item: r }) => {
          const scope = sources.find((s) => s.key === r.module);
          const shown = templateForRow(templates, scope, template);
          const context = { ...(options?.generics ?? {}), ...r.context };
          const ticked = !!r.mobile && picked.has(rowKey(r));
          return (
            <Card onPress={() => toggle(r)} style={styles.docCard}>
              <View style={styles.docRow}>
                <AppIcon
                  name={!r.mobile ? "checkbox-blank-off-outline"
                    : ticked ? "checkbox-marked" : "checkbox-blank-outline"}
                  size={22}
                  color={ticked ? colors.tint : colors.textFaint} />
                <View style={{ flex: 1 }}>
                  <Text style={styles.docParty}>{r.party_name}</Text>
                  <Text style={styles.meta}>
                    {formatDate(r.date)}  ·  {r.doc_no}
                    {r.amount ? `  ·  ${formatMoney(r.amount)}` : ""}
                  </Text>
                  <Text style={styles.docModule}>{scope?.label ?? r.module} · {r.party_type}</Text>
                  <Text style={r.mobile ? styles.meta : styles.missing}>{r.mobile || "Mobile missing"}</Text>
                  {sentViaLines(r.sent_history, r.other_history ?? [], template ? templateId : "",
                    !!docsQ.data?.other_visible, channel).map((line) => (
                    <Text key={line} style={styles.sentVia}>{line}</Text>
                  ))}
                  <View style={styles.previewBox}>
                    {!shown ? <Text style={styles.meta}>Select a template</Text>
                      : channel === "sms" ? <Message body={shown.body ?? ""} context={context} />
                      : <Parameters template={shown as WhatsappTransactionTemplate} context={context} />}
                  </View>
                </View>
              </View>
            </Card>
          );
        }}
      />

      <View style={styles.bottomBar}>
        {progress ? (
          <View style={{ flex: 1 }}>
            <Text style={styles.message} numberOfLines={1}>
              Sending {progress.current} of {progress.total} — {progress.partyName}
            </Text>
            <Text style={styles.meta}>
              OK {progress.ok}  ·  Failed {progress.failed}  ·  Skipped {progress.skipped}
            </Text>
          </View>
        ) : (
          <>
            <Text style={styles.bottomCount}>{selected.length} selected</Text>
            <View style={styles.bottomActions}>
              <Pressable style={styles.outlineBtn} onPress={() => { const t = chosen(); if (t) setPreviewing(t); }}>
                <AppIcon name="eye-outline" size={18} color={colors.tint} />
                <Text style={styles.outlineText}>Preview</Text>
              </Pressable>
              {options?.may_send ? (
                <Pressable style={styles.sendBtn} onPress={send} disabled={checking}>
                  <Text style={styles.sendText}>{checking ? "Checking…" : `Send ${channelName}`}</Text>
                </Pressable>
              ) : null}
            </View>
          </>
        )}
      </View>

      {previewing && template ? (
        <Modal visible animationType="slide" onRequestClose={() => setPreviewing(null)}>
          <Screen edges={["top", "left", "right", "bottom"]}>
            <View style={styles.sheetHead}>
              <Text style={styles.sheetTitle}>Preview</Text>
              <Pressable onPress={() => setPreviewing(null)} hitSlop={8}>
                <Text style={styles.sheetClose}>Close</Text>
              </Pressable>
            </View>
            <ScrollView style={{ flex: 1 }} contentContainerStyle={{ padding: spacing.md }}>
              {previewing.map((r) => (
                <Card key={rowKey(r)} style={styles.docCard}>
                  <Text style={styles.docParty}>{r.party_name} — {r.mobile}</Text>
                  <Text style={styles.meta}>{r.doc_no}</Text>
                  {channel === "sms"
                    ? <Message body={template.body ?? ""} context={{ ...(options?.generics ?? {}), ...r.context }} />
                    : <Parameters numbered template={template as WhatsappTransactionTemplate}
                        context={{ ...(options?.generics ?? {}), ...r.context }} />}
                </Card>
              ))}
            </ScrollView>
            {options?.may_send ? (
              <View style={{ padding: spacing.md }}>
                <Button title="Send" onPress={() => { setPreviewing(null); send(); }} />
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
  content: { padding: spacing.md },

  channels: { flexDirection: "row", gap: spacing.xs, marginBottom: spacing.sm },
  channel: {
    flex: 1, flexDirection: "row", alignItems: "center", justifyContent: "center", gap: spacing.xs,
    paddingVertical: spacing.sm, borderRadius: radius.md,
    borderWidth: 1, borderColor: colors.border, backgroundColor: colors.surface,
  },
  channelText: { ...type.title, color: colors.text },
  paramName: { color: colors.textMuted },

  chips: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs, marginVertical: spacing.sm },
  more: { marginBottom: spacing.sm },
  chip: {
    paddingHorizontal: spacing.md, paddingVertical: 6, borderRadius: radius.md,
    borderWidth: 1, borderColor: colors.border, backgroundColor: colors.surface,
  },
  chipOn: { backgroundColor: colors.tint, borderColor: colors.tint },
  chipText: { ...type.caption, color: colors.text },
  chipTextOn: { color: "#fff" },

  listHead: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", marginVertical: spacing.sm },
  listTitle: { ...type.label, color: colors.textMuted, textTransform: "uppercase" },
  selectAll: { flexDirection: "row", alignItems: "center", gap: spacing.xs },
  selectAllText: { ...type.label, color: colors.text },

  docCard: { marginBottom: spacing.sm, padding: spacing.md },
  docRow: { flexDirection: "row", gap: spacing.sm, alignItems: "flex-start" },
  docParty: { ...type.title, color: colors.text },
  docModule: { ...type.caption, color: colors.textFaint, textTransform: "capitalize" },
  meta: { ...type.caption, color: colors.textMuted, marginTop: 2 },
  sentVia: { ...type.caption, color: colors.textMuted },
  missing: { ...type.caption, color: colors.danger },
  previewBox: { marginTop: spacing.xs, paddingTop: spacing.xs, borderTopWidth: 1, borderTopColor: colors.border },
  message: { ...type.caption, color: colors.text, lineHeight: 18 },

  bottomBar: {
    flexDirection: "row", alignItems: "center", justifyContent: "space-between",
    paddingHorizontal: spacing.lg, paddingVertical: spacing.sm,
    borderTopWidth: 1, borderTopColor: colors.border, backgroundColor: colors.surface,
  },
  bottomCount: { ...type.title, color: colors.text },
  bottomActions: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  outlineBtn: {
    flexDirection: "row", alignItems: "center", gap: spacing.xs,
    paddingHorizontal: spacing.md, paddingVertical: spacing.sm,
    borderRadius: radius.md, borderWidth: 1, borderColor: colors.border,
  },
  outlineText: { ...type.title, color: colors.tint },
  sendBtn: {
    backgroundColor: colors.tint, paddingHorizontal: spacing.lg,
    paddingVertical: spacing.sm, borderRadius: radius.md,
  },
  sendText: { ...type.title, color: "#fff" },

  sheetHead: {
    flexDirection: "row", alignItems: "center", justifyContent: "space-between",
    padding: spacing.md, borderBottomWidth: 1, borderBottomColor: colors.border,
  },
  sheetTitle: { ...type.h3, color: colors.text },
  sheetClose: { ...type.title, color: colors.tint },
}));
