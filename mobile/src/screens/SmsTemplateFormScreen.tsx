import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { useQuery } from "@tanstack/react-query";
import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Pressable, Text, TextInput, View } from "react-native";

import {
  deleteTemplate, fetchTemplate, fetchTemplateOptions, saveTemplate, SmsOption, SmsTemplateValues,
} from "@/api/sms";
import { FormControl } from "@/components/form";
import { KeyboardAwareScrollView } from "@/components/KeyboardAwareScrollView";
import { Button, EmptyOrError, Loading } from "@/components/ui";
import { metricsLine, placeholderNames, smsMetrics } from "@/domain/sms";
import { ModuleStackParams } from "@/navigation/types";
import { queryClient } from "@/query/queryClient";
import { usePermissionsStore } from "@/store/permissionsStore";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";
import { confirm, notify } from "@/ui/confirm";

type Props = NativeStackScreenProps<ModuleStackParams, "SmsTemplateForm">;

const NEW: SmsTemplateValues = {
  key: "", module: "", transaction: "", name: "", category: "general", sms_type: "transactional",
  sender_id: "", description: "", dlt_template_id: "", body: "",
};

const asOptions = (items: SmsOption[] | undefined) =>
  (items ?? []).map((o) => ({ value: String(o.id), label: o.name }));

/** The web's Add / Edit SMS Template: the same boxes in the same order. */
export function SmsTemplateFormScreen({ route, navigation }: Props) {
  const styles = useStyles();
  const { colors } = useTheme();
  const id = route.params?.row?.id as number | undefined;
  useLayoutEffect(
    () => navigation.setOptions({ title: id ? "Edit SMS Template" : "Add SMS Template" }),
    [navigation, id]);

  const optionsQ = useQuery({ queryKey: ["sms-template-options"], queryFn: fetchTemplateOptions });
  const savedQ = useQuery({
    queryKey: ["sms-template", id], queryFn: () => fetchTemplate(id!), enabled: !!id, gcTime: 0,
  });
  const canDelete = usePermissionsStore((s) => s.canResource)("sms-templates", "sms", "delete");

  const [values, setValues] = useState<SmsTemplateValues>(NEW);
  const [busy, setBusy] = useState(false);
  const cursor = useRef<{ start: number; end: number }>({ start: 0, end: 0 });
  const set = (patch: Partial<SmsTemplateValues>) => setValues((was) => ({ ...was, ...patch }));

  useEffect(() => {
    const saved = savedQ.data;
    if (!saved) return;
    setValues(Object.fromEntries(
      Object.keys(NEW).map((k) => [k, String(saved[k as keyof SmsTemplateValues] ?? "")]),
    ) as SmsTemplateValues);
    cursor.current = { start: saved.body.length, end: saved.body.length };
  }, [savedQ.data]);

  const failed = optionsQ.error ?? savedQ.error;
  if (failed) {
    return <EmptyOrError icon="⚠️" message={(failed as Error)?.message ?? "Could not open the template."}
      onRetry={() => { optionsQ.refetch(); if (id) savedQ.refetch(); }} />;
  }
  const options = optionsQ.data;
  if (!options || (id && !savedQ.data)) return <Loading label="Loading…" />;

  // What the chosen transaction fills in; unlisted means anything may be filled.
  const listed = options.transaction_variables[values.transaction];
  const fills = listed ? new Set([...listed, ...options.generic_variables]) : null;
  const fillable = options.variables.filter((v) => !fills || fills.has(v.name));
  const others = options.variables.filter((v) => fills && !fills.has(v.name));
  const detected = placeholderNames(values.body);

  const insert = (name: string) => {
    const token = `{${name}}`;
    const start = Math.min(cursor.current.start, values.body.length);
    const end = Math.min(cursor.current.end, values.body.length);
    cursor.current = { start: start + token.length, end: start + token.length };
    set({ body: values.body.slice(0, start) + token + values.body.slice(end) });
  };

  const done = () => {
    queryClient.invalidateQueries({ queryKey: ["list", "/sms/templates/"] });
    queryClient.invalidateQueries({ queryKey: ["sms-txn-options"] });
    navigation.navigate("List", { resourceKey: "sms-templates" });
  };

  const save = async () => {
    const missing = ([["key", "Key"], ["module", "Module"], ["name", "Name"], ["body", "Message Body"]] as const)
      .filter(([k]) => !values[k].trim()).map(([, label]) => label);
    if (missing.length) {
      notify("Fill these first", missing.join(", "));
      return;
    }
    setBusy(true);
    try {
      await saveTemplate(id, values);
      done();
    } catch (e) {
      notify("Could not save", (e as Error)?.message);
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!(await confirm({
      title: "Delete template",
      message: "Delete this template? Sending will fall back to the built-in default.",
      confirmLabel: "Delete",
      destructive: true,
    }))) return;
    try {
      await deleteTemplate(id!);
      done();
    } catch (e) {
      notify("Could not delete", (e as Error)?.message);
    }
  };

  const text = (name: keyof SmsTemplateValues, label: string, extra?: {
    required?: boolean; placeholder?: string; readOnly?: boolean;
  }) => (
    <FormControl field={{ name, label, type: "text", ...extra }} value={values[name]}
      onChange={(v) => set({ [name]: name === "sender_id" ? v.slice(0, 10) : v })} />
  );
  const select = (name: keyof SmsTemplateValues, label: string, items: SmsOption[] | undefined, extra?: {
    required?: boolean; clearLabel?: string; placeholder?: string;
  }) => (
    <FormControl field={{ name, label, type: "select", options: asOptions(items), ...extra }}
      value={values[name]}
      onChange={(v) => set(name === "module" ? { module: v, transaction: "" } : { [name]: v })} />
  );

  const chips = (title: string, items: { name: string }[], on: boolean) =>
    items.length ? (
      <>
        <Text style={styles.help}>{title}</Text>
        <View style={styles.chips}>
          {items.map((v) => (
            <Pressable key={v.name} style={[styles.chip, on && { borderColor: colors.tint }]}
              onPress={() => insert(v.name)}>
              <Text style={[styles.chipText, on && { color: colors.tint }]}>{v.name}</Text>
            </Pressable>
          ))}
        </View>
      </>
    ) : null;

  return (
    <KeyboardAwareScrollView style={styles.screen} contentContainerStyle={styles.content}>
      {text("key", "Key", { required: true, placeholder: "e.g. sales.payment_reminder", readOnly: !!id })}
      {id ? null : <Text style={styles.under}>Stable identifier used in code. Cannot be changed later.</Text>}
      {select("module", "Module", options.modules, { required: true })}
      {select("transaction", "Transaction", options.transactions[values.module], {
        clearLabel: "— All / Generic —", placeholder: "— All / Generic —",
      })}
      {text("name", "Name", { required: true, placeholder: "Human-readable name" })}
      {select("category", "Category", options.categories, { required: true })}
      {select("sms_type", "SMS Type", options.sms_types, { required: true })}
      {text("sender_id", "Sender ID", { placeholder: "Overrides global" })}
      {text("description", "Description", { placeholder: "What this template is used for" })}
      {text("dlt_template_id", "DLT Template ID", { placeholder: "e.g. 1707177597686267032" })}
      <Text style={styles.under}>Required for Indian traffic; overrides the global default.</Text>

      <Text style={styles.label}>Message Body<Text style={{ color: colors.danger }}> *</Text></Text>
      <TextInput
        style={styles.body}
        value={values.body}
        onChangeText={(body) => set({ body })}
        onSelectionChange={(e) => { cursor.current = e.nativeEvent.selection; }}
        multiline
        placeholder="Your OTP is {otp}. Valid for {validity} minutes."
        placeholderTextColor={colors.textFaint}
      />
      <Text style={styles.help}>Use {"{placeholder}"} tokens for dynamic values.</Text>
      <View style={styles.chips}>
        <Text style={styles.help}>Detected:</Text>
        {detected.length === 0 ? <Text style={styles.help}>none</Text> : detected.map((name) => {
          const filled = !fills || fills.has(name);
          return (
            <Text key={name} style={[styles.detected, !filled && { color: colors.danger }]}>
              {name}{filled ? "" : " ⚠"}
            </Text>
          );
        })}
      </View>

      {chips("Fillable for this transaction:", fillable, true)}
      {chips("Other variables:", others, false)}

      <Text style={styles.help}>
        {metricsLine(values.body)}  ·  {smsMetrics(values.body).remaining} remaining
      </Text>
      <View style={styles.preview}>
        <Text style={values.body ? styles.previewText : styles.help}>
          {values.body || "Live preview appears here..."}
        </Text>
      </View>

      <Button title={id ? "Update" : "Save"} loading={busy} onPress={save} />
      <Button title="Cancel" variant="ghost" onPress={() => navigation.goBack()} />
      {id && canDelete ? <Button title="Delete" variant="danger" onPress={remove} /> : null}
      <View style={{ height: spacing.xxl }} />
    </KeyboardAwareScrollView>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  content: { padding: spacing.md },
  label: { ...type.label, color: colors.textMuted, marginBottom: spacing.xs },
  help: { ...type.caption, color: colors.textMuted, marginBottom: spacing.xs },
  under: { ...type.caption, color: colors.textMuted, marginTop: -spacing.sm, marginBottom: spacing.md },
  body: {
    ...type.body, color: colors.text, minHeight: 110, textAlignVertical: "top",
    borderWidth: 1, borderColor: colors.border, borderRadius: radius.md,
    backgroundColor: colors.surface, padding: spacing.md, marginBottom: spacing.xs,
  },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs, marginBottom: spacing.sm },
  chip: {
    paddingHorizontal: spacing.sm, paddingVertical: 4, borderRadius: radius.sm,
    borderWidth: 1, borderColor: colors.border, backgroundColor: colors.surface,
  },
  chipText: { ...type.caption, color: colors.textMuted },
  detected: { ...type.caption, color: colors.info },
  preview: {
    borderWidth: 1, borderColor: colors.border, borderRadius: radius.md,
    backgroundColor: colors.surface, padding: spacing.md, marginBottom: spacing.lg,
  },
  previewText: { ...type.body, color: colors.text },
}));
