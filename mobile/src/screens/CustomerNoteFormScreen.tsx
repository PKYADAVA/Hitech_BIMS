import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useLayoutEffect, useEffect, useState } from "react";
import { Pressable, Text, View } from "react-native";

import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import { HeaderEnd } from "@/components/headerBack";
import { AppIcon } from "@/components/AppIcon";
import {
  Box, DateBox, DocumentFooter, PickSheet, rupees, Section, TextBox, useDocumentStyles,
} from "@/components/documentForm";
import { KeyboardAwareScrollView } from "@/components/KeyboardAwareScrollView";
import { emptyNote, NoteEntry, noteProblem, noteRows, noteTotal } from "@/domain/noteForm";
import { ModuleStackParams } from "@/navigation/types";
import { submitEditProposal } from "@/net/proposeEdit";
import { writeThrough } from "@/net/writeThrough";
import { queryClient } from "@/query/queryClient";
import { useTheme } from "@/theme";
import { notify } from "@/ui/confirm";
import { localDay } from "@/utils/format";
import { goAheadDespiteTwins } from "@/ui/askAboutDuplicates";
import { noteProbes } from "@/domain/duplicateProbes";

/**
 * Add Customer Debit / Credit Note — the web grid: every row is a note of its own (date,
 * customer, against bill, account, amount, sector, remark), saved together through the web's
 * own save. Debit and Credit are the same page at different addresses.
 */
export interface NoteConfig {
  title: string;
  resourceKey: string;
  listPath: string;
  savePath: string;
  formPath: string;
  /** Whose notes these are; the page and the save call them by this name. */
  party: "customer" | "supplier";
}

interface FormData {
  next_no: string;
  parties: { id: number; name: string }[];
  accounts: { id: number; label: string }[];
  sectors: { id: number; name: string }[];
}

type Picking = { kind: "party" | "account" | "sector"; index: number } | null;
type Props = NativeStackScreenProps<ModuleStackParams, "CustomerDebitNoteForm" | "CustomerCreditNoteForm" | "DebitNoteForm" | "CreditNoteForm">;

export function makeNoteScreen(config: NoteConfig) {
  return function CustomerNoteFormScreen({ navigation, route }: Props) {
    const styles = useDocumentStyles();
    const { colors } = useTheme();
    const editing = route.params?.row ?? null;
    const propose = route.params?.propose ?? false;

    const [data, setData] = useState<FormData | null>(null);
    const [entries, setEntries] = useState<NoteEntry[]>([emptyNote(localDay())]);
    const [noteNo, setNoteNo] = useState("");
    const [picking, setPicking] = useState<Picking>(null);
    const [loadError, setLoadError] = useState("");
    const [saving, setSaving] = useState(false);

    useLayoutEffect(() => {
      navigation.setOptions({
        title: `${editing ? "Edit" : "Add"} ${config.title}`,
        headerRight: () => (
          <HeaderEnd navigation={navigation}>
            <Pressable
              onPress={() => navigation.navigate("List", { resourceKey: config.resourceKey })}
              style={styles.register} accessibilityRole="button"
              accessibilityLabel={`${config.title} register`}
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
          const form = await http.get<Envelope<FormData>>(
            config.formPath, { params: editing ? { record: editing.id } : {} });
          if (editing) {
            const saved = await http.get<Envelope<{
              items: (Omit<NoteEntry, "party"> & { note_no: string } & Record<string, string>)[];
            }>>(`${config.savePath}/${editing.id}`);
            const [only] = saved.data.data.items;
            setNoteNo(only.note_no);
            setEntries([{ ...emptyNote(localDay()), ...only, party: only[config.party] ?? "" }]);
          } else {
            setNoteNo(form.data.data.next_no);
          }
          setData(form.data.data);
        } catch (e) {
          setLoadError((e as { message?: string })?.message || "Could not open the form.");
        }
      })();
    }, [editing]);

    const change = (index: number, patch: Partial<NoteEntry>) =>
      setEntries((cur) => cur.map((entry, i) => (i === index ? { ...entry, ...patch } : entry)));

    const submit = async () => {
      const problem = noteProblem(entries, config.party);
      if (problem) return notify("Not saved yet", problem);
      setSaving(true);
      try {
        const rows = noteRows(entries, config.party);
        if (propose && editing) {
          if (await submitEditProposal(config.resourceKey, editing, rows[0])) navigation.goBack();
          return;
        }
        if (!(await goAheadDespiteTwins(
          noteProbes(config.resourceKey, rows, editing ? Number(editing.id) : null),
          config.title.toLowerCase()))) return;
        const written = await writeThrough({
          label: config.title,
          method: editing ? "PUT" : "POST",
          path: editing ? `${config.savePath}/${editing.id}` : config.savePath,
          body: { fields: editing ? rows[0] : { rows } },
          date: entries[0].date,
        });
        queryClient.invalidateQueries({ queryKey: ["list", config.listPath] });
        if (written.queued) {
          await notify("Saved on this phone",
            `No signal — this ${config.title.toLowerCase()} is waiting to send, and will go to the ERP `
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

    const footer = (
      <DocumentFooter saving={saving} propose={propose} onSave={submit}
                      saveLabel={editing ? "Update" : "Save"} onCancel={() => navigation.goBack()} />
    );
    const addRow = () => setEntries((cur) => [...cur, emptyNote(localDay())]);
    const current = picking ? entries[picking.index] : null;
    const noun = config.party === "supplier" ? "Supplier" : "Customer";

    return (
      <View style={styles.screen}>
        <KeyboardAwareScrollView contentContainerStyle={styles.body} footer={footer}>
          <Section
            number={1} icon="file-document-outline" title={`${config.title}s (${entries.length})`}
            open onToggle={() => {}}
            action={editing ? undefined : (
              <Pressable style={styles.addItem} onPress={addRow} accessibilityRole="button">
                <AppIcon name="plus" size={16} color="#fff" />
                <Text style={styles.addItemText}>Add Row</Text>
              </Pressable>
            )}
          >
            {entries.map((entry, i) => {
              const party = data.parties.find((c) => String(c.id) === entry.party);
              const account = data.accounts.find((a) => String(a.id) === entry.account);
              const sector = data.sectors.find((s) => String(s.id) === entry.sector);
              return (
                <View key={i} style={styles.line}>
                  <View style={styles.lineHead}>
                    <View style={styles.badge}><Text style={styles.badgeText}>{i + 1}</Text></View>
                    <Text style={styles.lineTitle}>{`Row ${i + 1}`}</Text>
                    {!editing && entries.length > 1 ? (
                      <Pressable hitSlop={10} accessibilityLabel={`Remove row ${i + 1}`}
                                 onPress={() => setEntries((cur) => cur.filter((_, j) => j !== i))}>
                        <AppIcon name="trash-can-outline" size={22} color={colors.danger} />
                      </Pressable>
                    ) : null}
                  </View>
                  <View style={styles.row}>
                    <View style={styles.cell}>
                      <Box icon="pound-box-outline" label="Transaction No." right="lock-outline">
                        <Text style={styles.value} numberOfLines={1}>{noteNo}</Text>
                      </Box>
                    </View>
                    <DateBox label="Date" required value={entry.date}
                             onChange={(v) => change(i, { date: v })} />
                  </View>
                  <Box icon="account-group-outline" label={noun} required right="menu-down"
                       onPress={() => setPicking({ kind: "party", index: i })}>
                    <Text style={party ? styles.value : styles.placeholder} numberOfLines={1}>
                      {party?.name ?? "select"}
                    </Text>
                  </Box>
                  <TextBox icon="file-document-outline" label="Against Bill / DC No."
                           placeholder={config.party === "supplier" ? "Purchase bill / DC no." : "Sales invoice / DC no."} value={entry.against_bill}
                           onChange={(v) => change(i, { against_bill: v })} />
                  <Box icon="book-open-variant" label="Account" right="menu-down"
                       onPress={() => setPicking({ kind: "account", index: i })}>
                    <Text style={account ? styles.value : styles.placeholder} numberOfLines={1}>
                      {account?.label ?? "select"}
                    </Text>
                  </Box>
                  <View style={styles.row}>
                    <View style={styles.cell}>
                      <TextBox label="Amount" required numeric value={entry.amount}
                               onChange={(v) => change(i, { amount: v })} />
                    </View>
                    <View style={styles.cell}>
                      <Box icon="warehouse" label="Sector" right="menu-down"
                           onPress={() => setPicking({ kind: "sector", index: i })}>
                        <Text style={sector ? styles.value : styles.placeholder} numberOfLines={1}>
                          {sector?.name ?? "select"}
                        </Text>
                      </Box>
                    </View>
                  </View>
                  <TextBox label="Remark" value={entry.remarks}
                           onChange={(v) => change(i, { remarks: v })} />
                </View>
              );
            })}
            {editing ? null : (
              <Pressable style={styles.addRow} onPress={addRow} accessibilityRole="button">
                <AppIcon name="plus" size={18} color={colors.tint} />
                <Text style={styles.addRowText}>Add Row</Text>
              </Pressable>
            )}
            <View style={styles.grand}>
              <Text style={styles.grandText}>Total</Text>
              <Text style={styles.grandText}>{rupees(noteTotal(entries))}</Text>
            </View>
          </Section>
        </KeyboardAwareScrollView>

        {picking?.kind === "party" && current ? (
          <PickSheet title={noun} value={current.party} onClose={() => setPicking(null)}
                     options={data.parties.map((c) => ({ value: String(c.id), label: c.name }))}
                     onPick={(v) => change(picking.index, { party: v })} />
        ) : null}
        {picking?.kind === "account" && current ? (
          <PickSheet title="Account" value={current.account} onClose={() => setPicking(null)}
                     options={data.accounts.map((a) => ({ value: String(a.id), label: a.label }))}
                     onPick={(v) => change(picking.index, { account: v })} />
        ) : null}
        {picking?.kind === "sector" && current ? (
          <PickSheet title="Sector" value={current.sector} onClose={() => setPicking(null)}
                     options={data.sectors.map((s) => ({ value: String(s.id), label: s.name }))}
                     onPick={(v) => change(picking.index, { sector: v })} />
        ) : null}
      </View>
    );
  };
}

export const CustomerDebitNoteFormScreen = makeNoteScreen({
  title: "Customer Debit Note", resourceKey: "sales-customer-debit-notes",
  listPath: "/sales/customer-debit-notes/", savePath: "/sales/customer-debit-notes/save",
  formPath: "/sales/customer-debit-note-form", party: "customer",
});

export const CustomerCreditNoteFormScreen = makeNoteScreen({
  title: "Customer Credit Note", resourceKey: "sales-customer-credit-notes",
  listPath: "/sales/customer-credit-notes/", savePath: "/sales/customer-credit-notes/save",
  formPath: "/sales/customer-credit-note-form", party: "customer",
});

export const DebitNoteFormScreen = makeNoteScreen({
  title: "Debit Note", resourceKey: "purchase-debit-notes", listPath: "/purchase/debit-notes/",
  savePath: "/purchase/debit-notes/save", formPath: "/purchase/debit-note-form", party: "supplier",
});

export const CreditNoteFormScreen = makeNoteScreen({
  title: "Credit Note", resourceKey: "purchase-credit-notes", listPath: "/purchase/credit-notes/",
  savePath: "/purchase/credit-notes/save", formPath: "/purchase/credit-note-form", party: "supplier",
});
