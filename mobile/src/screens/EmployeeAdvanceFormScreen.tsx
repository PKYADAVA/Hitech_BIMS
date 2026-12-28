import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useEffect, useLayoutEffect, useState } from "react";
import { Pressable, Text, View } from "react-native";

import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import { HeaderEnd } from "@/components/headerBack";
import { AppIcon } from "@/components/AppIcon";
import {
  Box, DateBox, DocumentFooter, PickSheet, Section, TextBox, useDocumentStyles,
} from "@/components/documentForm";
import { KeyboardAwareScrollView } from "@/components/KeyboardAwareScrollView";
import {
  AdvanceForm, advancePayload, advanceProblem, emptyAdvance,
} from "@/domain/employeeAdvance";
import { codesForMode } from "@/domain/receiptForm";
import { ModuleStackParams } from "@/navigation/types";
import { submitEditProposal } from "@/net/proposeEdit";
import { writeThrough } from "@/net/writeThrough";
import { queryClient } from "@/query/queryClient";
import { useTheme } from "@/theme";
import { notify } from "@/ui/confirm";
import { localDay } from "@/utils/format";
import { goAheadDespiteTwins } from "@/ui/askAboutDuplicates";
import { advanceProbe } from "@/domain/duplicateProbes";

type Props = NativeStackScreenProps<ModuleStackParams, "EmployeeAdvanceForm">;

/**
 * Add Employee Advance — the web page's fields in its order: date, employee, location, amount,
 * mode, the code it is paid from, reference and remarks. Saved through the web's own save, which
 * also posts it; an advance payroll has already recovered cannot be edited.
 */

const RESOURCE_KEY = "hr-employee-advances";
const LIST_PATH = "/hr/employee-advances/";
const SAVE_PATH = "/hr/employee-advances/save";
const FORM_PATH = "/hr/employee-advance-form";

interface FormData {
  next_advance_no: string;
  locations: { id: number; name: string }[];
  employees: { id: number; name: string }[];
  modes: string[];
  mode_codes: Record<string, number[]>;
  accounts: { id: number; label: string }[];
}

type Picking = "employee" | "location" | "mode" | "code" | null;

export function EmployeeAdvanceFormScreen({ navigation, route }: Props) {
  const styles = useDocumentStyles();
  const { colors } = useTheme();
  const editing = route.params?.row ?? null;
  const propose = route.params?.propose ?? false;

  const [data, setData] = useState<FormData | null>(null);
  const [form, setForm] = useState<AdvanceForm>(emptyAdvance(localDay()));
  const [advanceNo, setAdvanceNo] = useState("");
  const [picking, setPicking] = useState<Picking>(null);
  const [loadError, setLoadError] = useState("");
  const [saving, setSaving] = useState(false);

  useLayoutEffect(() => {
    navigation.setOptions({
      title: editing ? "Edit Employee Advance" : "Add Employee Advance",
      headerRight: () => (
        <HeaderEnd navigation={navigation}>
          <Pressable
            onPress={() => navigation.navigate("List", { resourceKey: RESOURCE_KEY })}
            style={styles.register} accessibilityRole="button" accessibilityLabel="Employee Advance register"
          >
            <AppIcon name="file-document-outline" size={18} color={colors.onDark} />
            <Text style={styles.registerText}>Register</Text>
          </Pressable>
        </HeaderEnd>
      ),
    });
  }, [navigation, editing, styles, colors]);

  useEffect(() => {
    (async () => {
      try {
        const res = await http.get<Envelope<FormData>>(
          FORM_PATH, { params: editing ? { record: editing.id } : {} });
        if (editing) {
          const saved = await http.get<Envelope<{
            header: { date: string; location: string };
            items: Partial<AdvanceForm>[];
          }>>(`${SAVE_PATH}/${editing.id}`);
          const one = saved.data.data.items[0] ?? {};
          setForm({
            ...emptyAdvance(saved.data.data.header.date || localDay()),
            ...one, location: saved.data.data.header.location || "",
          });
          setAdvanceNo(String(editing.advance_no ?? ""));
        } else {
          setAdvanceNo(res.data.data.next_advance_no);
          setForm(emptyAdvance(localDay(), res.data.data.modes[0] ?? ""));
        }
        setData(res.data.data);
      } catch (e) {
        setLoadError((e as { message?: string })?.message || "Could not open the form.");
      }
    })();
  }, [editing]);

  const set = (patch: Partial<AdvanceForm>) => setForm((cur) => ({ ...cur, ...patch }));
  const chooseMode = (mode: string) => {
    const mapped = data?.mode_codes[mode] ?? [];
    // One mapped code is chosen for the user, as the web page does.
    set({ mode, pay_account: mapped.length === 1 ? String(mapped[0]) : "" });
  };

  const submit = async () => {
    const problem = advanceProblem(form);
    if (problem) return notify("Not saved yet", problem);
    setSaving(true);
    try {
      if (propose && editing) {
        if (await submitEditProposal(RESOURCE_KEY, editing, advancePayload(form, true))) navigation.goBack();
        return;
      }
      if (!(await goAheadDespiteTwins(advanceProbe({ ...form }, editing ? Number(editing.id) : null), "advance"))) return;
      const written = await writeThrough({
        label: "Employee Advance",
        method: editing ? "PUT" : "POST",
        path: editing ? `${SAVE_PATH}/${editing.id}` : SAVE_PATH,
        body: { fields: advancePayload(form, !!editing) },
        date: form.date,
      });
      queryClient.invalidateQueries({ queryKey: ["list", LIST_PATH] });
      if (written.queued) {
        await notify("Saved on this phone",
          "No signal — this advance is waiting to send, and will go to the ERP "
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

  const employee = data.employees.find((e) => String(e.id) === form.employee);
  const location = data.locations.find((l) => String(l.id) === form.location);
  const code = data.accounts.find((a) => String(a.id) === form.pay_account);
  const footer = (
    <DocumentFooter saving={saving} propose={propose} onSave={submit}
                    saveLabel={editing ? "Update Advance" : "Save Advance"}
                    onCancel={() => navigation.goBack()} />
  );

  return (
    <View style={styles.screen}>
      <KeyboardAwareScrollView contentContainerStyle={styles.body} footer={footer}>
        <Section number={1} icon="cash-fast" title="Advance Details" open onToggle={() => {}}>
          <Box icon="pound-box-outline" label="Advance No." right="lock-outline">
            <Text style={styles.value} numberOfLines={1}>{advanceNo}</Text>
          </Box>
          <DateBox label="Date" required value={form.date} onChange={(v) => set({ date: v })} />
          <Box icon="account-outline" label="Employee" required right="menu-down"
               onPress={() => setPicking("employee")}>
            <Text style={employee ? styles.value : styles.placeholder} numberOfLines={1}>
              {employee?.name ?? "select"}
            </Text>
          </Box>
          <Box icon="warehouse" label="Location" required right="menu-down"
               onPress={() => setPicking("location")}>
            <Text style={location ? styles.value : styles.placeholder} numberOfLines={1}>
              {location?.name ?? "select"}
            </Text>
          </Box>
          <TextBox label="Amount" required numeric placeholder="0" value={form.amount}
                   onChange={(v) => set({ amount: v })} />
          <View style={styles.row}>
            <View style={styles.cell}>
              <Box icon="credit-card-outline" label="Mode" required right="menu-down"
                   onPress={() => setPicking("mode")}>
                <Text style={form.mode ? styles.value : styles.placeholder} numberOfLines={1}>
                  {form.mode || "select"}
                </Text>
              </Box>
            </View>
            <View style={styles.cell}>
              <Box icon="bank-outline" label="Paid From" required right="menu-down"
                   onPress={() => setPicking("code")}>
                <Text style={code ? styles.value : styles.placeholder} numberOfLines={1}>
                  {code?.label ?? "select"}
                </Text>
              </Box>
            </View>
          </View>
          <TextBox label="Reference No." value={form.reference_no}
                   onChange={(v) => set({ reference_no: v })} />
          <TextBox label="Remarks" value={form.remarks} onChange={(v) => set({ remarks: v })} />
        </Section>
      </KeyboardAwareScrollView>

      {picking === "employee" ? (
        <PickSheet title="Employee" value={form.employee} onClose={() => setPicking(null)}
                   options={data.employees.map((e) => ({ value: String(e.id), label: e.name }))}
                   onPick={(v) => set({ employee: v })} />
      ) : null}
      {picking === "location" ? (
        <PickSheet title="Location" value={form.location} onClose={() => setPicking(null)}
                   options={data.locations.map((l) => ({ value: String(l.id), label: l.name }))}
                   onPick={(v) => set({ location: v })} />
      ) : null}
      {picking === "mode" ? (
        <PickSheet title="Mode" value={form.mode} onClose={() => setPicking(null)}
                   options={data.modes.map((m) => ({ value: m, label: m }))}
                   onPick={chooseMode} />
      ) : null}
      {picking === "code" ? (
        <PickSheet title="Paid From" value={form.pay_account} onClose={() => setPicking(null)}
                   options={codesForMode(data.accounts, data.mode_codes, form.mode)
                     .map((a) => ({ value: String(a.id), label: a.label }))}
                   onPick={(v) => set({ pay_account: v })} />
      ) : null}
    </View>
  );
}
