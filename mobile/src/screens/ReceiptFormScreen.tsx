import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useCallback, useEffect, useLayoutEffect, useState } from "react";
import { Pressable, Text, View } from "react-native";

import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import { HeaderEnd } from "@/components/headerBack";
import { AppIcon } from "@/components/AppIcon";
import {
  Box, DateBox, DocumentFooter, Option, PickSheet, Section, TextBox, useDocumentStyles,
} from "@/components/documentForm";
import { KeyboardAwareScrollView } from "@/components/KeyboardAwareScrollView";
import {
  codesForMode, emptyEntry, ReceiptEntry, receiptProblem, receiptRows, suggestedRemarks,
} from "@/domain/receiptForm";
import { ModuleStackParams } from "@/navigation/types";
import { submitEditProposal } from "@/net/proposeEdit";
import { writeThrough } from "@/net/writeThrough";
import { queryClient } from "@/query/queryClient";
import { useTheme } from "@/theme";
import { notify } from "@/ui/confirm";
import { localDay } from "@/utils/format";
import { goAheadDespiteTwins } from "@/ui/askAboutDuplicates";
import { receiptProbes } from "@/domain/duplicateProbes";

/**
 * Add Receipt — the web page's one date and location over any number of customer payments,
 * saved through the web's own save. Sales Receipt and Chick Receipt are the same page with
 * different addresses; the Chick one insists on a Location.
 */
export interface ReceiptConfig {
  title: string;
  resourceKey: string;
  listPath: string;
  savePath: string;
  formPath: string;
  locationRequired: boolean;
}

interface FormData {
  balance: string | null;
  locations: { id: number; name: string }[];
  customers: { id: number; name: string }[];
  modes: string[];
  mode_codes: Record<string, number[]>;
  accounts: { id: number; label: string }[];
}

type Picking =
  | { kind: "location" }
  | { kind: "customer" | "mode" | "code"; index: number }
  | null;

type Props = NativeStackScreenProps<ModuleStackParams, "SalesReceiptForm" | "ChickReceiptForm">;

export function makeReceiptScreen(config: ReceiptConfig) {
  return function ReceiptFormScreen({ navigation, route }: Props) {
    const styles = useDocumentStyles();
    const { colors } = useTheme();
    const editing = route.params?.row ?? null;
    const propose = route.params?.propose ?? false;

    const [data, setData] = useState<FormData | null>(null);
    const [date, setDate] = useState(localDay());
    const [location, setLocation] = useState("");
    const [entries, setEntries] = useState<ReceiptEntry[]>([emptyEntry()]);
    const [balances, setBalances] = useState<Record<number, string>>({});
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

    const loadBalance = useCallback(async (index: number, customer: string) => {
      if (!customer) return setBalances((cur) => ({ ...cur, [index]: "0.00" }));
      try {
        const { data: found } = await http.get<Envelope<FormData>>(config.formPath, {
          params: { customer, ...(editing ? { exclude_id: editing.id } : {}) },
        });
        setBalances((cur) => ({ ...cur, [index]: Number(found.data.balance ?? 0).toFixed(2) }));
      } catch {
        // Advisory only — the receipt still saves.
      }
    }, [editing]);

    useEffect(() => {
      (async () => {
        try {
          const form = await http.get<Envelope<FormData>>(
            config.formPath, { params: editing ? { record: editing.id } : {} });
          const first = form.data.data.modes[0] ?? "";
          if (editing) {
            const saved = await http.get<Envelope<{
              header: { date: string; location: string };
              items: Omit<ReceiptEntry, "remarksTyped">[];
            }>>(`${config.savePath}/${editing.id}`);
            const { header, items } = saved.data.data;
            setDate(header.date || localDay());
            setLocation(header.location || "");
            setEntries(items.map((item) => ({ ...item, remarksTyped: true })));
            items.forEach((item, i) => loadBalance(i, item.customer));
          } else {
            setEntries([emptyEntry(first)]);
          }
          setData(form.data.data);
        } catch (e) {
          setLoadError((e as { message?: string })?.message || "Could not open the form.");
        }
      })();
    }, [editing, loadBalance]);

    /** A change to a row; the remark follows the row until it is typed over. */
    const change = (index: number, patch: Partial<ReceiptEntry>) => {
      setEntries((cur) => cur.map((entry, i) => {
        if (i !== index) return entry;
        const next = { ...entry, ...patch };
        if (!editing && !next.remarksTyped && !("remarks" in patch)) {
          const who = data?.customers.find((c) => String(c.id) === next.customer)?.name ?? "";
          next.remarks = suggestedRemarks(who, next.amount, next.mode);
        }
        return next;
      }));
    };

    const chooseMode = (index: number, mode: string) => {
      if (!data) return;
      const mapped = data.mode_codes[mode] ?? [];
      // One mapped code is chosen for the user, as the web page does.
      change(index, { mode, receipt_account: mapped.length === 1 ? String(mapped[0]) : "" });
    };

    const submit = async () => {
      const problem = receiptProblem(date, location, config.locationRequired, entries);
      if (problem) return notify("Not saved yet", problem);
      setSaving(true);
      try {
        const rows = receiptRows(date, location, entries);
        if (propose && editing) {
          if (await submitEditProposal(config.resourceKey, editing, rows[0])) navigation.goBack();
          return;
        }
        if (!(await goAheadDespiteTwins(
          receiptProbes(config.resourceKey, rows, editing ? Number(editing.id) : null),
          config.title.toLowerCase()))) return;
        const written = await writeThrough({
          label: config.title,
          method: editing ? "PUT" : "POST",
          path: editing ? `${config.savePath}/${editing.id}` : config.savePath,
          body: { fields: editing ? rows[0] : { rows } },
          date,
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

    const locationName = data.locations.find((l) => String(l.id) === location)?.name;
    const footer = (
      <DocumentFooter saving={saving} propose={propose} onSave={submit}
                      saveLabel={editing ? "Update" : "Submit"} onCancel={() => navigation.goBack()} />
    );
    const codeOptions = (mode: string): Option[] =>
      codesForMode(data.accounts, data.mode_codes, mode)
        .map((a) => ({ value: String(a.id), label: a.label }));
    const current = picking && picking.kind !== "location" ? entries[picking.index] : null;

    return (
      <View style={styles.screen}>
        <KeyboardAwareScrollView contentContainerStyle={styles.body} footer={footer}>
          <Section number={1} icon="file-outline" title="Receipt Details" open onToggle={() => {}}>
            <View style={styles.row}>
              <DateBox label="Date" required value={date} onChange={setDate} />
              <View style={styles.cell}>
                <Box icon="warehouse" label="Location" required={config.locationRequired}
                     right="menu-down" onPress={() => setPicking({ kind: "location" })}>
                  <Text style={locationName ? styles.value : styles.placeholder} numberOfLines={1}>
                    {locationName ?? "select"}
                  </Text>
                </Box>
              </View>
            </View>
          </Section>

          <Section
            number={2} icon="receipt" title={`Receipt Records (${entries.length})`} open
            onToggle={() => {}}
            action={editing ? undefined : (
              <Pressable style={styles.addItem} accessibilityRole="button"
                         onPress={() => setEntries((cur) => [...cur, emptyEntry(data.modes[0] ?? "")])}>
                <AppIcon name="plus" size={16} color="#fff" />
                <Text style={styles.addItemText}>Add Row</Text>
              </Pressable>
            )}
          >
            {entries.map((entry, i) => {
              const customer = data.customers.find((c) => String(c.id) === entry.customer);
              const code = data.accounts.find((a) => String(a.id) === entry.receipt_account);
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
                  <Box icon="account-group-outline" label="Customer" required right="menu-down"
                       onPress={() => setPicking({ kind: "customer", index: i })}>
                    <Text style={customer ? styles.value : styles.placeholder} numberOfLines={1}>
                      {customer?.name ?? "select"}
                    </Text>
                  </Box>
                  <Box label="Ledger Balance">
                    <Text style={styles.value} numberOfLines={1}>{`₹ ${balances[i] ?? "0.00"}`}</Text>
                  </Box>
                  <View style={styles.row}>
                    <View style={styles.cell}>
                      <Box icon="credit-card-outline" label="Mode" required right="menu-down"
                           onPress={() => setPicking({ kind: "mode", index: i })}>
                        <Text style={entry.mode ? styles.value : styles.placeholder} numberOfLines={1}>
                          {entry.mode || "select"}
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
                      <TextBox label="Amount" required numeric placeholder="0" value={entry.amount}
                               onChange={(v) => change(i, { amount: v })} />
                    </View>
                    <View style={styles.cell}>
                      <TextBox label="Reference No" value={entry.reference_no}
                               onChange={(v) => change(i, { reference_no: v })} />
                    </View>
                  </View>
                  <TextBox label="Remarks" value={entry.remarks}
                           onChange={(v) => change(i, { remarks: v, remarksTyped: true })} />
                </View>
              );
            })}
            {editing ? null : (
              <Pressable style={styles.addRow} accessibilityRole="button"
                         onPress={() => setEntries((cur) => [...cur, emptyEntry(data.modes[0] ?? "")])}>
                <AppIcon name="plus" size={18} color={colors.tint} />
                <Text style={styles.addRowText}>Add Row</Text>
              </Pressable>
            )}
          </Section>
        </KeyboardAwareScrollView>

        {picking?.kind === "location" ? (
          <PickSheet title="Location" value={location} onClose={() => setPicking(null)}
                     options={data.locations.map((l) => ({ value: String(l.id), label: l.name }))}
                     onPick={setLocation} />
        ) : null}
        {picking?.kind === "customer" && current ? (
          <PickSheet title="Customer" value={current.customer} onClose={() => setPicking(null)}
                     options={data.customers.map((c) => ({ value: String(c.id), label: c.name }))}
                     onPick={(v) => { change(picking.index, { customer: v }); loadBalance(picking.index, v); }} />
        ) : null}
        {picking?.kind === "mode" && current ? (
          <PickSheet title="Mode" value={current.mode} onClose={() => setPicking(null)}
                     options={data.modes.map((m) => ({ value: m, label: m }))}
                     onPick={(v) => chooseMode(picking.index, v)} />
        ) : null}
        {picking?.kind === "code" && current ? (
          <PickSheet title="Code" value={current.receipt_account} onClose={() => setPicking(null)}
                     options={codeOptions(current.mode)}
                     onPick={(v) => change(picking.index, { receipt_account: v })} />
        ) : null}
      </View>
    );
  };
}

export const SalesReceiptFormScreen = makeReceiptScreen({
  title: "Sales Receipt", resourceKey: "sales-receipts", listPath: "/sales/receipts/",
  savePath: "/sales/receipts/save", formPath: "/sales/receipt-form", locationRequired: false,
});

export const ChickReceiptFormScreen = makeReceiptScreen({
  title: "Chick Receipt", resourceKey: "hatchery-chick-sale-receipts",
  listPath: "/hatchery/chick-sale-receipts/", savePath: "/hatchery/chick-sale-receipts/save",
  formPath: "/hatchery/chick-sale-receipt-form", locationRequired: true,
});
