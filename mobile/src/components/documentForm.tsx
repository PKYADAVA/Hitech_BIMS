/**
 * The pieces of a sale-side document screen (Delivery Challan, Chick Sale):
 * folding sections, labelled boxes, the searchable picker, the customer's
 * balance and shipping addresses, item stock, and the Cancel / Save bar.
 */
import React, { useCallback, useEffect, useRef, useState } from "react";
import { FlatList, KeyboardTypeOptions, Modal, Pressable, Text, TextInput, View } from "react-native";
import { SafeAreaView, useSafeAreaInsets } from "react-native-safe-area-context";

import { http } from "@/api/client";
import { stockTransferStock } from "@/api/lookups";
import { listResource } from "@/api/resources";
import { Envelope } from "@/api/types";
import { AppIcon, IconName } from "@/components/AppIcon";
import { DatePicker } from "@/components/DatePicker";
import { KeyboardAwareScrollView } from "@/components/KeyboardAwareScrollView";
import { SearchBar } from "@/components/ui";
import { composeAddress, parseAddress } from "@/domain/deliveryChallan";
import { usePermissionsStore } from "@/store/permissionsStore";
import { makeStyles, radius, spacing, type, useTheme, withAlpha } from "@/theme";
import { notify } from "@/ui/confirm";

export interface Customer {
  id: number; name: string; mobile: string; address: string; state: string; gstin: string;
}
export interface ItemInfo { id: number; code: string; name: string; hsn: string; unit: string }
/** What both forms are filled from. */
export interface PartyData {
  warehouses: { id: number; name: string }[];
  customers: Customer[];
  items: ItemInfo[];
  terms: { name: string; condition: string }[];
  states: string[];
}
export interface Option {
  value: string; label: string;
  /** A second line under the name, searched as well. */
  detail?: string;
  /** A short note beside the name, e.g. that it is already on the document. */
  tag?: string;
}

export const rupees = (n: number) =>
  `₹ ${n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
export const plain = (n: number) =>
  n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export const customerOptions = (customers: Customer[]): Option[] =>
  customers.map((c) => ({
    value: String(c.id), label: c.mobile ? `${c.name} — ${c.mobile}` : c.name,
  }));

export const itemOptions = (items: ItemInfo[], taken: string[], tag: string): Option[] =>
  items.map((it) => ({
    value: String(it.id),
    label: it.name,
    detail: [it.code, it.unit && `UOM: ${it.unit}`, it.hsn && `HSN: ${it.hsn}`]
      .filter(Boolean).join("  |  "),
    tag: taken.includes(String(it.id)) ? tag : undefined,
  }));

/* ------------------------------ small pieces ----------------------------- */

export function Section({ number, icon, title, open, onToggle, action, children }: {
  number: number; icon: IconName; title: string; open: boolean; onToggle: () => void;
  action?: React.ReactNode; children: React.ReactNode;
}) {
  const styles = useDocumentStyles();
  const { colors } = useTheme();
  return (
    <View style={styles.section}>
      <Pressable
        style={styles.sectionBar} onPress={onToggle}
        accessibilityRole="button" accessibilityState={{ expanded: open }}
      >
        <AppIcon name={icon} size={20} color={colors.tint} />
        <Text style={styles.sectionTitle} numberOfLines={1}>{`${number}. ${title}`}</Text>
        {action}
        <AppIcon name={open ? "chevron-up" : "chevron-down"} size={22} color={colors.text} />
      </Pressable>
      {open ? <View style={styles.sectionBody}>{children}</View> : null}
    </View>
  );
}

/** A box with its icon on the left and its name above what is in it. */
export function Box({ icon, label, required, right, onPress, children }: {
  icon?: IconName; label: string; required?: boolean; right?: IconName;
  onPress?: () => void; children: React.ReactNode;
}) {
  const styles = useDocumentStyles();
  const { colors } = useTheme();
  const inside = (
    <>
      {icon ? <AppIcon name={icon} size={18} color={colors.textMuted} /> : null}
      <View style={styles.boxMiddle}>
        <Text style={styles.boxLabel} numberOfLines={1}>
          {label}{required ? <Text style={styles.star}> *</Text> : null}
        </Text>
        {children}
      </View>
      {right ? <AppIcon name={right} size={18} color={colors.text} /> : null}
    </>
  );
  // Only a box that opens something is a button: one holding a text input must
  // not be a disabled button around it.
  return onPress ? (
    <Pressable style={styles.box} onPress={onPress} accessibilityLabel={label}>{inside}</Pressable>
  ) : (
    <View style={styles.box}>{inside}</View>
  );
}

export function TextBox({ icon, label, value, onChange, placeholder, numeric, keyboard, prefix, maxLength, required }: {
  icon?: IconName; label: string; value: string; onChange: (v: string) => void;
  placeholder?: string; numeric?: boolean; keyboard?: KeyboardTypeOptions;
  prefix?: string; maxLength?: number; required?: boolean;
}) {
  const styles = useDocumentStyles();
  const { colors } = useTheme();
  return (
    <Box icon={icon} label={label} required={required}>
      <View style={styles.inputRow}>
        {prefix ? <Text style={styles.value}>{prefix}</Text> : null}
        <TextInput
          style={styles.input} value={value} onChangeText={onChange} placeholder={placeholder}
          placeholderTextColor={colors.textFaint} maxLength={maxLength}
          keyboardType={keyboard ?? (numeric ? "decimal-pad" : "default")}
          selectTextOnFocus={numeric} accessibilityLabel={label}
        />
      </View>
    </Box>
  );
}

export function DateBox({ label, value, onChange, required }: {
  label: string; value: string; onChange: (v: string) => void; required?: boolean;
}) {
  const styles = useDocumentStyles();
  const [open, setOpen] = useState(false);
  return (
    <View style={styles.cell}>
      <Box icon="calendar-blank-outline" label={label} required={required} onPress={() => setOpen(true)}>
        <Text style={value ? styles.value : styles.placeholder}>
          {value ? value.split("-").reverse().join("-") : "dd-mm-yyyy"}
        </Text>
      </Box>
      {open ? (
        <DatePicker value={value} onPick={(picked) => { setOpen(false); if (picked) onChange(picked); }} />
      ) : null}
    </View>
  );
}

/** A searchable list to choose one thing from. */
export function PickSheet({ title, options, value, onPick, onClose }: {
  title: string; options: Option[]; value: string;
  onPick: (value: string) => void; onClose: () => void;
}) {
  const styles = useDocumentStyles();
  const { colors } = useTheme();
  const [query, setQuery] = useState("");
  const wanted = query.trim().toLowerCase();
  const shown = wanted
    ? options.filter((o) => `${o.label} ${o.detail ?? ""}`.toLowerCase().includes(wanted))
    : options;
  return (
    <Modal visible animationType="slide" onRequestClose={onClose}>
      <SafeAreaView style={styles.sheet} edges={["top", "bottom"]}>
        <View style={styles.sheetHead}>
          <Text style={styles.sheetTitle}>{title}</Text>
          <Pressable onPress={onClose} hitSlop={12}><Text style={styles.sheetClose}>Close</Text></Pressable>
        </View>
        <View style={styles.sheetSearch}>
          <SearchBar value={query} onChangeText={setQuery} placeholder={`Search ${title}`} />
        </View>
        <FlatList
          data={shown} keyExtractor={(o) => o.value} keyboardShouldPersistTaps="handled"
          ListEmptyComponent={<Text style={styles.empty}>Nothing to choose.</Text>}
          renderItem={({ item }) => (
            <Pressable
              style={[styles.option, item.value === value && styles.optionChosen]}
              onPress={() => { onPick(item.value); onClose(); }}
              accessibilityRole="button" accessibilityState={{ selected: item.value === value }}
            >
              <View style={styles.boxMiddle}>
                <Text style={item.detail ? styles.itemName : styles.value}>{item.label}</Text>
                {item.detail ? <Text style={styles.boxLabel}>{item.detail}</Text> : null}
              </View>
              {item.tag ? <Text style={styles.tag}>{item.tag}</Text> : null}
              {item.value === value ? <AppIcon name="check" size={18} color={colors.tint} /> : null}
            </Pressable>
          )}
        />
      </SafeAreaView>
    </Modal>
  );
}

/** What the customer owes, in red once past the credit limit. */
export function LedgerBalance({ balance, label = "Ledger Balance" }: {
  balance: Balance | null; label?: string;
}) {
  const styles = useDocumentStyles();
  const over = Number(balance?.limit_exceeded) > 0;
  return (
    <View style={[styles.balance, over && styles.balanceOver]}>
      <Text style={styles.boxLabel}>{label}</Text>
      <Text style={[styles.balanceValue, over && styles.star]} numberOfLines={1}>
        {balance?.label ? `₹ ${balance.label}` : "—"}
      </Text>
      {over ? <Text style={styles.overText}>Over limit</Text> : null}
    </View>
  );
}

export function DocumentFooter({ saving, propose, saveLabel = "Save", onCancel, onSave, onPrint, printLabel = "Print" }: {
  saving: boolean; propose: boolean; saveLabel?: string; onCancel: () => void; onSave: () => void;
  /** Prints the saved document; left out where there is nothing saved to print or no right to. */
  onPrint?: () => void;
  /** What that button says: Preview on a page not yet saved. */
  printLabel?: string;
}) {
  const styles = useDocumentStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  return (
    <View style={[styles.footer, { paddingBottom: Math.max(insets.bottom, spacing.sm) }]}>
      <Pressable style={[styles.footButton, styles.cancel]} onPress={onCancel}>
        <AppIcon name="close" size={18} color={colors.tint} />
        <Text style={styles.cancelText}>Cancel</Text>
      </Pressable>
      {onPrint ? (
        <Pressable style={[styles.footButton, styles.cancel]} onPress={onPrint} disabled={saving}
                   accessibilityRole="button" accessibilityLabel={printLabel}>
          <AppIcon name={printLabel === "Print" ? "printer-outline" : "eye-outline"} size={18} color={colors.tint} />
          <Text style={styles.cancelText}>{printLabel}</Text>
        </Pressable>
      ) : null}
      <Pressable style={[styles.footButton, styles.save, saving && styles.busy]} onPress={onSave} disabled={saving}>
        <AppIcon name="content-save-outline" size={18} color="#fff" />
        <Text style={styles.saveText}>
          {saving ? (propose ? "Sending…" : "Saving…") : propose ? "Send for approval" : saveLabel}
        </Text>
      </Pressable>
    </View>
  );
}

/* ------------------------------- item stock ------------------------------ */

/** Stock of each chosen item at the Stock Point on the document's date. */
export function useItemStock(warehouse: string, date: string, items: string[]) {
  const [stock, setStock] = useState<Record<string, string>>({});
  const wanted = items.filter(Boolean).join(",");
  useEffect(() => {
    if (!warehouse || !wanted) return;
    for (const item of new Set(wanted.split(","))) {
      const key = `${warehouse}:${item}:${date}`;
      stockTransferStock("warehouse", warehouse, item, date)
        .then((found) => setStock((cur) => ({ ...cur, [key]: found })))
        .catch(() => {});
    }
  }, [warehouse, date, wanted]);
  return (item: string): string | undefined => stock[`${warehouse}:${item}:${date}`];
}

/* ------------------------ balance and addresses -------------------------- */

interface Address {
  id: number; label: string; address: string; contact_person: string; mobile: string;
  is_default: boolean;
}
export interface Balance { label: string; limit_exceeded: string; credit_limit: string }
interface AddressDraft {
  id: number | null; street: string; city: string; state: string; pincode: string;
  contact_person: string; mobile: string; is_default: boolean;
}

/** Saving an address is the same call from every form that offers it. */
const ADDRESS_PATH = "/hatchery/delivery-challan-form/addresses";

/**
 * The chosen customer's ledger balance and shipping addresses. `onAddress`
 * puts the chosen address on the document.
 */
export function useCustomerShipping(
  customer: Customer | undefined, onAddress: (address: string) => void,
) {
  const canTab = usePermissionsStore((s) => s.canTabAction);
  const [addresses, setAddresses] = useState<Address[]>([]);
  const [addressId, setAddressId] = useState("");
  const [draft, setDraft] = useState<AddressDraft | null>(null);
  const [balance, setBalance] = useState<Balance | null>(null);
  const [saving, setSaving] = useState(false);
  /** The address a saved document carries is kept until the customer changes. */
  const keepAddress = useRef("");
  const put = useRef(onAddress);
  put.current = onAddress;

  const apply = useCallback((found: Address | undefined, billing: string) => {
    setAddressId(found ? String(found.id) : "");
    put.current(found ? found.address : billing);
  }, []);

  /** The customer's saved addresses, choosing one as the web does. */
  const load = useCallback(async (customerId: string, billing: string, prefer?: number) => {
    let list: Address[] = [];
    try {
      list = (await listResource<Address>(
        "/sales/shipping-addresses/", { customer: customerId, page_size: 100 })).items;
    } catch {
      // Without Customer access there are none to show; the billing address stands.
    }
    setAddresses(list);
    const kept = keepAddress.current;
    const found = list.find((a) => a.id === prefer) ?? list.find((a) => a.address === kept)
      ?? (kept ? undefined : list.find((a) => a.is_default) ?? list[0]);
    if (found || !kept) apply(found, billing);
  }, [apply]);

  useEffect(() => {
    if (!customer) return;
    let current = true;
    setBalance(null);
    http.get<Envelope<Balance>>("/sales/customer-balance", { params: { customer: customer.id } })
      .then((r) => { if (current) setBalance(r.data.data); })
      .catch(() => {});
    load(String(customer.id), customer.address);
    return () => { current = false; };
  }, [customer?.id, load]);

  const open = (existing: Address | undefined) => {
    const parts = parseAddress(existing?.address ?? customer?.address ?? "");
    setDraft({
      id: existing?.id ?? null, ...parts,
      contact_person: existing?.contact_person ?? "",
      mobile: existing?.mobile ?? customer?.mobile ?? "",
      is_default: existing?.is_default ?? false,
    });
  };

  const save = async () => {
    if (!draft || !customer) return;
    const address = composeAddress(draft.street, draft.city, draft.state, draft.pincode);
    if (!address) return notify("Address needed", "Enter the street address.");
    const body = {
      label: address.slice(0, 100), address, contact_person: draft.contact_person,
      mobile: draft.mobile, is_default: draft.is_default,
    };
    setSaving(true);
    try {
      const base = `${ADDRESS_PATH}/${customer.id}`;
      const saved = draft.id
        ? await http.put(`${base}/${draft.id}`, body)
        : await http.post<Envelope<{ id: number }>>(base, body);
      keepAddress.current = "";
      await load(
        String(customer.id), customer.address, draft.id ?? (saved.data as Envelope<{ id: number }>).data.id);
      setDraft(null);
    } catch (e) {
      await notify("Could not save the address", (e as { message?: string })?.message ?? "Please try again.");
    } finally {
      setSaving(false);
    }
  };

  const options: Option[] = [
    ...addresses.map((a) => ({ value: String(a.id), label: a.address })),
    ...(customer?.address
      ? [{ value: "billing", label: `Billing Address — ${customer.address}` }] : []),
  ];

  return {
    balance, addressId, options, draft, setDraft, saving, save, keepAddress,
    chosen: addresses.find((a) => String(a.id) === addressId),
    mayAdd: !!customer && canTab("customer", "add"),
    mayEdit: !!customer && !!addressId && canTab("customer", "edit"),
    add: () => open(undefined),
    edit: () => open(addresses.find((a) => String(a.id) === addressId)),
    pick: (value: string) => {
      keepAddress.current = "";
      apply(addresses.find((a) => String(a.id) === value), customer?.address ?? "");
    },
    /** Forget the last customer's addresses when another is chosen. */
    reset: () => {
      keepAddress.current = "";
      setAddresses([]);
      setAddressId("");
    },
  };
}

/** The add / edit sheet for the draft held by `useCustomerShipping`. */
export function AddressSheet({ shipping, states }: {
  shipping: ReturnType<typeof useCustomerShipping>; states: string[];
}) {
  const styles = useDocumentStyles();
  const { colors } = useTheme();
  const [picking, setPicking] = useState(false);
  const { draft, setDraft, saving, save } = shipping;
  if (!draft) return null;
  const set = (key: keyof AddressDraft) => (v: string) => setDraft({ ...draft, [key]: v });
  const close = () => setDraft(null);
  return (
    <Modal visible animationType="slide" onRequestClose={close}>
      <SafeAreaView style={styles.sheet} edges={["top", "bottom"]}>
        <View style={styles.sheetHead}>
          <Text style={styles.sheetTitle}>{draft.id ? "Edit Shipping Address" : "Add Shipping Address"}</Text>
          <Pressable onPress={close} hitSlop={12}><Text style={styles.sheetClose}>Close</Text></Pressable>
        </View>
        <KeyboardAwareScrollView contentContainerStyle={styles.sheetBody}>
          <TextBox label="Street Address" value={draft.street} onChange={set("street")} />
          <Box label="State" right="menu-down" onPress={() => setPicking(true)}>
            <Text style={draft.state ? styles.value : styles.placeholder}>{draft.state || "Select State"}</Text>
          </Box>
          <TextBox label="City" value={draft.city} onChange={set("city")} />
          <TextBox label="Pincode" value={draft.pincode} onChange={set("pincode")} keyboard="number-pad" maxLength={10} />
          <TextBox label="Contact Person" value={draft.contact_person} onChange={set("contact_person")} />
          <TextBox label="Mobile" value={draft.mobile} onChange={set("mobile")} keyboard="phone-pad" maxLength={15} />
          <Pressable
            style={styles.check} onPress={() => setDraft({ ...draft, is_default: !draft.is_default })}
            accessibilityRole="checkbox" accessibilityState={{ checked: draft.is_default }}
          >
            <AppIcon
              name={draft.is_default ? "checkbox-marked" : "checkbox-blank-outline"}
              size={22} color={colors.tint}
            />
            <Text style={styles.value}>Set as default shipping address</Text>
          </Pressable>
          <Pressable style={[styles.footButton, styles.save, saving && styles.busy]} onPress={save} disabled={saving}>
            <Text style={styles.saveText}>{saving ? "Saving…" : "Save Address"}</Text>
          </Pressable>
        </KeyboardAwareScrollView>
        {picking ? (
          <PickSheet
            title="State" value={draft.state} options={states.map((s) => ({ value: s, label: s }))}
            onPick={set("state")} onClose={() => setPicking(false)}
          />
        ) : null}
      </SafeAreaView>
    </Modal>
  );
}

/* --------------------------------- styles -------------------------------- */

export const useDocumentStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  body: { padding: spacing.sm, paddingBottom: spacing.md, gap: spacing.sm },
  register: { alignItems: "center", paddingHorizontal: spacing.xs },
  registerText: { ...type.caption, color: colors.onDark },
  section: { backgroundColor: colors.surface, borderRadius: radius.md, overflow: "hidden" },
  sectionBar: {
    flexDirection: "row", alignItems: "center", gap: spacing.sm,
    paddingHorizontal: spacing.sm, minHeight: 44, borderRadius: radius.md,
    backgroundColor: withAlpha(colors.tint, 0.22),
  },
  sectionTitle: { ...type.title, color: colors.text, flex: 1 },
  sectionBody: { padding: spacing.xs, gap: spacing.xs },
  row: { flexDirection: "row", gap: spacing.xs, alignItems: "stretch" },
  cell: { flex: 1, minWidth: 0 },
  wide: { flex: 2, minWidth: 0 },
  box: {
    flexDirection: "row", alignItems: "center", gap: spacing.xs, minHeight: 50,
    borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm,
    paddingHorizontal: spacing.sm, paddingVertical: 4,
  },
  boxMiddle: { flex: 1, minWidth: 0 },
  boxLabel: { ...type.caption, color: colors.textMuted },
  star: { color: colors.danger },
  value: { ...type.body, color: colors.text },
  placeholder: { ...type.body, color: colors.textFaint },
  inputRow: { flexDirection: "row", alignItems: "center", gap: spacing.xs },
  input: { ...type.body, color: colors.text, flex: 1, minWidth: 0, padding: 0 },
  balance: {
    flex: 1, minWidth: 0, justifyContent: "center", paddingHorizontal: spacing.sm,
    borderRadius: radius.sm, backgroundColor: colors.successLight,
  },
  balanceOver: { backgroundColor: colors.dangerLight },
  balanceValue: { ...type.title, color: colors.text },
  overText: { ...type.caption, color: colors.danger },
  iconButton: {
    width: 46, alignItems: "center", justifyContent: "center",
    borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm,
  },
  addItem: {
    flexDirection: "row", alignItems: "center", gap: 4, backgroundColor: colors.tint,
    borderRadius: radius.sm, paddingHorizontal: spacing.sm, paddingVertical: 6,
  },
  addItemText: { ...type.caption, color: "#fff", fontWeight: "800" },
  line: {
    gap: spacing.xs, padding: spacing.xs, borderRadius: radius.sm,
    borderWidth: 1, borderColor: colors.border,
  },
  lineHead: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  lineTitle: { ...type.title, color: colors.text, flex: 1 },
  badge: {
    width: 34, height: 34, borderRadius: radius.sm, alignItems: "center", justifyContent: "center",
    backgroundColor: withAlpha(colors.warning, 0.18),
  },
  badgeText: { ...type.title, color: colors.text },
  itemSelect: {
    flex: 1, minWidth: 0, flexDirection: "row", alignItems: "center", gap: spacing.sm,
    minHeight: 56, paddingHorizontal: spacing.sm, paddingVertical: 4,
    borderRadius: radius.sm, borderWidth: 1, borderColor: colors.tint,
    backgroundColor: withAlpha(colors.tint, 0.06),
  },
  itemSelectWide: { flex: 2.4 },
  itemSelectEmpty: { borderStyle: "dashed" },
  itemName: { ...type.title, color: colors.text },
  basis: { flex: 1, justifyContent: "center", gap: 4, paddingLeft: spacing.sm },
  basisRow: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: spacing.md },
  radio: { flexDirection: "row", alignItems: "center", gap: spacing.xs },
  lineTotal: {
    flexDirection: "row", justifyContent: "flex-end", alignItems: "center", gap: spacing.sm,
    padding: spacing.xs, borderRadius: radius.sm, backgroundColor: withAlpha(colors.warning, 0.14),
  },
  lineTotalLabel: { ...type.body, color: colors.text, fontWeight: "700" },
  lineTotalValue: { ...type.title, color: colors.text, fontWeight: "800" },
  addRow: {
    flexDirection: "row", alignItems: "center", justifyContent: "center", gap: spacing.xs,
    minHeight: 44, borderRadius: radius.sm, borderWidth: 1, borderColor: colors.tint,
    borderStyle: "dashed",
  },
  addRowText: { ...type.body, color: colors.tint, fontWeight: "800" },
  panel: {
    borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm,
    paddingHorizontal: spacing.sm,
  },
  summary: {
    borderRadius: radius.sm, borderWidth: 1, borderColor: colors.success,
    backgroundColor: colors.successLight, padding: spacing.sm, gap: spacing.xs,
  },
  summaryTitle: { ...type.title, color: colors.text },
  summaryGrid: { flexDirection: "row", flexWrap: "wrap", rowGap: spacing.xs },
  summaryCell: { width: "50%", paddingRight: spacing.sm },
  totalRow: {
    flexDirection: "row", alignItems: "center", justifyContent: "space-between",
    gap: spacing.sm, minHeight: 38,
  },
  totalValue: { ...type.title, color: colors.text },
  discountInput: { flex: 0, minWidth: 110, textAlign: "right" },
  terms: {
    ...type.body, color: colors.text, minHeight: 64, textAlignVertical: "top",
    borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm, padding: spacing.sm,
  },
  grow: { flexGrow: 1 },
  grand: {
    flexDirection: "row", justifyContent: "space-between", alignItems: "center",
    backgroundColor: colors.success, borderRadius: radius.sm, padding: spacing.md,
  },
  grandText: { ...type.title, color: "#fff", fontWeight: "800" },
  footer: {
    flexDirection: "row", gap: spacing.sm, paddingHorizontal: spacing.sm, paddingTop: spacing.sm,
    borderTopWidth: 1, borderTopColor: colors.border, backgroundColor: colors.surface,
  },
  footButton: {
    flex: 1, minHeight: 48, borderRadius: radius.md,
    flexDirection: "row", alignItems: "center", justifyContent: "center", gap: spacing.xs,
  },
  cancel: { borderWidth: 1, borderColor: colors.tint },
  cancelText: { ...type.title, color: colors.tint },
  save: { backgroundColor: colors.success },
  saveText: { ...type.title, color: "#fff" },
  busy: { opacity: 0.6 },
  sheet: { flex: 1, backgroundColor: colors.bg },
  sheetHead: {
    flexDirection: "row", alignItems: "center", justifyContent: "space-between",
    padding: spacing.md,
  },
  sheetTitle: { ...type.title, color: colors.text },
  sheetClose: { ...type.body, color: colors.tint, fontWeight: "700" },
  sheetSearch: { paddingHorizontal: spacing.md, paddingBottom: spacing.sm },
  sheetBody: { padding: spacing.md, gap: spacing.sm },
  option: {
    flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm,
    paddingHorizontal: spacing.md, paddingVertical: spacing.xs, minHeight: 52,
    borderBottomWidth: 1, borderBottomColor: colors.border,
  },
  optionChosen: { backgroundColor: withAlpha(colors.tint, 0.1) },
  tag: { ...type.caption, color: colors.tint, fontWeight: "700" },
  check: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  empty: { ...type.body, color: colors.textMuted, textAlign: "center", padding: spacing.lg },
  error: { ...type.body, color: colors.danger, textAlign: "center", padding: spacing.lg },
}));
