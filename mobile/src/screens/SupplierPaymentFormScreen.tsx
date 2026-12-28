import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useEffect, useLayoutEffect, useState } from "react";
import { Pressable, Text, View } from "react-native";

import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import { HeaderEnd } from "@/components/headerBack";
import { AppIcon } from "@/components/AppIcon";
import {
  Box, DateBox, DocumentFooter, Option, PickSheet, plain, rupees, Section, TextBox,
  useDocumentStyles,
} from "@/components/documentForm";
import { KeyboardAwareScrollView } from "@/components/KeyboardAwareScrollView";
import { codesForMode } from "@/domain/receiptForm";
import {
  emptyLine, PaymentLine, paymentPayload, paymentProblem, paymentTotals,
} from "@/domain/supplierPayment";
import { ModuleStackParams } from "@/navigation/types";
import { submitEditProposal } from "@/net/proposeEdit";
import { writeThrough } from "@/net/writeThrough";
import { queryClient } from "@/query/queryClient";
import { useTheme } from "@/theme";
import { notify } from "@/ui/confirm";
import { localDay } from "@/utils/format";
import { goAheadDespiteTwins } from "@/ui/askAboutDuplicates";
import { paymentProbes } from "@/domain/duplicateProbes";

type Props = NativeStackScreenProps<ModuleStackParams, "SupplierPaymentForm" | "EmployeePaymentForm">;

/**
 * Add Payment — the web page's one date and location over any number of supplier payment lines
 * (supplier, mode, code, amount, bank charges, reference, remarks), saved through the web's own
 * save. Editing reopens the whole payment, every line.
 */

interface PaymentConfig {
  /** "Supplier" or "Employee" — who the lines pay. */
  party: "Supplier" | "Employee";
  resourceKey: string;
  listPath: string;
  savePath: string;
  formPath: string;
  /** The employee page also carries a Narration. */
  narration: boolean;
}

interface FormData {
  next_payment_no: string;
  locations: { id: number; name: string }[];
  suppliers?: { id: number; name: string }[];
  employees?: { id: number; name: string }[];
  modes: string[];
  mode_codes: Record<string, number[]>;
  accounts: { id: number; label: string }[];
}

type Picking =
  | { kind: "location" }
  | { kind: "supplier" | "mode" | "code"; index: number }
  | null;

function PaymentFormScreen({ navigation, route, config }: Props & { config: PaymentConfig }) {
  const { party, resourceKey: RESOURCE_KEY, listPath: LIST_PATH, savePath: SAVE_PATH, formPath: FORM_PATH } = config;
  const partyKey = party.toLowerCase();
  const noun = `${party} Payment`;
  const styles = useDocumentStyles();
  const { colors } = useTheme();
  const editing = route.params?.row ?? null;
  const propose = route.params?.propose ?? false;

  const [data, setData] = useState<FormData | null>(null);
  const [date, setDate] = useState(localDay());
  const [location, setLocation] = useState("");
  const [lines, setLines] = useState<PaymentLine[]>([emptyLine()]);
  const [paymentNo, setPaymentNo] = useState("");
  const [narration, setNarration] = useState("");
  const [picking, setPicking] = useState<Picking>(null);
  const [loadError, setLoadError] = useState("");
  const [saving, setSaving] = useState(false);

  useLayoutEffect(() => {
    navigation.setOptions({
      title: editing ? `Edit ${noun}` : `Add ${noun}`,
      headerRight: () => (
        <HeaderEnd navigation={navigation}>
          <Pressable
            onPress={() => navigation.navigate("List", { resourceKey: RESOURCE_KEY })}
            style={styles.register} accessibilityRole="button" accessibilityLabel={`${noun} register`}
          >
            <AppIcon name="file-document-outline" size={18} color={colors.onDark} />
            <Text style={styles.registerText}>Register</Text>
          </Pressable>
        </HeaderEnd>
      ),
    });
  }, [navigation, editing, styles, colors, noun, RESOURCE_KEY]);

  useEffect(() => {
    (async () => {
      try {
        const form = await http.get<Envelope<FormData>>(
          FORM_PATH, { params: editing ? { record: editing.id } : {} });
        if (editing) {
          const saved = await http.get<Envelope<{
            header: { date: string; location: string; narration?: string };
            items: Record<string, string>[];
          }>>(`${SAVE_PATH}/${editing.id}`);
          setDate(saved.data.data.header.date || localDay());
          setLocation(saved.data.data.header.location || "");
          setNarration(saved.data.data.header.narration || "");
          // The line holds its payee under one name, whoever is paid.
          const back = saved.data.data.items.map(({ [partyKey]: payee, ...rest }) =>
            ({ ...emptyLine(), ...rest, supplier: payee ?? "" }));
          setLines(back.length ? back : [emptyLine()]);
          setPaymentNo(String(editing.payment_no ?? ""));
        } else {
          setPaymentNo(form.data.data.next_payment_no);
          setLines([emptyLine(form.data.data.modes[0] ?? "")]);
        }
        setData(form.data.data);
      } catch (e) {
        setLoadError((e as { message?: string })?.message || "Could not open the form.");
      }
    })();
  }, [editing, FORM_PATH, SAVE_PATH, partyKey]);

  const change = (index: number, patch: Partial<PaymentLine>) =>
    setLines((cur) => cur.map((line, i) => (i === index ? { ...line, ...patch } : line)));
  const chooseMode = (index: number, mode: string) => {
    const mapped = data?.mode_codes[mode] ?? [];
    // One mapped code is chosen for the user, as the web page does.
    change(index, { mode, pay_account: mapped.length === 1 ? String(mapped[0]) : "" });
  };

  const submit = async () => {
    const problem = paymentProblem(date, location, lines, party);
    if (problem) return notify("Not saved yet", problem);
    setSaving(true);
    try {
      const payload = paymentPayload(date, location, lines, partyKey, config.narration ? narration : undefined);
      if (propose && editing) {
        if (await submitEditProposal(RESOURCE_KEY, editing, payload)) navigation.goBack();
        return;
      }
      // The website warns when a payment like this is already on the books; so does the phone.
      if (!(await goAheadDespiteTwins(
        paymentProbes(payload, partyKey === "employee" ? "employee" : "supplier", editing ? Number(editing.id) : null),
        noun.toLowerCase()))) return;
      const written = await writeThrough({
        label: noun,
        method: editing ? "PUT" : "POST",
        path: editing ? `${SAVE_PATH}/${editing.id}` : SAVE_PATH,
        body: { fields: payload },
        date,
      });
      queryClient.invalidateQueries({ queryKey: ["list", LIST_PATH] });
      if (written.queued) {
        await notify("Saved on this phone",
          "No signal — this payment is waiting to send, and will go to the ERP "
          + "by itself once you are back in range.");
      }
      navigation.goBack();
    } catch (e) {
      await notify("Could not save", (e as { message?: string })?.message ?? "Please check the entries.");
    } finally {
      setSaving(false);
    }
  };

  if (!data) {
    return (
      <View style={styles.screen}>
        <Text style={loadError ? styles.error : styles.empty}>{loadError || "Loading…"}</Text>
      </View>
    );
  }

  const payees = (party === "Employee" ? data.employees : data.suppliers) ?? [];
  const totals = paymentTotals(lines);
  const locationName = data.locations.find((l) => String(l.id) === location)?.name;
  const footer = (
    <DocumentFooter saving={saving} propose={propose} onSave={submit}
                    saveLabel={editing ? "Update Payment" : "Save Payment"}
                    onCancel={() => navigation.goBack()} />
  );
  const addLine = () => setLines((cur) => [...cur, emptyLine(data.modes[0] ?? "")]);
  const codeOptions = (mode: string): Option[] =>
    codesForMode(data.accounts, data.mode_codes, mode).map((a) => ({ value: String(a.id), label: a.label }));
  const current = picking && picking.kind !== "location" ? lines[picking.index] : null;

  return (
    <View style={styles.screen}>
      <KeyboardAwareScrollView contentContainerStyle={styles.body} footer={footer}>
        <Section number={1} icon="file-outline" title="Payment Details" open onToggle={() => {}}>
          <View style={styles.row}>
            <DateBox label="Date" required value={date} onChange={setDate} />
            <View style={styles.cell}>
              <Box icon="warehouse" label="Location" required right="menu-down"
                   onPress={() => setPicking({ kind: "location" })}>
                <Text style={locationName ? styles.value : styles.placeholder} numberOfLines={1}>
                  {locationName ?? "select"}
                </Text>
              </Box>
            </View>
          </View>
          <Box icon="pound-box-outline" label="Payment No." right="lock-outline">
            <Text style={styles.value} numberOfLines={1}>{paymentNo}</Text>
          </Box>
          {config.narration ? (
            <TextBox label="Narration" value={narration} onChange={setNarration} />
          ) : null}
        </Section>

        <Section
          number={2} icon="cash-multiple" title={`Payment Lines (${lines.length})`} open
          onToggle={() => {}}
          action={
            <Pressable style={styles.addItem} onPress={addLine} accessibilityRole="button">
              <AppIcon name="plus" size={16} color="#fff" />
              <Text style={styles.addItemText}>Add Row</Text>
            </Pressable>
          }
        >
          {lines.map((line, i) => {
            const supplier = payees.find((s) => String(s.id) === line.supplier);
            const code = data.accounts.find((a) => String(a.id) === line.pay_account);
            return (
              <View key={i} style={styles.line}>
                <View style={styles.lineHead}>
                  <View style={styles.badge}><Text style={styles.badgeText}>{i + 1}</Text></View>
                  <Text style={styles.lineTitle}>{`Row ${i + 1}`}</Text>
                  {lines.length > 1 ? (
                    <Pressable hitSlop={10} accessibilityLabel={`Remove row ${i + 1}`}
                               onPress={() => setLines((cur) => cur.filter((_, j) => j !== i))}>
                      <AppIcon name="trash-can-outline" size={22} color={colors.danger} />
                    </Pressable>
                  ) : null}
                </View>
                <Box icon={party === "Employee" ? "account-outline" : "truck-outline"} label={party} required right="menu-down"
                     onPress={() => setPicking({ kind: "supplier", index: i })}>
                  <Text style={supplier ? styles.value : styles.placeholder} numberOfLines={1}>
                    {supplier?.name ?? "select"}
                  </Text>
                </Box>
                <View style={styles.row}>
                  <View style={styles.cell}>
                    <Box icon="credit-card-outline" label="Mode" required right="menu-down"
                         onPress={() => setPicking({ kind: "mode", index: i })}>
                      <Text style={line.mode ? styles.value : styles.placeholder} numberOfLines={1}>
                        {line.mode || "select"}
                      </Text>
                    </Box>
                  </View>
                  <View style={styles.cell}>
                    <Box icon="bank-outline" label="Code" required right="menu-down"
                         onPress={() => setPicking({ kind: "code", index: i })}>
                      <Text style={code ? styles.value : styles.placeholder} numberOfLines={1}>
                        {code?.label ?? "select"}
                      </Text>
                    </Box>
                  </View>
                </View>
                <View style={styles.row}>
                  <View style={styles.cell}>
                    <TextBox label="Amount" required numeric placeholder="0" value={line.amount}
                             onChange={(v) => change(i, { amount: v })} />
                  </View>
                  <View style={styles.cell}>
                    <TextBox label="Bank Charges" numeric placeholder="0" value={line.bank_charges}
                             onChange={(v) => change(i, { bank_charges: v })} />
                  </View>
                </View>
                <TextBox label="Reference No" value={line.reference_no}
                         onChange={(v) => change(i, { reference_no: v })} />
                <TextBox label="Remarks" value={line.remarks}
                         onChange={(v) => change(i, { remarks: v })} />
              </View>
            );
          })}
          <Pressable style={styles.addRow} onPress={addLine} accessibilityRole="button">
            <AppIcon name="plus" size={18} color={colors.tint} />
            <Text style={styles.addRowText}>Add Row</Text>
          </Pressable>
          <View style={styles.panel}>
            <View style={styles.totalRow}>
              <Text style={styles.value}>Total Amount</Text>
              <Text style={styles.totalValue}>{rupees(totals.amount)}</Text>
            </View>
            <View style={styles.totalRow}>
              <Text style={styles.value}>Total Bank Charges</Text>
              <Text style={styles.totalValue}>{plain(totals.bankCharges)}</Text>
            </View>
          </View>
        </Section>
      </KeyboardAwareScrollView>

      {picking?.kind === "location" ? (
        <PickSheet title="Location" value={location} onClose={() => setPicking(null)}
                   options={data.locations.map((l) => ({ value: String(l.id), label: l.name }))}
                   onPick={setLocation} />
      ) : null}
      {picking?.kind === "supplier" && current ? (
        <PickSheet title={party} value={current.supplier} onClose={() => setPicking(null)}
                   options={payees.map((s) => ({ value: String(s.id), label: s.name }))}
                   onPick={(v) => change(picking.index, { supplier: v })} />
      ) : null}
      {picking?.kind === "mode" && current ? (
        <PickSheet title="Mode" value={current.mode} onClose={() => setPicking(null)}
                   options={data.modes.map((m) => ({ value: m, label: m }))}
                   onPick={(v) => chooseMode(picking.index, v)} />
      ) : null}
      {picking?.kind === "code" && current ? (
        <PickSheet title="Code" value={current.pay_account} onClose={() => setPicking(null)}
                   options={codeOptions(current.mode)}
                   onPick={(v) => change(picking.index, { pay_account: v })} />
      ) : null}
    </View>
  );
}

const supplierConfig: PaymentConfig = {
  party: "Supplier", resourceKey: "purchase-supplier-payments", listPath: "/purchase/supplier-payments/",
  savePath: "/purchase/supplier-payments/save", formPath: "/purchase/supplier-payment-form", narration: false,
};
const employeeConfig: PaymentConfig = {
  party: "Employee", resourceKey: "hr-employee-payments", listPath: "/hr/employee-payments/",
  savePath: "/hr/employee-payments/save", formPath: "/hr/employee-payment-form", narration: true,
};

export function SupplierPaymentFormScreen(props: Props) {
  return <PaymentFormScreen {...props} config={supplierConfig} />;
}

export function EmployeePaymentFormScreen(props: Props) {
  return <PaymentFormScreen {...props} config={employeeConfig} />;
}
