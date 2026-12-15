import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { useQuery } from "@tanstack/react-query";
import React, { useEffect, useLayoutEffect, useState } from "react";
import { Switch, Text, View } from "react-native";

import { fetchSettings, saveSettings, sendTestSms } from "@/api/sms";
import { KeyboardAwareScrollView } from "@/components/KeyboardAwareScrollView";
import { Button, Card, DetailRow, EmptyOrError, Field, Loading } from "@/components/ui";
import { ModuleStackParams } from "@/navigation/types";
import { queryClient } from "@/query/queryClient";
import { makeStyles, spacing, type, useTheme } from "@/theme";
import { confirm, notify } from "@/ui/confirm";

type Props = NativeStackScreenProps<ModuleStackParams, "SmsSettings">;

const BLANK = {
  enabled: false, mock: true, sender_id: "", entity_id: "", api_key: "",
  clear_api_key: false, default_country_code: "91",
};

/** The web's SMS Settings page: the gateway form, what is in force, and Send Test SMS. */
export function SmsSettingsScreen({ navigation }: Props) {
  const styles = useStyles();
  const { colors } = useTheme();
  useLayoutEffect(() => navigation.setOptions({ title: "SMS Settings" }), [navigation]);

  const query = useQuery({ queryKey: ["sms-settings-page"], queryFn: fetchSettings });
  const state = query.data;

  const [form, setForm] = useState(BLANK);
  const [saving, setSaving] = useState(false);
  const [mobile, setMobile] = useState("");
  const [message, setMessage] = useState("");
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const set = (patch: Partial<typeof BLANK>) => setForm((was) => ({ ...was, ...patch }));

  useEffect(() => {
    if (!state) return;
    setForm({
      enabled: state.enabled, mock: state.mock, sender_id: state.sender_id, entity_id: state.entity_id,
      api_key: "", clear_api_key: false, default_country_code: state.default_country_code,
    });
  }, [state]);

  if (query.isError) {
    return <EmptyOrError icon="⚠️" message={(query.error as Error)?.message ?? "Could not load the settings."}
      onRetry={() => query.refetch()} />;
  }
  if (!state) return <Loading label="Loading settings…" />;
  const locked = !state.can_edit;
  const now = state.effective;

  const save = async () => {
    if (form.enabled && !form.mock && !(await confirm({
      title: "LIVE mode",
      message: "Every send will hit the real gateway and consume SMS credit. Continue?",
      confirmLabel: "Continue",
    }))) return;
    setSaving(true);
    try {
      await saveSettings(form);
      notify("SMS settings saved", "Active immediately.");
      queryClient.invalidateQueries({ queryKey: ["sms-settings-page"] });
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
    setTesting(true);
    setResult(null);
    try {
      const res = await sendTestSms({ mobile: to, message });
      setResult({ ok: res.success, text: [res.status, res.message_id, res.error].filter(Boolean).join("  ·  ") });
      queryClient.invalidateQueries({ queryKey: ["sms-history"] });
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
        {toggle("SMS Sending Enabled", "Master switch. Off = every send is refused with \"disabled\".",
          form.enabled, (enabled) => set({ enabled }))}
        {toggle("Mock Mode", "On = simulate sends (logged, no real SMS, no cost). Off = real gateway.",
          form.mock, (mock) => set({ mock }))}
        <Field label="Sender ID (DLT Header)" value={form.sender_id} maxLength={10} editable={!locked}
          autoCapitalize="characters" placeholder="e.g. HTFARM" onChangeText={(sender_id) => set({ sender_id })} />
        <Text style={styles.under}>
          Blank = use .env value{now.sender_id ? ` (currently: ${now.sender_id})` : ""}.
        </Text>
        <Field label="DLT Entity ID" value={form.entity_id} maxLength={30} editable={!locked}
          placeholder="Principal entity ID" onChangeText={(entity_id) => set({ entity_id })} />
        <Text style={styles.under}>Blank = use .env value.</Text>
        <Field label="API Key" value={form.api_key} secureTextEntry editable={!locked}
          placeholder={form.clear_api_key ? "Will be cleared on save"
            : state.api_key_in_db ? "•••••••• saved here — enter to replace"
            : state.api_key_effective ? "Using .env key — enter to override" : "Not configured"}
          onChangeText={(api_key) => set({ api_key })} />
        <Text style={styles.under}>Never shown once saved. Leave blank to keep the current key.</Text>
        {state.api_key_in_db && !locked ? (
          <Button variant="ghost" onPress={clearKey}
            title={form.clear_api_key ? "Key will be cleared when you save" : "Clear saved key (fall back to .env)"} />
        ) : null}
        <Field label="Default Country Code" value={form.default_country_code} maxLength={4} editable={!locked}
          keyboardType="number-pad" onChangeText={(default_country_code) => set({ default_country_code })} />
        <Text style={styles.under}>Prefixed to 10-digit numbers, e.g. 91 for India.</Text>
        {locked ? null : <Button title="Save Settings" loading={saving} onPress={save} />}
      </Card>

      <Text style={styles.section}>Effective Configuration</Text>
      <Card>
        <DetailRow label="SMS Sending" value={now.enabled ? "Enabled" : "Disabled"} />
        <DetailRow label="Mode" value={now.mock ? "Mock (simulated)" : "LIVE — real SMS"} />
        <DetailRow label="Provider" value={now.provider} />
        <DetailRow label="Sender ID" value={now.sender_id || "—"} />
        <DetailRow label="Entity ID" value={now.entity_id || "—"} />
        <DetailRow label="API Key" value={!state.api_key_effective ? "Missing"
          : `Configured (${state.api_key_in_db ? "from this page" : "from .env"})`} />
        <DetailRow label="Country Code" value={`+${now.country_code}`} />
      </Card>

      {locked ? null : (
        <>
          <Text style={styles.section}>Send Test SMS</Text>
          <Card>
            <Field label="Mobile Number" value={mobile} keyboardType="phone-pad"
              placeholder="Your own number, e.g. 98XXXXXXXX" onChangeText={setMobile} />
            <Field label="Message (optional)" value={message} multiline
              placeholder="Test SMS from BIMS" onChangeText={setMessage} />
            <Text style={styles.under}>
              In LIVE mode, DLT may reject text that doesn't match an approved template.
            </Text>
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
