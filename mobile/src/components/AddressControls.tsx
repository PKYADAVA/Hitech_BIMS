/**
 * Addresses as the website's party pages take them: the billing address in a box that opens a
 * pop-up, and the delivery addresses behind "Change Shipping Address".
 */
import React, { useEffect, useState } from "react";
import { KeyboardAvoidingView, Modal, Pressable, ScrollView, Text, View } from "react-native";

import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import { AppIcon } from "@/components/AppIcon";
import { FormControl } from "@/components/form";
import { Button } from "@/components/ui";
import type { FormField } from "@/config/forms";
import {
  composeAddress, parseComposedAddress, ShippingAddress, shownAddress, withDefault,
} from "@/domain/shippingAddress";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";
import { confirm } from "@/ui/confirm";

type Option = { value: string; label: string };

function Popup({ title, onClose, children, footer }: {
  title: string; onClose: () => void; children: React.ReactNode; footer: React.ReactNode;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  return (
    <Modal visible transparent animationType="fade" statusBarTranslucent onRequestClose={onClose}>
      <KeyboardAvoidingView style={styles.dim} behavior="padding">
        <View style={styles.popup}>
          <View style={styles.head}>
            <Text style={styles.headText}>{title}</Text>
            <Pressable onPress={onClose} hitSlop={10} accessibilityRole="button" accessibilityLabel="Close">
              <AppIcon name="close" size={22} color={colors.textMuted} />
            </Pressable>
          </View>
          <ScrollView style={styles.body} keyboardShouldPersistTaps="handled">{children}</ScrollView>
          <View style={styles.foot}>{footer}</View>
        </View>
      </KeyboardAvoidingView>
    </Modal>
  );
}

const Half = ({ children }: { children: React.ReactNode }) => <View style={{ flex: 1 }}>{children}</View>;

/** The web's address boxes: Street, State, Pincode, City, and for delivery, who to ask for. */
function AddressForm({ title, saveTitle, start, delivery, states, onCancel, onSave }: {
  title: string;
  saveTitle: string;
  start: Partial<ShippingAddress> & { address: string };
  delivery?: boolean;
  states: Option[];
  onCancel: () => void;
  onSave: (entry: Omit<ShippingAddress, "id" | "label">) => void;
}) {
  const styles = useStyles();
  const [values, setValues] = useState<Record<string, string>>(() => {
    const p = parseComposedAddress(start.address, states.map((s) => s.value));
    return {
      street: p.street, state: p.state, pincode: p.pincode, city: p.city,
      contact_person: start.contact_person ?? "", mobile: start.mobile ?? "",
      is_default: start.is_default ? "true" : "false",
    };
  });
  const [error, setError] = useState<string>();
  const box = (field: FormField) => (
    <FormControl field={field} value={values[field.name]} values={values}
                 error={field.name === "street" ? error : undefined}
                 onChange={(v) => setValues((cur) => ({ ...cur, [field.name]: v }))} />
  );
  const save = () => {
    if (!values.street.trim()) return setError("Street address is required.");
    onSave({
      address: composeAddress(values.street, values.city, values.state, values.pincode),
      contact_person: values.contact_person, mobile: values.mobile,
      is_default: values.is_default === "true",
    });
  };

  return (
    <Popup title={title} onClose={onCancel} footer={
      <>
        <Half><Button title="Cancel" variant="ghost" onPress={onCancel} /></Half>
        <Half><Button title={saveTitle} onPress={save} /></Half>
      </>
    }>
      {box({ name: "street", label: "Street Address", type: "textarea", required: true })}
      <View style={styles.row}>
        <Half>{box({ name: "state", label: "State", type: "select", options: states, placeholder: "Enter State" })}</Half>
        <Half>{box({ name: "pincode", label: "Pincode", type: "text" })}</Half>
      </View>
      {box({ name: "city", label: "City", type: "text" })}
      {delivery ? (
        <>
          <View style={styles.row}>
            <Half>{box({ name: "contact_person", label: "Contact Person", type: "text" })}</Half>
            <Half>{box({ name: "mobile", label: "Mobile", type: "text" })}</Half>
          </View>
          {box({ name: "is_default", label: "Set as default shipping address", type: "boolean" })}
        </>
      ) : null}
    </Popup>
  );
}

function Labelled({ field, error, children }: { field: FormField; error?: string; children: React.ReactNode }) {
  const styles = useStyles();
  const { colors } = useTheme();
  return (
    <View style={styles.field}>
      <Text style={styles.label}>
        {field.label}
        {field.required ? <Text style={{ color: colors.danger }}> *</Text> : null}
      </Text>
      {children}
      {error ? <Text style={styles.error}>{error}</Text> : null}
    </View>
  );
}

export function BillingAddressBox({ field, value, error, onChange }: {
  field: FormField; value: string; error?: string; onChange: (v: string) => void;
}) {
  const styles = useStyles();
  const [open, setOpen] = useState(false);
  return (
    <Labelled field={field} error={error}>
      <Pressable style={styles.box} onPress={() => setOpen(true)}
                 accessibilityRole="button" accessibilityLabel={field.label}>
        <Text style={value ? styles.text : styles.muted}>{value || "No billing address added."}</Text>
      </Pressable>
      {open ? (
        <AddressForm title="Edit Billing Address" saveTitle="Save" start={{ address: value }}
                     states={field.options ?? []} onCancel={() => setOpen(false)}
                     onSave={(entry) => { onChange(entry.address); setOpen(false); }} />
      ) : null}
    </Labelled>
  );
}

function AddressText({ entry }: { entry: ShippingAddress }) {
  const styles = useStyles();
  const who = [entry.contact_person, entry.mobile].filter(Boolean).join(" - ");
  return (
    <View style={{ flex: 1 }}>
      {entry.is_default ? <Text style={styles.badge}>Default</Text> : null}
      <Text style={styles.text}>{entry.address}</Text>
      {who ? <Text style={styles.muted}>{who}</Text> : null}
    </View>
  );
}

const parse = (value: string): ShippingAddress[] => {
  try {
    return value ? JSON.parse(value) : [];
  } catch {
    return [];
  }
};

/**
 * A customer's delivery addresses. While the customer is being added they are kept in the form and
 * saved with it; for a saved one (`ownerId`) each change is saved at once, as the web page does.
 */
export function ShippingAddresses({ field, billing, value, ownerId, states, onChange }: {
  field: FormField; billing: string; value: string; ownerId?: number; states: Option[];
  onChange: (v: string) => void;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  const [saved, setSaved] = useState<ShippingAddress[]>([]);
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<ShippingAddress | "new" | null>(null);
  const [picked, setPicked] = useState<ShippingAddress["id"] | undefined>();
  const [error, setError] = useState<string>();
  const list = ownerId ? saved : parse(value);
  const path = field.listPath!;

  const load = async () => {
    const { data } = await http.get<Envelope<ShippingAddress[]>>(path, {
      params: { [field.ownerParam!]: ownerId, page_size: 100 },
    });
    setSaved(data.data);
    return data.data;
  };
  useEffect(() => {
    if (ownerId) load().catch(() => setError("The saved addresses could not be read. Check the signal."));
  }, [ownerId]);

  /** A change to a saved customer, made at once; says so if it did not go. */
  const send = async (work: () => Promise<unknown>) => {
    setError(undefined);
    try {
      await work();
      return await load();
    } catch (e) {
      setError((e as Error)?.message || "Could not save the address.");
      return undefined;
    }
  };

  const save = async (entry: Omit<ShippingAddress, "id" | "label">) => {
    const whole = { ...entry, label: entry.address.slice(0, 100) };
    const current = editing !== "new" ? editing : null;
    setEditing(null);
    if (ownerId) {
      await send(() => (current
        ? http.patch(`${path}${current.id}/`, whole)
        : http.post(path, { ...whole, [field.ownerParam!]: ownerId })));
      return;
    }
    const id = current ? current.id : `local-${Date.now()}`;
    const next = current
      ? list.map((a) => (a.id === id ? { ...whole, id } : a))
      : [...list, { ...whole, id }];
    onChange(JSON.stringify(entry.is_default ? withDefault(next, id) : next));
    setPicked(id);
  };

  const remove = async (entry: ShippingAddress) => {
    if (!(await confirm({ title: "Delete", message: "Delete this shipping address?",
                          confirmLabel: "Delete", destructive: true }))) return;
    if (ownerId) await send(() => http.delete(`${path}${entry.id}/`));
    else onChange(JSON.stringify(list.filter((a) => a.id !== entry.id)));
  };

  const done = async () => {
    setOpen(false);
    if (picked === undefined || !list.some((a) => a.id === picked)) return;
    if (!ownerId) onChange(JSON.stringify(withDefault(list, picked)));
    else if (shownAddress(list)?.id !== picked) await send(() => http.patch(`${path}${picked}/`, { is_default: true }));
  };

  // With none of its own, delivery goes to the billing address.
  const shown = shownAddress(list)
    ?? (billing ? { id: "billing", label: "", address: billing, contact_person: "", mobile: "", is_default: true } : undefined);

  return (
    <Labelled field={field} error={error}>
      <View style={styles.box}>
        {shown ? <AddressText entry={shown} /> : <Text style={styles.muted}>No shipping address selected.</Text>}
        <Pressable style={styles.change} accessibilityRole="button"
                   onPress={() => { setPicked(shownAddress(list)?.id); setOpen(true); }}>
          <Text style={styles.link}>Change Shipping Address</Text>
        </Pressable>
      </View>

      {open && !editing ? (
        <Popup title="Change Shipping Address" onClose={() => setOpen(false)} footer={
          <>
            <Half><Button title="Cancel" variant="ghost" onPress={() => setOpen(false)} /></Half>
            <Half><Button title="Done" onPress={done} /></Half>
          </>
        }>
          <Pressable style={styles.add} onPress={() => setEditing("new")} accessibilityRole="button">
            <AppIcon name="plus" size={18} color={colors.tint} />
            <Text style={styles.link}>Add New Address</Text>
          </Pressable>
          {error ? <Text style={styles.error}>{error}</Text> : null}
          {list.length ? list.map((a) => (
            <View key={a.id} style={styles.entry}>
              <Pressable onPress={() => setPicked(a.id)} hitSlop={8} accessibilityRole="radio"
                         accessibilityState={{ checked: picked === a.id }} accessibilityLabel="Select">
                <AppIcon name={picked === a.id ? "radiobox-marked" : "radiobox-blank"} size={22}
                         color={picked === a.id ? colors.tint : colors.textMuted} />
              </Pressable>
              <AddressText entry={a} />
              <Pressable onPress={() => setEditing(a)} hitSlop={8} accessibilityRole="button" accessibilityLabel="Edit">
                <AppIcon name="pencil-outline" size={20} color={colors.tint} />
              </Pressable>
              <Pressable onPress={() => remove(a)} hitSlop={8} accessibilityRole="button" accessibilityLabel="Delete">
                <AppIcon name="trash-can-outline" size={20} color={colors.danger} />
              </Pressable>
            </View>
          )) : <Text style={styles.muted}>No saved shipping address. Tap "Add New Address" to create one.</Text>}
        </Popup>
      ) : null}

      {editing ? (
        <AddressForm
          title={editing === "new" ? "Add Shipping Address" : "Edit Shipping Address"} saveTitle="Save Address"
          delivery states={states} start={editing === "new" ? { address: billing } : editing}
          onCancel={() => setEditing(null)} onSave={save} />
      ) : null}
    </Labelled>
  );
}

const useStyles = makeStyles((c) => ({
  field: { marginBottom: spacing.lg },
  label: { ...type.label, color: c.text, marginBottom: spacing.xs },
  error: { ...type.caption, color: c.danger, marginTop: spacing.xs },
  box: {
    minHeight: 50, borderWidth: 1, borderColor: c.border, borderRadius: radius.md,
    paddingHorizontal: spacing.md, paddingVertical: spacing.sm, backgroundColor: c.surfaceAlt,
    justifyContent: "center",
  },
  text: { ...type.body, color: c.text },
  muted: { ...type.body, color: c.textMuted },
  badge: { ...type.caption, color: c.tint, fontWeight: "800" },
  change: { alignSelf: "flex-end", paddingTop: spacing.xs },
  link: { ...type.label, color: c.tint, fontWeight: "700" },
  dim: { flex: 1, justifyContent: "center", padding: spacing.md, backgroundColor: "rgba(15,23,42,0.45)" },
  popup: { maxHeight: "92%", backgroundColor: c.surface, borderRadius: radius.lg, padding: spacing.md },
  head: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", paddingBottom: spacing.sm },
  headText: { ...type.h3, color: c.text },
  body: { flexGrow: 0, flexShrink: 1 },
  foot: { flexDirection: "row", gap: spacing.md, paddingTop: spacing.sm },
  row: { flexDirection: "row", gap: spacing.sm },
  add: { flexDirection: "row", alignItems: "center", gap: spacing.xs, paddingVertical: spacing.sm },
  entry: {
    flexDirection: "row", alignItems: "center", gap: spacing.md, paddingVertical: spacing.sm,
    borderTopWidth: 1, borderTopColor: c.border,
  },
}));
