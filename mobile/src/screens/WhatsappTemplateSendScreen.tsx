import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useLayoutEffect, useState } from "react";
import { Text, View } from "react-native";

import { sendFromTemplate } from "@/api/whatsapp";
import { ContactHint } from "@/components/ContactHint";
import { KeyboardAwareScrollView } from "@/components/KeyboardAwareScrollView";
import { Button, Card, Field } from "@/components/ui";
import { ModuleStackParams } from "@/navigation/types";
import { queryClient } from "@/query/queryClient";
import { makeStyles, spacing, type } from "@/theme";
import { notify } from "@/ui/confirm";

type Props = NativeStackScreenProps<ModuleStackParams, "WhatsappTemplateSend">;

/** The web's Send WhatsApp Template box: a number and one value for each parameter. */
export function WhatsappTemplateSendScreen({ route, navigation }: Props) {
  const styles = useStyles();
  const template = route.params.row;
  const names = [...new Set((template.parameter_map as string[] | null) ?? [])];
  useLayoutEffect(() => navigation.setOptions({ title: "Send WhatsApp Template" }), [navigation]);

  const [phone, setPhone] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [sending, setSending] = useState(false);

  const send = async () => {
    const blank = [
      ...(phone.trim() ? [] : ["Phone Number"]),
      ...names.filter((n) => !values[n]?.trim()).map((n) => n.replace(/_/g, " ")),
    ];
    if (blank.length) {
      notify("Fill these first", blank.join(", "));
      return;
    }
    setSending(true);
    try {
      const res = await sendFromTemplate(template.id as number, phone.trim(), values);
      queryClient.invalidateQueries({ queryKey: ["wa-history"] });
      if (res.sent) {
        notify(`WhatsApp message ${res.status}`, res.message_id ? `id: ${res.message_id}` : undefined);
        navigation.goBack();
      } else {
        notify("Send failed", res.error || res.status);
      }
    } catch (e) {
      notify("Send failed", (e as Error)?.message);
    } finally {
      setSending(false);
    }
  };

  return (
    <KeyboardAwareScrollView style={styles.screen} contentContainerStyle={styles.content}>
      <Card style={{ marginBottom: spacing.lg }}>
        <Text style={styles.name}>{String(template.name ?? "")}</Text>
        <Text style={styles.meta}>{String(template.key ?? "")} → {String(template.template_name ?? "")}</Text>
      </Card>
      <Field label="Phone Number *" value={phone} onChangeText={setPhone}
        placeholder="e.g. 919876543210" keyboardType="phone-pad" />
      <ContactHint phone={phone} />
      {names.length === 0 ? <Text style={styles.none}>This template has no parameters.</Text> : null}
      {names.map((name) => (
        <Field key={name} label={`${name.replace(/_/g, " ")} *`} value={values[name] ?? ""} placeholder={name}
          onChangeText={(v) => setValues((was) => ({ ...was, [name]: v }))} />
      ))}
      <Button title="Send" onPress={send} loading={sending} />
      <View style={{ marginTop: spacing.sm }}>
        <Button title="Cancel" variant="ghost" onPress={() => navigation.goBack()} />
      </View>
      <View style={{ height: spacing.xxl }} />
    </KeyboardAwareScrollView>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  content: { padding: spacing.md },
  name: { ...type.h3, color: colors.text },
  meta: { ...type.caption, color: colors.textMuted, marginTop: spacing.xs },
  none: { ...type.caption, color: colors.textMuted, marginBottom: spacing.md },
}));
