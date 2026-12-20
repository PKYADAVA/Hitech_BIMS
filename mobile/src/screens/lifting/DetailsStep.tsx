import React, { useEffect, useRef, useState } from "react";
import { Pressable, Text, View } from "react-native";

import { fetchStock, stockOf } from "@/api/lifting";
import { http } from "@/api/client";
import { getResource } from "@/api/resources";
import { Envelope, Row } from "@/api/types";
import { FormControl } from "@/components/form";
import { FormField } from "@/config/forms";
import { Header, HeaderErrors, OTHER } from "@/domain/lifting";
import { isLocked, LiftingDraft, patchDraft } from "@/domain/liftingDraft";
import { usePickerOptions } from "@/query/usePickerOptions";
import { makeStyles, radius, spacing, type } from "@/theme";
import { Fact, GREEN, LiftSection, Pair } from "./LiftingUi";

const F_DATE: FormField = { name: "date", label: "Challan Date", type: "date", required: true };
const F_FARM_PATH = "/broiler/farms/";
const F_FARM_KEYS = ["farm_name", "farm_code"];
const F_CUSTOMER: FormField = {
  name: "customer", label: "Buyer", type: "select", required: true,
  optionsPath: "/sales/customers/", optionLabelKeys: ["name", "code"], placeholder: "Select buyer",
};
const F_VEHICLE: FormField = { name: "vehicle", label: "Vehicle Number", type: "text", required: true };
const F_DRIVER: FormField = { name: "driver", label: "Driver Name", type: "text" };
const F_OTHER: FormField = { name: "supervisorOther", label: "Supervisor Name", type: "text", required: true };

interface BatchOption { id: number; name: string }

/**
 * Step 1 — the challan's header: where the birds come from, who takes them, on what.
 *
 * Field names and order follow the web Bird Sale page, since this becomes one. What the farm
 * decides is looked up from it (open batch, farmer, shed, birds available) the same way the
 * Bird Sale form does, and kept on the draft so it still reads with no signal.
 */
export function DetailsStep({ draft, update, errors, setErrors, batchCount }: {
  draft: LiftingDraft;
  /** How many open batches the chosen farm has, for the Start check: -1 when it could not be asked. */
  batchCount: React.MutableRefObject<number>;
  update: (f: (d: LiftingDraft) => LiftingDraft) => Promise<LiftingDraft | null>;
  errors: HeaderErrors;
  setErrors: (e: HeaderErrors) => void;
}) {
  const styles = useStyles();
  const locked = isLocked(draft);
  const h = draft.header;
  // Branch comes first: the farm list holds only the farms linked to the chosen branch.
  const [branchId, setBranchId] = useState("");
  const branches = usePickerOptions("/broiler/branches/", ["branch_name", "code"]);
  const farms = usePickerOptions(F_FARM_PATH, F_FARM_KEYS, (r) => !!branchId && String(r.branch) === branchId);
  const customers = usePickerOptions(F_CUSTOMER.optionsPath, F_CUSTOMER.optionLabelKeys);
  const employees = usePickerOptions("/hr/employees/?relieve=false", ["full_name"]);

  const [batches, setBatches] = useState<BatchOption[]>(
    h.batch ? [{ id: Number(h.batch), name: draft.labels.batch || "Current batch" }] : []);
  const [lookupFailed, setLookupFailed] = useState(false);
  const [farmerCode, setFarmerCode] = useState("");
  const asked = useRef("");

  const now = () => new Date().toISOString();
  const setHeader = (change: Partial<Header>, labels: Partial<LiftingDraft["labels"]> = {}) => {
    setErrors({});
    return update((d) => patchDraft(d, {
      header: { ...d.header, ...change }, labels: { ...d.labels, ...labels },
    }, now()));
  };

  const loadStock = async (farm: string, batch: string) => {
    try {
      const s = await fetchStock(farm, batch);
      await update((d) => patchDraft(d, {
        stock: stockOf(s),
        header: { ...d.header, batch: d.header.batch || (s.batch ? String(s.batch) : ""), shed: s.shed ? String(s.shed) : "" },
        labels: { ...d.labels, batch: s.batch_name || d.labels.batch, shed: s.shed_name },
      }, now()));
    } catch {
      // No signal: the last figures stay, and the panel says they may be old.
    }
  };

  /** Farm → its open batches, farmer, branch and the birds it can lift. */
  const onFarm = async (farmId: string) => {
    const label = farms.options.find((o) => o.value === farmId)?.label ?? "";
    asked.current = farmId;
    setBatches([]); setFarmerCode(""); setLookupFailed(false);
    batchCount.current = 0;
    await setHeader({ farm: farmId, batch: "", shed: "" },
      { farm: label, batch: "", shed: "", farmer: "" });
    if (!farmId) return;
    try {
      const [look, farm] = await Promise.all([
        http.get<Envelope<{ batches: BatchOption[]; farmer_name: string }>>(
          "/broiler/farm-lookup", { params: { farm: farmId } }),
        getResource<Row>("/broiler/farms/", farmId).catch(() => null),
      ]);
      if (asked.current !== farmId) return;               // they picked another while this was out
      const list = look.data.data.batches || [];
      batchCount.current = list.length;
      setBatches(list);
      setFarmerCode(String(farm?.farmer_label ?? ""));
      const only = list.length === 1 ? list[0] : null;
      await setHeader({ batch: only ? String(only.id) : "" },
        { batch: only?.name ?? "", farmer: look.data.data.farmer_name || String(farm?.farmer_label ?? "") });
      await loadStock(farmId, only ? String(only.id) : "");
    } catch {
      batchCount.current = -1;
      setLookupFailed(true);
    }
  };

  /** A different branch: a farm that is not in it is let go, with its batch and stock. */
  const onBranch = async (v: string) => {
    setBranchId(v);
    const farm = farms.rows.find((r) => String(r.id) === h.farm);
    if (h.farm && farm && String(farm.branch) !== v) await onFarm("");
  };

  // A resumed draft names a farm but not a branch, and a user with one branch has no choice to make.
  useEffect(() => {
    if (branchId) return;
    const farm = farms.rows.find((r) => String(r.id) === h.farm);
    if (h.farm && farm?.branch != null) setBranchId(String(farm.branch));
    else if (!h.farm && branches.options.length === 1) setBranchId(branches.options[0].value);
  }, [branchId, h.farm, farms.rows, branches.options]);

  const onBatch = async (batchId: string) => {
    const name = batches.find((b) => String(b.id) === batchId)?.name ?? "";
    await setHeader({ batch: batchId }, { batch: name });
    if (h.farm) await loadStock(h.farm, batchId);
  };

  // A draft opened with a farm already chosen (resume) refreshes its stock figures if it can.
  useEffect(() => {
    if (h.farm && !locked) void loadStock(h.farm, h.batch);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Customers and employees carry their names to the draft so the confirmation reads offline.
  const onCustomer = (v: string) => setHeader({ customer: v },
    { customer: customers.options.find((o) => o.value === v)?.label ?? "" });
  const onSupervisor = (v: string) => setHeader({ supervisor: v },
    { supervisor: v === OTHER ? "" : employees.options.find((o) => o.value === v)?.label ?? "" });

  const branchField: FormField = {
    name: "branch", label: "Branch", type: "select", required: true,
    options: branches.options, placeholder: "Select branch",
  };
  const farmField: FormField = {
    name: "farm", label: "Farm", type: "select", required: true,
    options: farms.options, placeholder: branchId ? "Select farm" : "Select a branch first",
  };
  const batchField: FormField = {
    name: "batch", label: "Batch", type: "select", required: true,
    options: batches.map((b) => ({ value: String(b.id), label: b.name })),
    placeholder: !h.farm ? "Select a farm first" : batches.length ? "Select batch"
      : lookupFailed ? "Chosen for you" : "No open batch",
  };
  const supervisorField: FormField = {
    name: "supervisor", label: "Weighment Supervisor", type: "select", required: true,
    options: [...employees.options, { value: OTHER, label: "Other — type a name" }],
  };
  const err = (k: keyof HeaderErrors) => errors[k];
  const available = draft.stock.available;

  return (
    <View pointerEvents={locked ? "none" : "auto"} style={locked ? { opacity: 0.7 } : undefined}>
      <LiftSection title="CHALLAN DETAILS" icon="file-document-outline">
        <Pair>
          <Fact label="Challan No." value={draft.challanNo ?? "Auto on save"} strong />
          <FormControl field={F_DATE} value={h.date} error={err("date")} onChange={(v) => setHeader({ date: v })} />
        </Pair>
        <Pair>
          <FormControl field={branchField} value={branchId} onChange={onBranch} />
          <FormControl field={farmField} value={h.farm} error={err("farm")} onChange={onFarm} />
        </Pair>
        <FormControl field={batchField} value={h.batch} error={err("batch")} onChange={onBatch} />
      </LiftSection>

      <LiftSection title="FARMER & BUYER" icon="account-multiple-outline">
        <Fact label="Farmer" value={draft.labels.farmer || farmerCode} />
        <View style={styles.toggle}>
          {(["customer", "farmer"] as const).map((t) => (
            <Pressable key={t} onPress={() => setHeader({ saleType: t, customer: t === "farmer" ? "" : h.customer })}
                       style={[styles.toggleBtn, h.saleType === t && styles.toggleOn]} accessibilityRole="button"
                       accessibilityState={{ selected: h.saleType === t }}>
              <Text style={[styles.toggleText, h.saleType === t && styles.toggleTextOn]}>
                {t === "customer" ? "Customer Sale" : "Farmer Sale"}
              </Text>
            </Pressable>
          ))}
        </View>
        {h.saleType === "customer" ? (
          <FormControl field={F_CUSTOMER} value={h.customer} error={err("customer")} onChange={onCustomer} />
        ) : (
          <Fact label="Buyer" value={`${draft.labels.farmer || "The farm's own farmer"} (buys back)`} />
        )}
      </LiftSection>

      <LiftSection title="VEHICLE DETAILS" icon="truck-outline">
        <Pair>
          <FormControl field={F_VEHICLE} value={h.vehicle} error={err("vehicle")}
                       onChange={(v) => setHeader({ vehicle: v.toUpperCase() })} />
          <FormControl field={F_DRIVER} value={h.driver} onChange={(v) => setHeader({ driver: v })} />
        </Pair>
        <FormControl field={supervisorField} value={h.supervisor} error={err("supervisor")} onChange={onSupervisor} />
        {h.supervisor === OTHER ? (
          <FormControl field={F_OTHER} value={h.supervisorOther} error={err("supervisorOther")}
                       onChange={(v) => setHeader({ supervisorOther: v }, { supervisor: v })} />
        ) : null}
      </LiftSection>

      <LiftSection title="STOCK AVAILABILITY" icon="warehouse">
        <View style={styles.stock}>
          <Text style={styles.stockLabel}>Available Batch Birds</Text>
          <Text style={styles.stockValue}>{available == null ? "—" : available.toLocaleString("en-IN")}</Text>
        </View>
        <Pair>
          <Fact label="Current Batch Age" value={draft.stock.ageDays == null ? "" : `${draft.stock.ageDays} days`} />
          <Fact label="Batch" value={draft.labels.batch} />
        </Pair>
        <Fact label="Farm" value={draft.labels.farm} />
        {lookupFailed || (h.farm && available == null) ? (
          <Text style={styles.note}>No signal — these figures are checked again when you are back online, and again when you post.</Text>
        ) : null}
      </LiftSection>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  toggle: { flexDirection: "row", gap: spacing.sm, marginVertical: spacing.xs },
  toggleBtn: {
    flex: 1, alignItems: "center", paddingVertical: spacing.sm, borderRadius: radius.pill,
    borderWidth: 1, borderColor: colors.borderStrong, backgroundColor: colors.surface,
  },
  toggleOn: { backgroundColor: GREEN, borderColor: GREEN },
  toggleText: { ...type.label, color: colors.textMuted },
  toggleTextOn: { color: "#fff" },
  stock: {
    flexDirection: "row", justifyContent: "space-between", alignItems: "center",
    backgroundColor: "#ecfdf5", borderRadius: radius.md, padding: spacing.md,
  },
  stockLabel: { ...type.label, color: "#14532d" },
  stockValue: { ...type.h2, color: GREEN },
  note: { ...type.caption, color: colors.textMuted, marginTop: spacing.xs },
}));
