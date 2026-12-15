import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { useQuery } from "@tanstack/react-query";
import React, { useEffect, useLayoutEffect, useState } from "react";
import { Pressable, Text, View } from "react-native";

import {
  deleteWhatsappTemplate,
  fetchWhatsappTemplate,
  fetchWhatsappTemplateOptions,
  saveWhatsappTemplate,
  WhatsappTemplateValues,
} from "@/api/whatsapp";
import { SmsOption } from "@/api/sms";
import { AppIcon } from "@/components/AppIcon";
import { FormControl } from "@/components/form";
import { KeyboardAwareScrollView } from "@/components/KeyboardAwareScrollView";
import { Button, EmptyOrError, Loading } from "@/components/ui";
import { ModuleStackParams } from "@/navigation/types";
import { queryClient } from "@/query/queryClient";
import { usePermissionsStore } from "@/store/permissionsStore";
import { makeStyles, spacing, type, useTheme } from "@/theme";
import { confirm, notify } from "@/ui/confirm";

type Props = NativeStackScreenProps<ModuleStackParams, "WhatsappTemplateForm">;

const NEW: WhatsappTemplateValues = {
  key: "", module: "", transaction: "", name: "", template_name: "", language: "en_US",
  category: "general", header_type: "none", header_media_url: "", description: "",
  body_preview: "", parameter_map: [],
};

type TextName = Exclude<keyof WhatsappTemplateValues, "parameter_map">;

const asOptions = (items: SmsOption[] | undefined) =>
  (items ?? []).map((o) => ({ value: String(o.id), label: o.name }));

/** The web's Add / Edit WhatsApp Template: the same boxes in the same order. */
export function WhatsappTemplateFormScreen({ route, navigation }: Props) {
  const styles = useStyles();
  const { colors } = useTheme();
  const id = route.params?.row?.id as number | undefined;
  useLayoutEffect(
    () => navigation.setOptions({ title: id ? "Edit WhatsApp Template" : "Add WhatsApp Template" }),
    [navigation, id]);

  const optionsQ = useQuery({ queryKey: ["wa-template-options"], queryFn: fetchWhatsappTemplateOptions });
  const savedQ = useQuery({
    queryKey: ["wa-template", id], queryFn: () => fetchWhatsappTemplate(id!), enabled: !!id, gcTime: 0,
  });
  const canDelete = usePermissionsStore((s) => s.canResource)("whatsapp-templates", "sms", "delete");

  const [values, setValues] = useState<WhatsappTemplateValues>(NEW);
  const [busy, setBusy] = useState(false);
  const set = (patch: Partial<WhatsappTemplateValues>) => setValues((was) => ({ ...was, ...patch }));

  useEffect(() => {
    const saved = savedQ.data;
    if (!saved) return;
    setValues({
      ...(Object.fromEntries(
        Object.keys(NEW).map((k) => [k, String(saved[k as TextName] ?? "")]),
      ) as unknown as WhatsappTemplateValues),
      parameter_map: saved.parameter_map ?? [],
    });
  }, [savedQ.data]);

  const failed = optionsQ.error ?? savedQ.error;
  if (failed) {
    return <EmptyOrError icon="⚠️" message={(failed as Error)?.message ?? "Could not open the template."}
      onRetry={() => { optionsQ.refetch(); if (id) savedQ.refetch(); }} />;
  }
  const options = optionsQ.data;
  if (!options || (id && !savedQ.data)) return <Loading label="Loading…" />;

  // What the chosen transaction fills in comes first; unlisted means anything may be filled.
  const listed = options.transaction_variables[values.transaction];
  const fills = listed ? new Set([...listed, ...options.generic_variables]) : null;
  const variableOptions = [...options.variables]
    .sort((a, b) => Number(!!fills && !fills.has(a.name)) - Number(!!fills && !fills.has(b.name)))
    .map((v) => ({
      value: v.name,
      label: `${v.name} — ${v.hint}${fills && !fills.has(v.name) ? "  (other variable)" : ""}`,
    }));

  const done = () => {
    queryClient.invalidateQueries({ queryKey: ["list", "/whatsapp/templates/"] });
    queryClient.invalidateQueries({ queryKey: ["wa-txn-options"] });
    queryClient.invalidateQueries({ queryKey: ["wa-settings-page"] });
    navigation.navigate("List", { resourceKey: "whatsapp-templates" });
  };

  const save = async () => {
    const missing = ([
      ["key", "Key"], ["module", "Module"], ["name", "Name"], ["template_name", "Meta Template Name"],
    ] as const).filter(([k]) => !values[k].trim()).map(([, label]) => label);
    if (missing.length) {
      notify("Fill these first", missing.join(", "));
      return;
    }
    if (values.parameter_map.some((p) => !p)) {
      notify("Parameters", "Choose a field for every parameter.");
      return;
    }
    setBusy(true);
    try {
      await saveWhatsappTemplate(id, values);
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
      message: "Delete this template reference? Sending with this key will no longer work.",
      confirmLabel: "Delete",
      destructive: true,
    }))) return;
    try {
      await deleteWhatsappTemplate(id!);
      done();
    } catch (e) {
      notify("Could not delete", (e as Error)?.message);
    }
  };

  const text = (name: TextName, label: string, extra?: {
    required?: boolean; placeholder?: string; readOnly?: boolean; type?: "textarea";
  }) => (
    <FormControl field={{ name, label, type: "text", ...extra }} value={values[name]}
      onChange={(v) => set({ [name]: v })} />
  );
  const select = (name: TextName, label: string, items: SmsOption[] | undefined, extra?: {
    required?: boolean; clearLabel?: string; placeholder?: string;
  }) => (
    <FormControl field={{ name, label, type: "select", options: asOptions(items), ...extra }}
      value={values[name]}
      onChange={(v) => set(name === "module" ? { module: v, transaction: "" } : { [name]: v })} />
  );

  const setParameter = (at: number, name: string) =>
    set({ parameter_map: values.parameter_map.map((p, i) => (i === at ? name : p)) });

  return (
    <KeyboardAwareScrollView style={styles.screen} contentContainerStyle={styles.content}>
      {text("key", "Key", { required: true, placeholder: "e.g. sales.payment_receipt", readOnly: !!id })}
      {id ? null : <Text style={styles.under}>Stable identifier used in code. Cannot be changed later.</Text>}
      {select("module", "Module", options.modules, { required: true })}
      {select("transaction", "Transaction", options.transactions[values.module], {
        clearLabel: "— All / Generic —", placeholder: "— All / Generic —",
      })}
      {text("name", "Name", { required: true, placeholder: "Human-readable name" })}
      {text("template_name", "Meta Template Name", { required: true, placeholder: "e.g. order_confirmation" })}
      <Text style={styles.under}>
        Lowercase letters, numbers, underscores — must match the approved template exactly.
      </Text>
      {text("language", "Language", { placeholder: "en_US" })}
      {select("category", "Category", options.categories)}
      {select("header_type", "Header Type", options.header_types)}
      {values.header_type !== "none" ? (
        <>
          {text("header_media_url", "Header Media URL", { placeholder: "https://example.com/banner.jpg" })}
          <Text style={styles.under}>Publicly accessible URL, must match what the template was approved with.</Text>
        </>
      ) : null}
      {text("description", "Description", { placeholder: "What this template is used for" })}
      {text("body_preview", "Message wording (for the preview)", {
        type: "textarea", placeholder: "Hello {{1}}, your sale {{2}} ...",
      })}
      <Text style={styles.under}>
        Optional. Paste the approved wording here, with its numbered placeholders. For display only; what
        is sent is whatever is approved under the template name above.
      </Text>

      <Text style={styles.label}>Parameters</Text>
      <Text style={styles.help}>
        Ordered — the first entry fills {"{{1}}"}, the second {"{{2}}"}, and so on, matching the approved
        template's body.
      </Text>
      {values.parameter_map.map((name, at) => (
        <View key={at} style={styles.param}>
          <View style={{ flex: 1 }}>
            <FormControl
              field={{ name: `param_${at}`, label: `{{${at + 1}}}`, type: "select", options: variableOptions,
                placeholder: "Choose a field" }}
              value={name} onChange={(v) => setParameter(at, v)} />
          </View>
          <Pressable style={styles.remove} hitSlop={8} accessibilityLabel={`Remove parameter ${at + 1}`}
            onPress={() => set({ parameter_map: values.parameter_map.filter((_, i) => i !== at) })}>
            <AppIcon name="close" size={20} color={colors.danger} />
          </Pressable>
        </View>
      ))}
      <Button title="Add parameter" variant="ghost"
        onPress={() => set({ parameter_map: [...values.parameter_map, ""] })} />

      <View style={{ height: spacing.md }} />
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
  help: { ...type.caption, color: colors.textMuted, marginBottom: spacing.sm },
  under: { ...type.caption, color: colors.textMuted, marginTop: -spacing.sm, marginBottom: spacing.md },
  param: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  remove: { padding: spacing.xs },
}));
