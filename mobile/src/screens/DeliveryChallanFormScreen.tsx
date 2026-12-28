import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useCallback, useEffect, useLayoutEffect, useState } from "react";
import { Pressable, Text, TextInput, View } from "react-native";

import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import { HeaderEnd } from "@/components/headerBack";
import { AppIcon } from "@/components/AppIcon";
import {
  AddressSheet, Box, customerOptions, DateBox, DocumentFooter, itemOptions, LedgerBalance,
  PartyData, PickSheet, plain, rupees, Section, TextBox, useCustomerShipping,
  useDocumentStyles, useItemStock,
} from "@/components/documentForm";
import { KeyboardAwareScrollView } from "@/components/KeyboardAwareScrollView";
import {
  ChallanHead, ChallanLine, challanPayload, challanProblem, challanTotals, changeLine,
  emptyHead, emptyLine, lineFigures, parseAddress,
} from "@/domain/deliveryChallan";
import { ModuleStackParams } from "@/navigation/types";
import { submitEditProposal } from "@/net/proposeEdit";
import { writeThrough } from "@/net/writeThrough";
import { queryClient } from "@/query/queryClient";
import { usePermissionsStore } from "@/store/permissionsStore";
import { useTheme } from "@/theme";
import { notify } from "@/ui/confirm";
import { localDay } from "@/utils/format";
import { goAheadDespiteTwins } from "@/ui/askAboutDuplicates";
import { deliveryChallanProbe } from "@/domain/duplicateProbes";

type Props = NativeStackScreenProps<ModuleStackParams, "DeliveryChallanForm">;

/**
 * Delivery Challan — one screen for the whole document, in four folding
 * sections, with the web form's fields, saved through the web's own save.
 */

const RESOURCE_KEY = "hatchery-delivery-challans";
const LIST_PATH = "/hatchery/delivery-challans/";
const SAVE_PATH = "/hatchery/delivery-challans/save";
const FORM_PATH = "/hatchery/delivery-challan-form";

interface FormData extends PartyData { next_challan_no: string }

/* --------------------------------- screen -------------------------------- */

type Picking =
  | { kind: "warehouse" | "customer" | "address" | "mode" | "terms" }
  | { kind: "item"; index: number }
  | null;

export function DeliveryChallanFormScreen({ navigation, route }: Props) {
  const styles = useDocumentStyles();
  const { colors } = useTheme();
  const editing = route.params?.row ?? null;
  const mayPrint = usePermissionsStore((st) => st.printTabs.includes("delivery_challan_list"));
  const propose = route.params?.propose ?? false;
  const canTab = usePermissionsStore((s) => s.canTabAction);

  const [data, setData] = useState<FormData | null>(null);
  const [head, setHead] = useState<ChallanHead>(() => emptyHead(localDay()));
  const [lines, setLines] = useState<ChallanLine[]>([emptyLine()]);
  const [printPrices, setPrintPrices] = useState(true);
  const [challanNo, setChallanNo] = useState("");
  const [open, setOpen] = useState({ details: true, transport: true, items: true, terms: true });
  const [picking, setPicking] = useState<Picking>(null);
  const [loadError, setLoadError] = useState("");
  const [saving, setSaving] = useState(false);

  const toggle = (key: keyof typeof open) => () => setOpen((cur) => ({ ...cur, [key]: !cur[key] }));
  const set = useCallback((key: keyof ChallanHead) => (value: string) =>
    setHead((cur) => ({ ...cur, [key]: value })), []);

  useLayoutEffect(() => {
    navigation.setOptions({
      title: editing ? "Edit Delivery Challan" : "New Delivery Challan",
      headerRight: () => (
        <HeaderEnd navigation={navigation}>
          <Pressable
            onPress={() => navigation.navigate("List", { resourceKey: RESOURCE_KEY })}
            style={styles.register} accessibilityRole="button"
            accessibilityLabel="Delivery Challan register"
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
          FORM_PATH, { params: editing ? { record: editing.id } : {} });
        if (editing) {
          const saved = await http.get<Envelope<Record<string, any>>>(`${SAVE_PATH}/${editing.id}`);
          const { challan_no, items, print_price_details, ...fields } = saved.data.data;
          shipping.keepAddress.current = String(fields.shipping_address ?? "");
          setHead({ ...emptyHead(localDay()), ...fields } as ChallanHead);
          setLines((items as ChallanLine[]).map((row) => ({ ...row, quantityTyped: true })));
          setPrintPrices(!!print_price_details);
          setChallanNo(String(challan_no));
        } else {
          setChallanNo(form.data.data.next_challan_no);
        }
        setData(form.data.data);
      } catch (e) {
        setLoadError((e as { message?: string })?.message || "Could not open the form.");
      }
    })();
  }, [editing]);

  const customer = data?.customers.find((c) => String(c.id) === head.customer);
  const shipping = useCustomerShipping(customer, set("shipping_address"));
  const stockOf = useItemStock(head.warehouse, head.date, lines.map((line) => line.item));

  const chooseCustomer = (value: string) => {
    if (value === head.customer) return;
    shipping.reset();
    setHead((cur) => ({ ...cur, customer: value, shipping_address: "" }));
  };

  const onLine = (index: number, key: keyof ChallanLine) => (value: string) =>
    setLines((cur) => cur.map((line, i) => (i === index ? changeLine(line, key, value) : line)));
  const chooseItem = (index: number, value: string) => {
    const info = data?.items.find((i) => String(i.id) === value);
    setLines((cur) => cur.map((line, i) =>
      (i === index ? { ...line, item: value, unit: info?.unit ?? "" } : line)));
  };
  const addLine = () => {
    // A line still waiting for its item is chosen for, not duplicated.
    const waiting = lines.findIndex((line) => !line.item);
    if (waiting < 0) setLines((cur) => [...cur, emptyLine()]);
    setOpen((cur) => ({ ...cur, items: true }));
    setPicking({ kind: "item", index: waiting < 0 ? lines.length : waiting });
  };

  const submit = async () => {
    const problem = challanProblem(head, lines);
    if (problem) {
      setOpen((cur) => ({ ...cur, details: true, items: true }));
      return notify("Not saved yet", problem);
    }
    setSaving(true);
    try {
      const payload = challanPayload(head, lines, printPrices);
      if (propose && editing) {
        if (await submitEditProposal(RESOURCE_KEY, editing, payload)) navigation.goBack();
        return;
      }
      if (!(await goAheadDespiteTwins(deliveryChallanProbe(payload, editing ? Number(editing.id) : null), "challan"))) return;
      const written = await writeThrough({
        label: "Delivery Challan",
        method: editing ? "PUT" : "POST",
        path: editing ? `${SAVE_PATH}/${editing.id}` : SAVE_PATH,
        body: { fields: payload },
        date: head.date,
      });
      queryClient.invalidateQueries({ queryKey: ["list", LIST_PATH] });
      if (written.queued) {
        await notify("Saved on this phone",
          "No signal — this delivery challan is waiting to send, and will go to the ERP "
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

  const totals = challanTotals(lines, head.overall_discount);
  const warehouseName = data.warehouses.find((w) => String(w.id) === head.warehouse)?.name;
  const shipTo = parseAddress(head.shipping_address);
  const shipContact = [shipping.chosen?.contact_person, shipping.chosen?.mobile]
    .filter(Boolean).join(" • ");
  const billMeta = [customer?.mobile, parseAddress(customer?.address ?? "").state]
    .filter(Boolean).join(" • ");

  // The saved document, on the same print screen as the register's Print button.
  const printSaved = () => navigation.navigate("DocumentPrint", {
    path: `/hatchery/delivery-challans/print/${editing!.id}`,
    title: String(editing!.challan_no ?? "Document"), action: "print",
  });

  const footer = (
    <DocumentFooter saving={saving} propose={propose} onSave={submit}
                    saveLabel={editing ? "Update" : "Save"}
                    onPrint={editing && mayPrint ? printSaved : undefined}
                    onCancel={() => navigation.goBack()} />
  );

  /** A box the form fills in by itself. */
  const shown = (label: string, value: string) => (
    <View style={styles.cell}>
      <Box label={label}>
        <Text style={styles.value} numberOfLines={1}>{value}</Text>
      </Box>
    </View>
  );
  const hint = (value: number) => (value > 0
    ? <Text style={styles.boxLabel}>{`= ${rupees(value)}`}</Text> : null);

  // The fields, their names and their order are the web New Delivery Challan page's.
  return (
    <View style={styles.screen}>
      <KeyboardAwareScrollView contentContainerStyle={styles.body} footer={footer}>
        <Section number={1} icon="file-outline" title="Challan Details"
                 open={open.details} onToggle={toggle("details")}>
          <View style={styles.row}>
            <View style={styles.cell}>
              <Box icon="pound-box-outline" label="Challan No." right="lock-outline">
                <Text style={styles.value} numberOfLines={1}>{challanNo}</Text>
              </Box>
            </View>
            <DateBox label="Challan Date" required value={head.date} onChange={set("date")} />
          </View>
          <View style={styles.row}>
            <View style={styles.cell}>
              <TextBox icon="map-marker-outline" label="Place of Supply" value={head.place_of_supply}
                       placeholder="Enter place of supply..." onChange={set("place_of_supply")}
                       maxLength={50} />
            </View>
            <View style={styles.cell}>
              <Box icon="warehouse" label="Stock Point" right="menu-down"
                   onPress={() => setPicking({ kind: "warehouse" })}>
                <Text style={warehouseName ? styles.value : styles.placeholder} numberOfLines={1}>
                  {warehouseName ?? "select"}
                </Text>
              </Box>
            </View>
          </View>
          <View style={styles.row}>
            <LedgerBalance label="Customer Ledger Balance" balance={shipping.balance} />
          </View>
          <View style={styles.row}>
            <View style={styles.cell}>
              <Box icon="account-group-outline" label="Customer" required right="menu-down"
                   onPress={() => setPicking({ kind: "customer" })}>
                <Text style={customer ? styles.value : styles.placeholder} numberOfLines={1}>
                  {customer?.name ?? "Select customer"}
                </Text>
              </Box>
            </View>
            {canTab("customer", "view") ? (
              <Pressable style={styles.iconButton} accessibilityRole="button"
                         accessibilityLabel="Edit in Customer Master"
                         onPress={() => navigation.navigate("List", { resourceKey: "sales-customers" })}>
                <AppIcon name="account-edit-outline" size={22} color={colors.text} />
              </Pressable>
            ) : null}
          </View>
          <View style={styles.row}>
            <View style={styles.cell}>
              <Box icon="truck-outline" label="Shipping Address" right="menu-down"
                   onPress={customer ? () => setPicking({ kind: "address" }) : undefined}>
                <Text style={head.shipping_address ? styles.value : styles.placeholder} numberOfLines={1}>
                  {head.shipping_address || (customer ? "select" : "Select a customer first.")}
                </Text>
              </Box>
            </View>
            {shipping.mayEdit ? (
              <Pressable style={styles.iconButton} accessibilityLabel="Edit selected address"
                         onPress={shipping.edit}>
                <AppIcon name="pencil-outline" size={20} color={colors.text} />
              </Pressable>
            ) : null}
            {shipping.mayAdd ? (
              <Pressable style={styles.iconButton} accessibilityLabel="Add new address"
                         onPress={shipping.add}>
                <AppIcon name="plus" size={22} color={colors.text} />
              </Pressable>
            ) : null}
          </View>
          <Box icon="map-marker-outline" label="Billing Address">
            {customer ? (
              <>
                <Text style={styles.itemName}>{customer.name}</Text>
                <Text style={styles.value}>{customer.address || "No address on file"}</Text>
                {billMeta ? <Text style={styles.boxLabel}>{billMeta}</Text> : null}
              </>
            ) : <Text style={styles.placeholder}>Select a customer.</Text>}
          </Box>
          <Text style={styles.boxLabel}>
            New shipping addresses added here are saved directly in Customer Master.
          </Text>
          <Box icon="map-marker" label="Shipping to">
            {customer && head.shipping_address ? (
              <>
                <Text style={styles.itemName}>{shipTo.city || shipTo.state || "Shipping Address"}</Text>
                <Text style={styles.value}>{head.shipping_address}</Text>
                {shipContact ? <Text style={styles.boxLabel}>{shipContact}</Text> : null}
              </>
            ) : (
              <Text style={styles.placeholder}>
                {customer ? "No shipping address selected." : "Select a customer first."}
              </Text>
            )}
          </Box>
        </Section>

        <Section number={2} icon="truck-outline" title="Transportation Details"
                 open={open.transport} onToggle={toggle("transport")}>
          <View style={styles.row}>
            <View style={styles.cell}>
              <Box icon="truck-outline" label="Transport Mode" right="menu-down"
                   onPress={() => setPicking({ kind: "mode" })}>
                <Text style={styles.value}>{head.transport_mode}</Text>
              </Box>
            </View>
            <View style={styles.cell}>
              <TextBox icon="card-text-outline" label="Vehicle No." value={head.vehicle_no}
                       onChange={set("vehicle_no")} maxLength={50} />
            </View>
          </View>
          <View style={styles.row}>
            <View style={styles.cell}>
              <TextBox icon="account-outline" label="Driver Name" value={head.driver_name}
                       onChange={set("driver_name")} maxLength={100} />
            </View>
            <View style={styles.cell}>
              <TextBox icon="cellphone" label="Driver Mobile" value={head.driver_mobile}
                       onChange={set("driver_mobile")} keyboard="phone-pad" maxLength={20} />
            </View>
          </View>
          <TextBox icon="office-building-outline" label="Transporter Name" value={head.transporter_name}
                   onChange={set("transporter_name")} maxLength={150} />
          <TextBox icon="file-document-outline" label="Transport Document No."
                   value={head.transport_document_no} onChange={set("transport_document_no")}
                   maxLength={50} />
          <View style={styles.row}>
            <DateBox label="Transport Document Date" value={head.transport_document_date}
                     onChange={set("transport_document_date")} />
          </View>
          <View style={styles.row}>
            <View style={styles.cell}>
              <TextBox icon="receipt" label="E-Way Bill No." value={head.eway_bill_no}
                       onChange={set("eway_bill_no")} maxLength={50} />
            </View>
            <DateBox label="E-Way Bill Date" value={head.eway_bill_date}
                     onChange={set("eway_bill_date")} />
          </View>
        </Section>

        <Section
          number={3} icon="package-variant-closed"
          title={`Challan Items (${lines.length})`}
          open={open.items} onToggle={toggle("items")}
          action={
            <Pressable style={styles.addItem} onPress={addLine} accessibilityRole="button">
              <AppIcon name="plus" size={16} color="#fff" />
              <Text style={styles.addItemText}>Add Row</Text>
            </Pressable>
          }
        >
          <Text style={styles.boxLabel}>
            Quantity is auto-calculated as Packing Size × No. of Units, but can be overridden
          </Text>
          {lines.map((line, i) => {
            const info = data.items.find((it) => String(it.id) === line.item);
            const held = stockOf(line.item);
            const figures = lineFigures(line);
            return (
              <View key={i} style={styles.line}>
                <View style={styles.lineHead}>
                  <View style={styles.badge}><Text style={styles.badgeText}>{i + 1}</Text></View>
                  <Text style={styles.lineTitle}>{`Row ${i + 1}`}</Text>
                  <Pressable hitSlop={10} accessibilityLabel={`Remove line ${i + 1}`}
                             onPress={() => setLines((cur) => cur.filter((_, j) => j !== i))}>
                    <AppIcon name="trash-can-outline" size={22} color={colors.danger} />
                  </Pressable>
                </View>
                <View style={styles.row}>
                  <Pressable
                    style={[styles.itemSelect, !info && styles.itemSelectEmpty]}
                    onPress={() => setPicking({ kind: "item", index: i })}
                    accessibilityRole="button" accessibilityLabel={`Item on line ${i + 1}`}
                  >
                    <AppIcon name="package-variant" size={20} color={colors.tint} />
                    <View style={styles.boxMiddle}>
                      <Text style={styles.boxLabel}>Item Description<Text style={styles.star}> *</Text></Text>
                      <Text style={info ? styles.itemName : styles.placeholder} numberOfLines={2}>
                        {info ? info.name : "Select item"}
                      </Text>
                      {info?.code ? <Text style={styles.boxLabel}>{info.code}</Text> : null}
                    </View>
                    <AppIcon name="menu-down" size={22} color={colors.text} />
                  </Pressable>
                </View>
                <View style={styles.row}>
                  {shown("UOM", line.unit || "—")}
                  {shown("HSN/SAC", info?.hsn || "—")}
                  <View style={styles.cell}>
                    <Box label="Item Stock">
                      <Text style={[styles.value, held !== undefined && Number(held) <= 0 && styles.star]}
                            numberOfLines={1}>
                        {info ? held ?? "—" : "—"}
                      </Text>
                    </Box>
                  </View>
                </View>
                <View style={styles.row}>
                  <View style={styles.cell}>
                    <TextBox label="Packing Size" numeric value={line.packing_size}
                             onChange={onLine(i, "packing_size")} />
                  </View>
                  <View style={styles.cell}>
                    <TextBox label="No. of Units" numeric value={line.units} onChange={onLine(i, "units")} />
                  </View>
                  <View style={styles.cell}>
                    <TextBox label="Qty" numeric value={line.quantity} onChange={onLine(i, "quantity")} />
                  </View>
                </View>
                <View style={styles.row}>
                  <View style={styles.cell}>
                    <TextBox label="Price" numeric placeholder="0" value={line.price}
                             onChange={onLine(i, "price")} />
                  </View>
                  <View style={styles.cell}>
                    <TextBox label="Disc %" numeric placeholder="0" value={line.discount_percent}
                             onChange={onLine(i, "discount_percent")} />
                    {hint(figures.discount)}
                  </View>
                  <View style={styles.cell}>
                    <TextBox label="Disc ₹" numeric placeholder="0" value={line.discount_amount}
                             onChange={onLine(i, "discount_amount")} />
                  </View>
                </View>
                <View style={styles.basisRow}>
                  {(["line", "unit"] as const).map((basis) => (
                    <Pressable
                      key={basis} style={styles.radio} onPress={() => onLine(i, "discount_basis")(basis)}
                      accessibilityRole="radio"
                      accessibilityState={{ checked: line.discount_basis === basis }}
                    >
                      <AppIcon
                        name={line.discount_basis === basis ? "radiobox-marked" : "radiobox-blank"}
                        size={18} color={colors.tint}
                      />
                      <Text style={styles.value}>{basis === "line" ? "₹ Total" : "₹ / Unit"}</Text>
                    </Pressable>
                  ))}
                  {line.discount_basis === "unit" ? hint(figures.flat) : null}
                </View>
                {figures.overDiscount ? (
                  <Text style={styles.overText}>The discount is more than the line.</Text>
                ) : null}
                <View style={styles.row}>
                  <View style={styles.cell}>
                    <TextBox label="Tax %" numeric placeholder="0" value={line.tax_percent}
                             onChange={onLine(i, "tax_percent")} />
                    {hint(figures.tax)}
                  </View>
                  <View style={styles.wide}>
                    <View style={styles.lineTotal}>
                      <Text style={styles.lineTotalLabel}>Amount:</Text>
                      <Text style={styles.lineTotalValue}>{rupees(figures.amount)}</Text>
                    </View>
                  </View>
                </View>
              </View>
            );
          })}
          <Pressable style={styles.addRow} onPress={() => setLines((cur) => [...cur, emptyLine()])}
                     accessibilityRole="button">
            <AppIcon name="plus" size={18} color={colors.tint} />
            <Text style={styles.addRowText}>Add Row</Text>
          </Pressable>
          <View style={styles.panel}>
            {([
              ["Total No. of Units", plain(totals.units)], ["Total Qty", plain(totals.quantity)],
              ["Total Amount", rupees(totals.amount)],
            ] as const).map(([label, figure]) => (
              <View key={label} style={styles.totalRow}>
                <Text style={styles.value}>{label}</Text>
                <Text style={styles.totalValue}>{figure}</Text>
              </View>
            ))}
            <View style={styles.totalRow}>
              <Text style={styles.value}>Overall Discount</Text>
              <TextInput
                style={[styles.input, styles.discountInput]} value={head.overall_discount}
                onChangeText={set("overall_discount")} keyboardType="decimal-pad"
                placeholder="0" placeholderTextColor={colors.textFaint}
                accessibilityLabel="Overall Discount"
              />
            </View>
          </View>
          <View style={styles.grand}>
            <Text style={styles.grandText}>Grand Total</Text>
            <Text style={styles.grandText}>{rupees(totals.grand)}</Text>
          </View>
        </Section>

        <Section number={4} icon="file-document-outline" title="Terms and Conditions"
                 open={open.terms} onToggle={toggle("terms")}>
          <Pressable style={[styles.panel, styles.totalRow]} onPress={() => setPrintPrices((v) => !v)}
                     accessibilityRole="switch" accessibilityState={{ checked: printPrices }}>
            <Text style={styles.value}>Print price and amount details</Text>
            <AppIcon
              name={printPrices ? "toggle-switch" : "toggle-switch-off-outline"}
              size={40} color={printPrices ? colors.success : colors.textFaint}
            />
          </Pressable>
          <Pressable style={styles.box} onPress={() => setPicking({ kind: "terms" })}
                     accessibilityLabel="Terms from master">
            <Text style={[styles.placeholder, styles.boxMiddle]} numberOfLines={1}>
              Select from master...
            </Text>
            <AppIcon name="menu-down" size={18} color={colors.text} />
          </Pressable>
          <TextInput
            style={styles.terms} value={head.terms} onChangeText={set("terms")} multiline
            accessibilityLabel="Terms and conditions"
          />
        </Section>
      </KeyboardAwareScrollView>

      {picking?.kind === "warehouse" ? (
        <PickSheet title="Stock Point" value={head.warehouse} onClose={() => setPicking(null)}
                   options={data.warehouses.map((w) => ({ value: String(w.id), label: w.name }))}
                   onPick={set("warehouse")} />
      ) : null}
      {picking?.kind === "customer" ? (
        <PickSheet title="Customer" value={head.customer} onClose={() => setPicking(null)}
                   options={customerOptions(data.customers)}
                   onPick={chooseCustomer} />
      ) : null}
      {picking?.kind === "address" ? (
        <PickSheet title="Shipping Address" value={shipping.addressId} onClose={() => setPicking(null)}
                   options={shipping.options} onPick={shipping.pick} />
      ) : null}
      {picking?.kind === "mode" ? (
        <PickSheet title="Transport Mode" value={head.transport_mode} onClose={() => setPicking(null)}
                   options={["Road", "Rail", "Air", "Courier"].map((v) => ({ value: v, label: v }))}
                   onPick={set("transport_mode")} />
      ) : null}
      {picking?.kind === "terms" ? (
        <PickSheet title="Terms & Conditions" value="" onClose={() => setPicking(null)}
                   options={data.terms.map((t, i) => ({ value: String(i), label: t.name }))}
                   onPick={(i) => set("terms")(data.terms[Number(i)].condition)} />
      ) : null}
      {picking?.kind === "item" ? (
        <PickSheet title="Item" value={lines[picking.index]?.item ?? ""} onClose={() => setPicking(null)}
                   options={itemOptions(data.items,
                     lines.filter((_, i) => i !== picking.index).map((l) => l.item), "On challan")}
                   onPick={(value) => chooseItem(picking.index, value)} />
      ) : null}
      <AddressSheet shipping={shipping} states={data.states} />
    </View>
  );
}
