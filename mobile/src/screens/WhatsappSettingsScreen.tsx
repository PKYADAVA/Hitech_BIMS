import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { useQuery } from "@tanstack/react-query";
import React, { useEffect, useLayoutEffect, useState } from "react";
import { Switch, Text, View } from "react-native";

import { fetchWhatsappSettings, saveWhatsappSettings, sendTestWhatsapp } from "@/api/whatsapp";
import { FormControl } from "@/components/form";
import { KeyboardAwareScrollView } from "@/components/KeyboardAwareScrollView";
import { Button, Card, DetailRow, EmptyOrError, Field, Loading } from "@/components/ui";
import { ContactHint } from "@/components/ContactHint";
import { ModuleStackParams } from "@/navigation/types";
import { queryClient } from "@/query/queryClient";
import { makeStyles, spacing, type, useTheme } from "@/theme";
import { confirm, notify } from "@/ui/confirm";

type Props = NativeStackScreenProps<ModuleStackParams, "WhatsappSettings">;

const BLANK = { enabled: false, mock: true, api_key: "", clear_api_key: false };

/** The web's WhatsApp Settings page: the gateway form, what is in force, and Send Test Template. */
export function WhatsappSettingsScreen({ navigation }: Props) {
  const styles = useStyles();
  const { colors } = useTheme();
  useLayoutEffect(() => navigation.setOptions({ title: "WhatsApp Settings" }), [navigation]);

  const query = useQuery({ queryKey: ["wa-settings-page"], queryFn: fetchWhatsappSettings });
  const state = query.data;

  const [form, setForm] = useState(BLANK);
  const [saving, setSaving] = useState(false);
  const [mobile, setMobile] = useState("");
  const [templateId, setTemplateId] = useState("");
  const [params, setParams] = useState<Record<string, string>>({});
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const set = (patch: Partial<typeof BLANK>) => setForm((was) => ({ ...was, ...patch }));

  useEffect(() => {
    if (state) setForm({ enabled: state.enabled, mock: state.mock, api_key: "", clear_api_key: false });
  }, [state]);

  if (query.isError) {
    return <EmptyOrError icon="⚠️" message={(query.error as Error)?.message ?? "Could not load the settings."}
      onRetry={() => query.refetch()} />;
  }
  if (!state) return <Loading label="Loading settings…" />;
  const locked = !state.can_edit;
  const now = state.effective;
  const template = state.templates.find((t) => String(t.id) === templateId);
  const names = template ? [...new Set(template.parameter_map)] : [];

  const save = async () => {
    if (form.enabled && !form.mock && !(await confirm({
      title: "LIVE mode",
      message: "Every send will hit the real gateway and may count against your WhatsApp conversation quota. Continue?",
      confirmLabel: "Continue",
    }))) return;
    setSaving(true);
    try {
      await saveWhatsappSettings(form);
      notify("WhatsApp settings saved", "Active immediately.");
      queryClient.invalidateQueries({ queryKey: ["wa-settings-page"] });
    } catch (e) {
      notify("Could not save", (e as Error)?.message);
    } finally {
      setSaving(false);
    }
  };

  const clearKey = async () => {
    if (await confirm({
      title: "Clear saved key",
      message: "Clear the API key saved here and fall back to the .env key?",
      confirmLabel: "Clear",
    })) set({ clear_api_key: true, api_key: "" });
  };

  const test = async () => {
    const to = mobile.trim();
    if (!/^\+?\d{10,15}$/.test(to)) {
      notify("Mobile number", "Enter a valid mobile number first.");
      return;
    }
    if (!template) {
      notify("Template", "Select a template first.");
      return;
    }
    setTesting(true);
    setResult(null);
    try {
      const res = await sendTestWhatsapp({ mobile: to, template_id: template.id, parameters: params });
      setResult({ ok: res.success, text: [res.status, res.message_id, res.error].filter(Boolean).join("  ·  ") });
      queryClient.invalidateQueries({ queryKey: ["wa-history"] });
    } catch (e) {
      setResult({ ok: false, text: (e as Error)?.message ?? "Failed" });
    } finally {
      setTesting(false);
    }
  };

  const toggle = (label: string, help: string, value: boolean, onChange: (v: boolean) => void) => (
    <View style={styles.toggle}>
      <View style={{ flex: 1 }}>
        <Text style={styles.toggleLabel}>{label}</Text>
        <Text style={styles.help}>{help}</Text>
      </View>
      <Switch value={value} onValueChange={onChange} disabled={locked} trackColor={{ true: colors.tint }} />
    </View>
  );

  return (
    <KeyboardAwareScrollView style={styles.screen} contentContainerStyle={styles.content}>
      <Text style={styles.section}>Configuration</Text>
      <Card>
        {toggle("WhatsApp Sending Enabled", "Master switch. Off = every send is refused with \"disabled\".",
          form.enabled, (enabled) => set({ enabled }))}
        {toggle("Mock Mode", "On = simulate sends (logged, no real message, no cost). Off = real gateway.",
          form.mock, (mock) => set({ mock }))}
        <Field label="LemIn AI API Key" value={form.api_key} secureTextEntry editable={!locked}
          placeholder={form.clear_api_key ? "Will be cleared on save"
            : state.api_key_in_db ? "•••••••• saved here — enter to replace"
            : state.api_key_effective ? "Using .env key — enter to override" : "Not configured"}
          onChangeText={(api_key) => set({ api_key })} />
        <Text style={styles.under}>Never shown once saved. Leave blank to keep the current key.</Text>
        {state.api_key_in_db && !locked ? (
          <Button variant="ghost" onPress={clearKey}
            title={form.clear_api_key ? "Key will be cleared when you save" : "Clear saved key (fall back to .env)"} />
        ) : null}
        {locked ? null : <Button title="Save Settings" loading={saving} onPress={save} />}
      </Card>

      <Text style={styles.section}>Effective Configuration</Text>
      <Card>
        <DetailRow label="WhatsApp Sending" value={now.enabled ? "Enabled" : "Disabled"} />
        <DetailRow label="Mode" value={now.mock ? "Mock (simulated)" : "LIVE — real WhatsApp"} />
        <DetailRow label="Provider" value={now.provider} />
        <DetailRow label="API Base URL" value={now.base_url} />
        <DetailRow label="API Key" value={!state.api_key_effective ? "Missing"
          : `Configured (${state.api_key_in_db ? "from this page" : "from .env"})`} />
      </Card>

      {locked ? null : (
        <>
          <Text style={styles.section}>Send Test Template</Text>
          <Card>
            <Field label="Mobile Number" value={mobile} keyboardType="phone-pad"
              placeholder="With country code, e.g. 919876543210" onChangeText={setMobile} />
            <ContactHint phone={mobile} />
            <FormControl
              field={{ name: "template", label: "Template", type: "select", placeholder: "Select a template",
                options: state.templates.map((t) => ({
                  value: String(t.id), label: `${t.name} (${t.template_name})`,
                })) }}
              value={templateId}
              onChange={(v) => { setTemplateId(v); setParams({}); }} />
            {names.map((name) => (
              <Field key={name} label={name.replace(/_/g, " ")} value={params[name] ?? ""} placeholder={name}
                onChangeText={(v) => setParams((was) => ({ ...was, [name]: v }))} />
            ))}
            <Button title="Send Test" loading={testing} onPress={test} />
            {result ? (
              <Text style={result.ok ? styles.ok : styles.failed}>Result: {result.text}</Text>
            ) : null}
          </Card>
        </>
      )}
      <View style={{ height: spacing.xxl }} />
    </KeyboardAwareScrollView>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  content: { padding: spacing.md },
  section: { ...type.label, color: colors.textMuted, textTransform: "uppercase", marginVertical: spacing.sm },
  toggle: { flexDirection: "row", alignItems: "center", gap: spacing.md, marginBottom: spacing.lg },
  toggleLabel: { ...type.title, color: colors.text },
  help: { ...type.caption, color: colors.textMuted },
  under: { ...type.caption, color: colors.textMuted, marginTop: -spacing.md, marginBottom: spacing.md },
  ok: { ...type.body, color: colors.text, marginTop: spacing.sm },
  failed: { ...type.body, color: colors.danger, marginTop: spacing.sm },
}));
