import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useCallback, useEffect, useLayoutEffect, useState } from "react";
import { ActivityIndicator, Pressable, ScrollView, Text, View } from "react-native";

import { Button } from "@/components/ui";
import { fetchWhatsappDocument, sendWhatsapp, WhatsappDocument } from "@/api/whatsapp";
import { AppIcon } from "@/components/AppIcon";
import { ModuleStackParams } from "@/navigation/types";
import { queryClient } from "@/query/queryClient";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";
import { confirm, notify } from "@/ui/confirm";
import { emptyFields, previewText } from "@/utils/whatsappPreview";

type Props = NativeStackScreenProps<ModuleStackParams, "SendWhatsapp">;

const SENT = /^(sent|delivered|read|mocked)$/;

/**
 * Send one document's WhatsApp message, with what the web dialog shows before
 * it goes: who it is for, which approved template, what will be filled in and
 * what has already been sent about this document.
 */
export function SendWhatsappScreen({ navigation, route }: Props) {
  const styles = useStyles();
  const { colors } = useTheme();
  const { module, row } = route.params;
  const docId = row.id as number;

  const [data, setData] = useState<WhatsappDocument | null>(null);
  const [templateId, setTemplateId] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);

  useLayoutEffect(() => {
    navigation.setOptions({ title: "Send WhatsApp" });
  }, [navigation]);

  const load = useCallback(async () => {
    try {
      const answer = await fetchWhatsappDocument(module, docId);
      setData(answer);
      setTemplateId((kept) => kept ?? answer.templates[0]?.id ?? null);
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }, [module, docId]);

  useEffect(() => { load(); }, [load]);

  const template = data?.templates.find((t) => t.id === templateId) ?? null;
  const blanks = template ? emptyFields(template) : [];
  const canSend = !!(data?.mobile_ok && template) && !sending;

  const send = async () => {
    if (!data || !template) return;
    if (blanks.length && !(await confirm({
      title: "Empty fields",
      message: `These fields are empty: ${blanks.join(", ")}. WhatsApp usually refuses a message `
        + "with a blank field.",
      confirmLabel: "Send anyway",
    }))) return;
    const before = data.history.some(
      (h) => h.template_name === template.template_name && SENT.test(h.status));
    if (before && !(await confirm({
      title: "Already sent",
      message: `This document has already been sent with "${template.name}". Send it again?`,
      confirmLabel: "Send again",
    }))) return;

    setSending(true);
    try {
      let result = await sendWhatsapp(module, docId, template.id, before);
      if (result.duplicate && (await confirm({
        title: "Sent a moment ago", message: result.error, confirmLabel: "Send again",
      }))) {
        result = await sendWhatsapp(module, docId, template.id, true);
      }
      if (result.success) {
        queryClient.invalidateQueries({ queryKey: ["resource"] });
        notify(result.status === "mocked" ? "Recorded (test mode, nothing was sent)" : "WhatsApp sent",
               `${data.document.party_name} · ${data.mobile}`);
      } else if (!result.duplicate) {
        notify("Not sent", result.error || "WhatsApp did not accept the message.");
      }
      await load();
    } catch (e) {
      notify("Not sent", (e as Error).message);
    } finally {
      setSending(false);
    }
  };

  if (!data) {
    return (
      <View style={styles.center}>
        {error ? (
          <>
            <Text style={styles.warning}>{error}</Text>
            <Pressable style={styles.retry} onPress={load} accessibilityRole="button">
              <Text style={styles.retryText}>Try again</Text>
            </Pressable>
          </>
        ) : <ActivityIndicator color={colors.tint} />}
      </View>
    );
  }

  const { document } = data;
  const preview = template ? previewText(template) : "";

  return (
    <View style={styles.screen}>
      <ScrollView contentContainerStyle={styles.content}>
        <View style={styles.card}>
          <Text style={styles.name}>{document.party_name}</Text>
          <Text style={data.mobile_ok ? styles.muted : styles.warning}>
            {!data.mobile
              ? "No mobile number on this customer. Add one on the customer record first."
              : data.mobile_ok ? data.mobile : `${data.mobile} is not a valid mobile number`}
          </Text>
          <Text style={styles.muted}>
            {[document.doc_no, document.date, document.amount].filter(Boolean).join("  ·  ")}
          </Text>
        </View>

        {data.templates.length === 0 ? (
          <Text style={styles.warning}>
            No active WhatsApp template is set up for this document. Add one on the website under
            Messaging, WhatsApp Templates.
          </Text>
        ) : (
          <>
            <Text style={styles.heading}>TEMPLATE</Text>
            <View style={styles.choices}>
              {data.templates.map((t) => (
                <Pressable key={t.id} onPress={() => setTemplateId(t.id)}
                           style={[styles.choice, t.id === templateId && styles.choiceOn]}
                           accessibilityRole="radio"
                           accessibilityState={{ checked: t.id === templateId }}>
                  <AppIcon name={t.id === templateId ? "radiobox-marked" : "radiobox-blank"} size={18}
                           color={t.id === templateId ? colors.tint : colors.textFaint} />
                  <Text style={styles.choiceText}>{t.name}</Text>
                </Pressable>
              ))}
            </View>
          </>
        )}

        {preview ? (
          <View style={styles.bubble}>
            <Text style={styles.bubbleText}>{preview}</Text>
          </View>
        ) : template?.params.length ? (
          <View style={styles.card}>
            <Text style={styles.heading}>VALUES GOING INTO THE MESSAGE</Text>
            <View style={styles.fields}>
              {template.params.map((p, i) => (
                <View key={`${p.name}-${i}`} style={styles.field}>
                  <Text style={styles.fieldLabel}>{p.name}</Text>
                  <Text style={p.value ? styles.fieldValue : styles.warning}>{p.value || "empty"}</Text>
                </View>
              ))}
            </View>
          </View>
        ) : null}

        {blanks.length ? (
          <Text style={styles.warning}>Empty: {blanks.join(", ")}.</Text>
        ) : null}

        {data.history.length ? (
          <View style={styles.card}>
            <Text style={styles.heading}>ALREADY SENT OR TRIED</Text>
            {data.history.map((h, i) => (
              <View key={i} style={styles.history}>
                <AppIcon name={SENT.test(h.status) ? "check" : "close"} size={15}
                         color={SENT.test(h.status) ? colors.tint : colors.danger} />
                <Text style={styles.historyText}>
                  {[h.sent_at, h.template_name, h.status, h.sent_by].filter(Boolean).join("  ·  ")}
                </Text>
              </View>
            ))}
          </View>
        ) : null}
      </ScrollView>

      <View style={styles.footer}>
        <Pressable style={[styles.send, !canSend && styles.sendOff]} disabled={!canSend} onPress={send}
                   accessibilityRole="button" accessibilityState={{ disabled: !canSend }}>
          {sending ? <ActivityIndicator color="#fff" /> : (
            <>
              <AppIcon name="whatsapp" size={20} color="#fff" />
              <Text style={styles.sendText}>Send</Text>
            </>
          )}
        </Pressable>
        <Button title="Cancel" variant="ghost" onPress={() => navigation.goBack()} />
      </View>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  center: { flex: 1, alignItems: "center", justifyContent: "center", padding: spacing.lg, gap: spacing.md },
  content: { padding: spacing.md, gap: spacing.md },
  card: {
    backgroundColor: colors.surface, borderRadius: radius.lg, borderWidth: 1,
    borderColor: colors.border, padding: spacing.md, gap: spacing.xs,
  },
  name: { ...type.h3, color: colors.text },
  muted: { ...type.caption, color: colors.textMuted },
  warning: { ...type.label, color: colors.danger },
  heading: { ...type.caption, fontWeight: "700", color: colors.textFaint },
  choices: { gap: spacing.sm },
  choice: {
    flexDirection: "row", alignItems: "center", gap: spacing.sm, backgroundColor: colors.surface,
    borderWidth: 1, borderColor: colors.border, borderRadius: radius.md, padding: spacing.md,
  },
  choiceOn: { borderColor: colors.tint },
  choiceText: { ...type.label, color: colors.text, flex: 1 },
  bubble: { backgroundColor: "#dcf8c6", borderRadius: radius.lg, padding: spacing.md },
  bubbleText: { ...type.body, color: "#1f2d23" },
  fields: { flexDirection: "row", flexWrap: "wrap", justifyContent: "space-between", rowGap: spacing.sm },
  field: { width: "48%" },
  fieldLabel: { ...type.caption, fontSize: 11, lineHeight: 14, color: colors.textMuted },
  fieldValue: { ...type.label, color: colors.text },
  history: { flexDirection: "row", alignItems: "flex-start", gap: spacing.xs },
  historyText: { ...type.caption, color: colors.textMuted, flex: 1 },
  footer: { padding: spacing.md, gap: spacing.sm, borderTopWidth: 1, borderTopColor: colors.border },
  // WhatsApp's own green, so the button is recognised for what it does.
  send: {
    flexDirection: "row", alignItems: "center", justifyContent: "center", gap: spacing.sm,
    height: 50, borderRadius: radius.md, backgroundColor: "#1fa855",
  },
  sendOff: { opacity: 0.5 },
  sendText: { ...type.title, color: "#fff", fontWeight: "800" },
  retry: { borderWidth: 1, borderColor: colors.border, borderRadius: radius.md, padding: spacing.md },
  retryText: { ...type.label, color: colors.tint },
}));
