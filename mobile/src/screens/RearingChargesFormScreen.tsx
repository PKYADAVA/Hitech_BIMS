import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useCallback, useEffect, useLayoutEffect, useState } from "react";
import { Text, TextInput, View } from "react-native";

import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import {
  Box, DateBox, DocumentFooter, Option, PickSheet, useDocumentStyles,
} from "@/components/documentForm";
import { KeyboardAwareScrollView } from "@/components/KeyboardAwareScrollView";
import { Fixed, Stacked, Title, useWebStyles } from "@/components/webForm";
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
const day = (v: unknown) => (v ? String(v).split("-").reverse().join("-") : "—");

/** A name on the left and its box or boxes on the right. */
function Line({ name, values, strong }: { name: string; values: unknown[]; strong?: boolean }) {
  const local = useStyles();
  return (
    <View style={local.line}>
      <Text style={local.name}>{name}</Text>
      <View style={local.inputs}>
        {values.map((v, i) => <Fixed key={i} value={v} strong={strong} />)}
      </View>
    </View>
  );
}

function Head({ names, beside = true }: { names: string[]; beside?: boolean }) {
  const local = useStyles();
  return (
    <View style={local.line}>
      {beside ? <Text style={local.name} /> : null}
      <View style={local.inputs}>
        {names.map((n) => <Text key={n} style={local.head}>{n}</Text>)}
      </View>
    </View>
  );
}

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

  // Rendered by calling it, not as <Edit/>: a component declared here would be
  // a new type on every keystroke and the keyboard would close.
  const edit = (name: string, field: string, after?: unknown, hint?: string) => (
    <View style={local.line} key={field}>
      <Text style={local.name}>{name}</Text>
      <View style={local.inputs}>
        <TextInput
          style={[local.field, local.figure]} value={edits[field] ?? ""} placeholder={hint}
          placeholderTextColor={colors.textFaint} keyboardType="decimal-pad" selectTextOnFocus
          onChangeText={(v) => setEdits((prev) => ({ ...prev, [field]: v }))}
          accessibilityLabel={name}
        />
        {after === undefined ? null : <Fixed value={after} />}
      </View>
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
    <View style={[styles.screen, local.paper]}>
      <KeyboardAwareScrollView
        contentContainerStyle={local.page}
        footer={
          <DocumentFooter saving={saving} propose={false} saveLabel="Submit"
                          onCancel={() => navigation.goBack()} onSave={save} />
        }
      >
        {error ? <Text style={local.error}>{error}</Text> : null}

        {choice("Farm", "farm", label(farms, farm), true)}
        {choice("Batch", "batch", label(batches, batch), !!farm)}
        {choice("Scheme Name", "scheme", label(schemes, scheme), !!batch)}

        {!figures ? (
          <Text style={local.hint}>
            {loading || "Choose Farm, Batch and Scheme Name to see the figures."}
          </Text>
        ) : (
          <>
            <View style={local.halves}>
              <View style={local.half}><Stacked name="Branch" values={[f.branch]} /></View>
              <View style={local.half}><Stacked name="Line" values={[f.line]} /></View>
              <View style={local.half}><Stacked name="Supervisor" values={[f.supervisor]} /></View>
            </View>

            <Title>Placement Details</Title>
            <View style={local.halves}>
              <View style={local.half}><Stacked name="Placement Date" values={[day(f.placement_date)]} /></View>
              <DateBox label="GC Date" value={gcDate} onChange={setGcDate} />
            </View>

            <View style={local.halves}>
              <View style={local.half}>
                <Title>Bird Details</Title>
                <Stacked name="Placed Birds" values={[f.placed_birds]} />
                <Stacked name="Mortality" values={[f.mortality]} />
                <Stacked name="Sold Birds" values={[f.sold_birds]} />
                <Stacked name="Sold Weight" values={[f.sold_weight]} />
                <Stacked name="Excess" values={[f.excess]} />
                <Stacked name="Shortage" values={[f.shortage]} />
                <Stacked name="Liquidation Date" values={[day(f.liquidation_date)]} />
                <Stacked name="Sale Amount" values={[f.sale_amount]} />
                <Stacked name="Sale Rate" values={[f.sale_rate]} />
                <Stacked name="Age" values={[f.age]} />
              </View>
              <View style={local.half}>
                <Title>Performance</Title>
                <Stacked name="1st Week Mortality%" values={[f.first_week_mortality_pct]} />
                <Stacked name="30 Days Mortality %" values={[f.days30_mortality_pct]} />
                <Stacked name="After 30 Days Mortality %" values={[f.after30_mortality_pct]} />
                <Stacked name="Total Mortality %" values={[f.total_mortality_pct]} />
                <Stacked name="FCR" values={[f.fcr]} />
                <Stacked name="CFCR" values={[f.cfcr]} />
                <Stacked name="Avg.wt" values={[f.avg_weight]} />
                <Stacked name="Mean Age" values={[f.mean_age]} />
                <Stacked name="Day Gain" values={[f.day_gain]} />
                <Stacked name="EEF" values={[f.eef]} />
                <Stacked name="Grade" values={[f.grade]} />
              </View>
            </View>

            <View style={local.halves}>
              <View style={local.half}>
                <Title>Feed Details</Title>
                <Head names={["KGS", "BAGS"]} beside={false} />
                {FEED_ROWS.map(([name, field]) => (
                  <Stacked key={field} name={name} values={[f[field], bags(f, field)]} />
                ))}
              </View>
              <View style={local.half}>
                <Title>Med/Vaccine Details</Title>
                <Head names={["Quantity"]} beside={false} />
                <Stacked name="Transfer In" values={[f.med_transfer_in]} />
                <Stacked name="Consumption" values={[f.med_consumption]} />
                <Stacked name="Transfer Out" values={[f.med_transfer_out]} />
                <Stacked name="Closing" values={[f.med_closing]} />
              </View>
            </View>

            <Title>Costing Details</Title>
            <Head names={["Amount", "Per unit"]} />
            <Line name="Chick Cost" values={[f.chick_cost, f.chick_cost_per_unit]} />
            <Line name="Feed Cost" values={[f.feed_cost, f.feed_cost_per_unit]} />
            <Line name="Admin Cost" values={[f.admin_cost, f.admin_cost_per_unit]} />
            <Line name="Medicine Cost" values={[f.medicine_cost, f.medicine_cost_per_unit]} />
            <Line name="Total Cost" values={[f.total_cost, f.total_cost_per_unit]} strong />
            <Line name="Standard Production Cost" values={[f.standard_production_cost]} />
            <Line name="Actual Production Cost" values={[f.actual_production_cost]} />

            <Title>Rearing Charges</Title>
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

            <Title>Decentives</Title>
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
            <View style={local.line}>
              <Text style={local.name}>Remarks</Text>
              <View style={local.inputs}>
                <TextInput style={[local.field, local.figure]} value={remarks}
                           onChangeText={setRemarks} multiline accessibilityLabel="Remarks" />
              </View>
            </View>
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

const useLocal = makeStyles((colors) => ({
  paper: { backgroundColor: colors.surface },
  page: { padding: spacing.sm, paddingBottom: spacing.md, gap: 6 },
  line: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  name: { ...type.caption, color: colors.text, fontWeight: "700", textAlign: "right", width: "42%" },
  inputs: { flex: 1, minWidth: 0, flexDirection: "row", gap: 4 },
  head: { ...type.caption, color: colors.tint, fontWeight: "800", flex: 1, textAlign: "center" },
  hint: { ...type.body, color: colors.textMuted, textAlign: "center", padding: spacing.md },
  error: { ...type.caption, color: colors.danger },
}));

/** The shared web-look styles with this screen's own on top. */
function useStyles() {
  return { ...useWebStyles(), ...useLocal() };
}
