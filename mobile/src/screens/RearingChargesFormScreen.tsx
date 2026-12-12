import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useCallback, useEffect, useLayoutEffect, useState } from "react";
import { Text, TextInput, View } from "react-native";

import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import {
  Box, DateBox, DocumentFooter, Option, PickSheet, Section, TextBox, useDocumentStyles,
} from "@/components/documentForm";
import { KeyboardAwareScrollView } from "@/components/KeyboardAwareScrollView";
import {
  Edits, FEED_ROWS, Figures, badEdit, bags, editsFrom, savePayload, totals,
} from "@/domain/rearingCharges";
import { ModuleStackParams } from "@/navigation/types";
import { queryClient } from "@/query/queryClient";
import { makeStyles, spacing, type, useTheme } from "@/theme";
import { confirm, notify } from "@/ui/confirm";
import { localDay } from "@/utils/format";

type Props = NativeStackScreenProps<ModuleStackParams, "RearingChargesForm">;

const BASE = "/broiler/gc-settlements";
const get = async <T,>(path: string, params?: Record<string, string>) =>
  (await http.get<Envelope<T>>(`${BASE}/form/${path}`, { params })).data.data;

const message = (e: unknown, fallback: string) => (e as Error)?.message || fallback;
const shown = (v: unknown) => (v === null || v === undefined || v === "" ? "—" : String(v));
const day = (v: unknown) => (v ? String(v).split("-").reverse().join("-") : "—");

/**
 * Add Rearing Charges — the website's Farmer Rearing Charges form, with its
 * names and order. Saving closes the batch, so it is only done with signal and
 * after a confirmation; correcting a saved one stays on the website.
 */
export function RearingChargesFormScreen({ navigation }: Props) {
  const styles = useDocumentStyles();
  const local = useStyles();
  const { colors } = useTheme();

  const [farms, setFarms] = useState<Option[]>([]);
  const [batches, setBatches] = useState<Option[]>([]);
  const [schemes, setSchemes] = useState<Option[]>([]);
  const [farm, setFarm] = useState("");
  const [batch, setBatch] = useState("");
  const [scheme, setScheme] = useState("");
  const [picking, setPicking] = useState<"" | "farm" | "batch" | "scheme">("");
  const [figures, setFigures] = useState<Figures | null>(null);
  const [edits, setEdits] = useState<Edits>({});
  const [gcDate, setGcDate] = useState(localDay());
  const [remarks, setRemarks] = useState("");
  const [closed, setClosed] = useState<Record<number, boolean>>({});
  const [loading, setLoading] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  useLayoutEffect(() => { navigation.setOptions({ title: "Add Rearing Charges" }); }, [navigation]);

  useEffect(() => {
    get<{ id: number; farm_name: string }[]>("farms")
      .then((rows) => setFarms(rows.map((r) => ({ value: String(r.id), label: r.farm_name }))))
      .catch((e) => setError(message(e, "The farms could not be loaded.")));
  }, []);

  useEffect(() => {
    let live = true;
    setBatches([]); setBatch("");
    if (farm) {
      get<{ id: number; batch_name: string }[]>("batches", { farm })
        .then((rows) => {
          if (live) setBatches(rows.map((r) => ({ value: String(r.id), label: r.batch_name })));
        })
        .catch((e) => { if (live) setError(message(e, "The batches could not be loaded.")); });
    }
    return () => { live = false; };
  }, [farm]);

  // The scheme is chosen by the server for the batch, as on the web.
  useEffect(() => {
    let live = true;
    setSchemes([]); setScheme("");
    if (batch) {
      get<{ schemes: { id: number; name: string }[]; selected: number | null }>("schemes", { batch })
        .then((data) => {
          if (!live) return;
          setSchemes(data.schemes.map((r) => ({ value: String(r.id), label: r.name })));
          setScheme(data.selected ? String(data.selected) : "");
        })
        .catch((e) => { if (live) setError(message(e, "The schemes could not be loaded.")); });
    }
    return () => { live = false; };
  }, [batch]);

  useEffect(() => {
    let live = true;
    setFigures(null); setEdits({});
    if (batch && scheme) {
      setLoading("Working out the figures…");
      setError("");
      get<Figures>("figures", { batch, scheme })
        .then((data) => {
          if (!live) return;
          setFigures(data);
          setEdits(editsFrom(data));
          if (data.gc_date_default) setGcDate(String(data.gc_date_default));
        })
        .catch((e) => { if (live) setError(message(e, "The figures could not be worked out.")); })
        .finally(() => { if (live) setLoading(""); });
    } else {
      setLoading("");
    }
    return () => { live = false; };
  }, [batch, scheme]);

  const sums = figures ? totals(figures, edits) : {};
  const label = (list: Option[], value: string) => list.find((o) => o.value === value)?.label ?? "";

  const save = useCallback(async () => {
    setError("");
    if (!batch || !scheme || !figures) {
      return setError("Select a Farm, Batch and Scheme first.");
    }
    const wrong = badEdit(edits);
    if (wrong) return setError(`${wrong.replace(/_/g, " ")} must be a number.`);
    const yes = await confirm({
      title: "Save rearing charges?",
      message: `Batch ${label(batches, batch)} will be closed. Farmer Payable: ${totals(figures, edits).farmer_payable}. A saved entry can only be changed on the website.`,
      confirmLabel: "Save and close batch",
    });
    if (!yes) return;
    setSaving(true);
    try {
      const { data } = await http.post<Envelope<{ message: string; code: string }>>(
        `${BASE}/save`, savePayload({ batch, scheme, gcDate, remarks }, figures, edits));
      queryClient.invalidateQueries({ queryKey: ["list", `${BASE}/`] });
      queryClient.invalidateQueries({ queryKey: ["list", "/broiler/batches/"] });
      notify("Saved", `${data.data.message} (${data.data.code})`);
      navigation.goBack();
    } catch (e) {
      // A refusal can list what is still in stock, too long for one line.
      const text = message(e, "Could not save.");
      setError(text);
      notify("Could not save", text);
    } finally {
      setSaving(false);
    }
  }, [batch, scheme, figures, edits, gcDate, remarks, batches, navigation]);

  const section = (number: number) => ({
    number,
    open: !closed[number],
    onToggle: () => setClosed((prev) => ({ ...prev, [number]: !prev[number] })),
  });

  const Line = ({ name, values, strong }: { name: string; values: unknown[]; strong?: boolean }) => (
    <View style={[local.line, strong && local.total]}>
      <Text style={[local.name, strong && local.strong]}>{name}</Text>
      {values.map((v, i) => (
        <Text key={i} style={[local.value, strong && local.strong]}>{shown(v)}</Text>
      ))}
    </View>
  );
  const Head = ({ names }: { names: string[] }) => (
    <View style={local.line}>
      <Text style={local.name} />
      {names.map((n) => <Text key={n} style={[local.value, local.head]}>{n}</Text>)}
    </View>
  );
  // Rendered by calling it, not as <Edit/>: a component declared here would be
  // a new type on every keystroke and the keyboard would close.
  const edit = (name: string, field: string, after?: unknown, hint?: string) => (
    <View style={local.line} key={field}>
      <Text style={local.name}>{name}</Text>
      <TextInput
        style={local.input} value={edits[field] ?? ""} placeholder={hint}
        placeholderTextColor={colors.textFaint} keyboardType="decimal-pad" selectTextOnFocus
        onChangeText={(v) => setEdits((prev) => ({ ...prev, [field]: v }))}
        accessibilityLabel={name}
      />
      {after === undefined ? null : <Text style={local.value}>{shown(after)}</Text>}
    </View>
  );

  const f = figures ?? {};
  const choice = (title: string, key: "farm" | "batch" | "scheme", text: string, ready: boolean) => (
    <Box label={title} required right="chevron-down"
         onPress={() => { if (ready) setPicking(key); }}>
      <Text style={text ? styles.value : styles.placeholder}>{text || "select"}</Text>
    </Box>
  );

  return (
    <View style={styles.screen}>
      <KeyboardAwareScrollView
        contentContainerStyle={styles.body}
        footer={
          <DocumentFooter saving={saving} propose={false} saveLabel="Submit"
                          onCancel={() => navigation.goBack()} onSave={save} />
        }
      >
        {error ? <Text style={local.error}>{error}</Text> : null}

        <Section icon="barn" title="Farm & Scheme" {...section(1)}>
          {choice("Farm", "farm", label(farms, farm), true)}
          {choice("Batch", "batch", label(batches, batch), !!farm)}
          {choice("Scheme Name", "scheme", label(schemes, scheme), !!batch)}
          {figures ? (
            <>
              <Line name="Branch" values={[f.branch]} />
              <Line name="Line" values={[f.line]} />
              <Line name="Supervisor" values={[f.supervisor]} />
            </>
          ) : null}
        </Section>

        {!figures ? (
          <Text style={local.hint}>
            {loading || "Choose Farm, Batch and Scheme Name to see the figures."}
          </Text>
        ) : (
          <>
            <Section icon="calendar-blank-outline" title="Placement Details" {...section(2)}>
              <Line name="Placement Date" values={[day(f.placement_date)]} />
              <View style={styles.row}>
                <DateBox label="GC Date" value={gcDate} onChange={setGcDate} />
              </View>
            </Section>

            <Section icon="clipboard-text-outline" title="Bird Details" {...section(3)}>
              <Line name="Placed Birds" values={[f.placed_birds]} />
              <Line name="Mortality" values={[f.mortality]} />
              <Line name="Sold Birds" values={[f.sold_birds]} />
              <Line name="Sold Weight" values={[f.sold_weight]} />
              <Line name="Excess" values={[f.excess]} />
              <Line name="Shortage" values={[f.shortage]} />
              <Line name="Liquidation Date" values={[day(f.liquidation_date)]} />
              <Line name="Sale Amount" values={[f.sale_amount]} />
              <Line name="Sale Rate" values={[f.sale_rate]} />
              <Line name="Age" values={[f.age]} />
            </Section>

            <Section icon="clipboard-text-outline" title="Performance" {...section(4)}>
              <Line name="1st Week Mortality%" values={[f.first_week_mortality_pct]} />
              <Line name="30 Days Mortality %" values={[f.days30_mortality_pct]} />
              <Line name="After 30 Days Mortality %" values={[f.after30_mortality_pct]} />
              <Line name="Total Mortality %" values={[f.total_mortality_pct]} />
              <Line name="FCR" values={[f.fcr]} />
              <Line name="CFCR" values={[f.cfcr]} />
              <Line name="Avg.wt" values={[f.avg_weight]} />
              <Line name="Mean Age" values={[f.mean_age]} />
              <Line name="Day Gain" values={[f.day_gain]} />
              <Line name="EEF" values={[f.eef]} />
              <Line name="Grade" values={[f.grade]} />
            </Section>

            <Section icon="clipboard-text-outline" title="Feed Details" {...section(5)}>
              <Head names={["KGS", "BAGS"]} />
              {FEED_ROWS.map(([name, field]) => (
                <Line key={field} name={name} values={[f[field], bags(f, field)]} />
              ))}
            </Section>

            <Section icon="clipboard-text-outline" title="Med/Vaccine Details" {...section(6)}>
              <Head names={["Quantity"]} />
              <Line name="Transfer In" values={[f.med_transfer_in]} />
              <Line name="Consumption" values={[f.med_consumption]} />
              <Line name="Transfer Out" values={[f.med_transfer_out]} />
              <Line name="Closing" values={[f.med_closing]} />
            </Section>

            <Section icon="clipboard-text-outline" title="Costing Details" {...section(7)}>
              <Head names={["Amount", "Per unit"]} />
              <Line name="Chick Cost" values={[f.chick_cost, f.chick_cost_per_unit]} />
              <Line name="Feed Cost" values={[f.feed_cost, f.feed_cost_per_unit]} />
              <Line name="Admin Cost" values={[f.admin_cost, f.admin_cost_per_unit]} />
              <Line name="Medicine Cost" values={[f.medicine_cost, f.medicine_cost_per_unit]} />
              <Line name="Total Cost" values={[f.total_cost, f.total_cost_per_unit]} strong />
              <Line name="Standard Production Cost" values={[f.standard_production_cost]} />
              <Line name="Actual Production Cost" values={[f.actual_production_cost]} />
            </Section>

            <Section icon="clipboard-text-outline" title="Rearing Charges" {...section(8)}>
              <Head names={["Rs.", "Amount"]} />
              <Line name="Standard Growing Charges"
                    values={[f.std_gc_rate, f.standard_growing_charges]} />
              <Line name="Growing Charge Incentive/Decentive"
                    values={[f.gc_incdec_rate, f.gc_incentive_decentive]} />
              <Line name="Actual Growing Charges & Expenses Paid/kg of Live Weight"
                    values={[f.actual_gc_rate, f.actual_growing_charges]} />
              <Line name="Sales Incentives" values={[f.sales_incentives]} />
              {edit("Mortality Incentives", "mortality_incentives")}
              {edit("FCR Incentives", "fcr_incentives")}
              {edit("Summer Incentives", "summer_incentives")}
              {edit("Other Incentives", "other_incentives")}
              {edit("IFFT Charges", "ifft_charges")}
              <Line name="Total Incentives" values={[sums.total_incentives]} strong />
            </Section>

            <Section icon="clipboard-text-outline" title="Decentives" {...section(9)}>
              {edit("Birds Shortage Amount", "birds_shortage_rate",
                    sums.birds_shortage_amount, "Rate")}
              {edit("FCR Deduction", "fcr_deduction")}
              {edit("Mortality Deduction", "mortality_deduction")}
              <Line name="Total Deduction" values={[sums.total_deduction]} strong />
              <Line name="Amount Payable" values={[sums.amount_payable]} strong />
              {edit("Farmer sales deduction", "farmer_sales_deduction")}
              {edit("Feed Transfer Charges", "feed_transfer_charges")}
              {edit("Vaccinator Charges", "vaccinator_charges")}
              {edit("Transportation Charges Addition", "transportation_charges")}
              {edit("Other Deductions", "other_deductions")}
              <Line name="Total Amount Payable" values={[sums.total_amount_payable]} strong />
              <Line name="Tds@1.00%" values={[sums.tds]} strong />
              {edit("Equipment Charges", "equipment_charges")}
              {edit("Advance Deductions", "advance_deductions")}
              <Line name="Farmer Payable" values={[sums.farmer_payable]} strong />
              <Line name="Per Bird Cost" values={[sums.per_bird_cost]} strong />
              <TextBox label="Remarks" value={remarks} onChange={setRemarks} />
            </Section>
          </>
        )}
      </KeyboardAwareScrollView>

      {picking === "farm" ? (
        <PickSheet title="Farm" options={farms} value={farm} onPick={setFarm}
                   onClose={() => setPicking("")} />
      ) : null}
      {picking === "batch" ? (
        <PickSheet title="Batch" options={batches} value={batch} onPick={setBatch}
                   onClose={() => setPicking("")} />
      ) : null}
      {picking === "scheme" ? (
        <PickSheet title="Scheme Name" options={schemes} value={scheme} onPick={setScheme}
                   onClose={() => setPicking("")} />
      ) : null}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  line: {
    flexDirection: "row", alignItems: "center", gap: spacing.sm, minHeight: 32,
    paddingHorizontal: spacing.xs,
    borderBottomWidth: 1, borderBottomColor: colors.border,
  },
  total: { backgroundColor: colors.successLight },
  name: { ...type.caption, color: colors.textMuted, flex: 1.4 },
  value: { ...type.body, color: colors.text, flex: 1, textAlign: "right" },
  head: { ...type.caption, color: colors.textMuted, fontWeight: "800" },
  strong: { color: colors.text, fontWeight: "800" },
  input: {
    ...type.body, color: colors.text, flex: 1, minWidth: 0, textAlign: "right",
    borderWidth: 1, borderColor: colors.tint, borderRadius: 6, paddingHorizontal: spacing.xs,
    paddingVertical: 4,
  },
  hint: { ...type.body, color: colors.textMuted, textAlign: "center", padding: spacing.md },
  error: { ...type.caption, color: colors.danger },
}));
