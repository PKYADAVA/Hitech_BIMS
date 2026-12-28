import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useCallback, useEffect, useLayoutEffect, useState } from "react";
import { Pressable, Text, TextInput, View } from "react-native";

import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import { HeaderEnd } from "@/components/headerBack";
import { AppIcon } from "@/components/AppIcon";
import {
  AddressSheet, Box, customerOptions, DateBox, DocumentFooter, itemOptions, LedgerBalance,
  Option, PartyData, PickSheet, rupees, Section, TextBox, useCustomerShipping,
  useDocumentStyles, useItemStock,
} from "@/components/documentForm";
import { KeyboardAwareScrollView } from "@/components/KeyboardAwareScrollView";
import {
  changeChickLine, ChickHead, ChickLine, chickLineFigures, chickPayload, chickProblem,
  chickTotals, emptyChickHead, emptyChickLine, savedChickLine,
} from "@/domain/chickSale";
import { ModuleStackParams } from "@/navigation/types";
import { submitEditProposal } from "@/net/proposeEdit";
import { usePermissionsStore } from "@/store/permissionsStore";
import { writeThrough } from "@/net/writeThrough";
import { queryClient } from "@/query/queryClient";
import { useTheme } from "@/theme";
import { notify } from "@/ui/confirm";
import { localDay } from "@/utils/format";
import { goAheadDespiteTwins } from "@/ui/askAboutDuplicates";
import { chickSaleProbe } from "@/domain/duplicateProbes";

type Props = NativeStackScreenProps<ModuleStackParams, "ChickSaleForm">;

/**
 * Chick Sale — one screen for the whole document, in four folding sections,
 * with the web form's fields, saved in one call through the web's own save.
 */

const RESOURCE_KEY = "hatchery-chick-sales";
const LIST_PATH = "/hatchery/chick-sales/";
const SAVE_PATH = "/hatchery/chick-sales/save";
const FORM_PATH = "/hatchery/chick-sale-form";

interface Account { id: number; name: string }
interface FormData extends PartyData {
  next_bill_no: string;
  pay_accounts: Account[];
  accounts: Account[];
  /** What a sale being converted from a challan starts with. */
  from_challan: {
    id: number; challan_no: string; customer: number; shipping_address: string;
    vehicle: string; driver: string; terms: string; items: Record<string, unknown>[];
  } | null;
}

const FREIGHT_TYPES = ["Paid by Customer", "Include in Bill"];
const PAYMENT_TERMS = [["pay_later", "Pay Later"], ["pay_in_bill", "Pay In Bill"]];

const accountOptions = (accounts: Account[]): Option[] => [
  { value: "", label: "No account" },
  ...accounts.map((a) => ({ value: String(a.id), label: a.name })),
];

type Picking =
  | { kind: "warehouse" | "customer" | "address" | "freight" | "pay" | "freightAccount" | "terms" }
  | { kind: "item"; index: number }
  | null;

export function ChickSaleFormScreen({ navigation, route }: Props) {
  const styles = useDocumentStyles();
  const { colors } = useTheme();
  const editing = route.params?.row ?? null;
  const mayPrint = usePermissionsStore((st) => st.printTabs.includes("chick_sale_list"));
  const propose = route.params?.propose ?? false;
  const fromChallan = route.params?.fromChallan;

  const [data, setData] = useState<FormData | null>(null);
  const [head, setHead] = useState<ChickHead>(() => emptyChickHead(localDay()));
  const [lines, setLines] = useState<ChickLine[]>([emptyChickLine()]);
  const [billNo, setBillNo] = useState("");
  const [challanNo, setChallanNo] = useState("");
  const [profit, setProfit] = useState(0);
  const [open, setOpen] = useState({ details: true, items: true, freight: true, notes: true });
  const [picking, setPicking] = useState<Picking>(null);
  const [loadError, setLoadError] = useState("");
  const [saving, setSaving] = useState(false);

  const toggle = (key: keyof typeof open) => () => setOpen((cur) => ({ ...cur, [key]: !cur[key] }));
  const set = useCallback((key: keyof ChickHead) => (value: string) =>
    setHead((cur) => ({ ...cur, [key]: value })), []);

  const customer = data?.customers.find((c) => String(c.id) === head.customer);
  const shipping = useCustomerShipping(customer, set("shipping_address"));
  const stockOf = useItemStock(head.warehouse, head.date, lines.map((line) => line.item));

  useLayoutEffect(() => {
    navigation.setOptions({
      title: editing ? "Edit Chick Sale" : "Add Chick Sale",
      headerRight: () => (
        <HeaderEnd navigation={navigation}>
          <Pressable
            onPress={() => navigation.navigate("List", { resourceKey: RESOURCE_KEY })}
            style={styles.register} accessibilityRole="button"
            accessibilityLabel="Chick Sale register"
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
          FORM_PATH, { params: editing ? { record: editing.id }
            : fromChallan ? { from_challan: fromChallan } : {} });
        if (editing) {
          const saved = await http.get<Envelope<Record<string, any>>>(`${SAVE_PATH}/${editing.id}`);
          const { bill_no, dc_no, profit_amount, items, ...fields } = saved.data.data;
          shipping.keepAddress.current = String(fields.shipping_address ?? "");
          setHead({
            ...emptyChickHead(localDay()), ...fields,
            freight_amount: Number(fields.freight_amount) ? String(Number(fields.freight_amount)) : "",
          } as ChickHead);
          setLines((items as Record<string, unknown>[]).map(savedChickLine));
          setBillNo(String(bill_no));
          setChallanNo(String(dc_no ?? ""));
          setProfit(Number(profit_amount));
        } else {
          setBillNo(form.data.data.next_bill_no);
          const challan = form.data.data.from_challan;
          if (challan) {
            shipping.keepAddress.current = challan.shipping_address;
            setHead((cur) => ({
              ...cur, delivery_challan: String(challan.id), customer: String(challan.customer),
              shipping_address: challan.shipping_address, vehicle: challan.vehicle,
              driver: challan.driver, terms: challan.terms,
            }));
            if (challan.items.length) setLines(challan.items.map(savedChickLine));
            setChallanNo(challan.challan_no);
          }
        }
        setData(form.data.data);
      } catch (e) {
        setLoadError((e as { message?: string })?.message || "Could not open the form.");
      }
    })();
  }, [editing]);

  const chooseCustomer = (value: string) => {
    if (value === head.customer) return;
    shipping.reset();
    setHead((cur) => ({ ...cur, customer: value, shipping_address: "" }));
  };

  const onLine = (index: number, key: keyof ChickLine) => (value: string) =>
    setLines((cur) => cur.map((line, i) => (i === index ? changeChickLine(line, key, value) : line)));
  const addLine = () => {
    // A line still waiting for its item is chosen for, not duplicated.
    const waiting = lines.findIndex((line) => !line.item);
    if (waiting < 0) setLines((cur) => [...cur, emptyChickLine()]);
    setOpen((cur) => ({ ...cur, items: true }));
    setPicking({ kind: "item", index: waiting < 0 ? lines.length : waiting });
  };

  const submit = async () => {
    const problem = chickProblem(head, lines);
    if (problem) {
      setOpen((cur) => ({ ...cur, details: true, items: true }));
      return notify("Not saved yet", problem);
    }
    setSaving(true);
    try {
      const payload = chickPayload(head, lines);
      if (propose && editing) {
        if (await submitEditProposal(RESOURCE_KEY, editing, payload)) navigation.goBack();
        return;
      }
      if (!(await goAheadDespiteTwins(
        chickSaleProbe(payload, chickTotals(lines, head).final, editing ? Number(editing.id) : null),
        "chick sale"))) return;
      const written = await writeThrough({
        label: "Chick Sale",
        method: editing ? "PUT" : "POST",
        path: editing ? `${SAVE_PATH}/${editing.id}` : SAVE_PATH,
        body: { fields: payload },
        date: head.date,
      });
      queryClient.invalidateQueries({ queryKey: ["list", LIST_PATH] });
      // The challan it came from now shows as converted.
      queryClient.invalidateQueries({ queryKey: ["list", "/hatchery/delivery-challans/"] });
      if (written.queued) {
        await notify("Saved on this phone",
          "No signal — this chick sale is waiting to send, and will go to the ERP "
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

  const totals = chickTotals(lines, head);
  const warehouseName = data.warehouses.find((w) => String(w.id) === head.warehouse)?.name;
  const accountName = (list: Account[], id: string) => list.find((a) => String(a.id) === id)?.name;
  const payName = accountName(data.pay_accounts, head.pay_account)
    ?? accountName(data.accounts, head.pay_account);
  const freightAccountName = accountName(data.accounts, head.freight_account);

  // The saved document, on the same print screen as the register's Print button.
  const printSaved = () => navigation.navigate("DocumentPrint", {
    path: `/hatchery/chick-sales/print/${editing!.id}`,
    title: String(editing!.bill_no ?? "Document"), action: "print",
  });

  const footer = (
    <DocumentFooter saving={saving} propose={propose} onSave={submit}
                    saveLabel={editing ? "Update" : "Save"}
                    onPrint={editing && mayPrint ? printSaved : undefined}
                    onCancel={() => navigation.goBack()} />
  );

  /** A box the form fills in by itself. */
  const shown = (label: string, value: string | number) => (
    <View style={styles.cell}>
      <Box label={label}>
        <Text style={styles.value} numberOfLines={1}>{value}</Text>
      </Box>
    </View>
  );

  // The fields, their names and their order are the web Add Chick Sale page's.
  return (
    <View style={styles.screen}>
      <KeyboardAwareScrollView contentContainerStyle={styles.body} footer={footer}>
        <Section number={1} icon="file-outline" title="Sale Details"
                 open={open.details} onToggle={toggle("details")}>
          <View style={styles.row}>
            <View style={styles.cell}>
              <Box icon="pound-box-outline" label={challanNo ? `Bill No. · from ${challanNo}` : "Bill No."}
                   right="lock-outline">
                <Text style={styles.value} numberOfLines={1}>{billNo}</Text>
              </Box>
            </View>
            <DateBox label="Date" required value={head.date} onChange={set("date")} />
          </View>
          <Box icon="account-group-outline" label="Customer" required right="menu-down"
               onPress={() => setPicking({ kind: "customer" })}>
            <Text style={customer ? styles.value : styles.placeholder} numberOfLines={1}>
              {customer?.name ?? "Select Customer"}
            </Text>
          </Box>
          <View style={styles.row}>
            <LedgerBalance label="Customer Ledger Balance" balance={shipping.balance} />
            <View style={styles.wide}>
              <Box icon="warehouse" label="Stock Point" required right="menu-down"
                   onPress={() => setPicking({ kind: "warehouse" })}>
                <Text style={warehouseName ? styles.value : styles.placeholder} numberOfLines={1}>
                  {warehouseName ?? "Select Stock Point"}
                </Text>
              </Box>
            </View>
          </View>
          <View style={styles.row}>
            <View style={styles.cell}>
              <TextBox icon="truck-outline" label="Vehicle" value={head.vehicle}
                       onChange={set("vehicle")} maxLength={50} />
            </View>
            <View style={styles.cell}>
              <TextBox icon="account-outline" label="Driver" value={head.driver}
                       onChange={set("driver")} maxLength={100} />
            </View>
          </View>
          <Box icon="map-marker-outline" label="Billing Address">
            <Text style={styles.value}>{customer?.address || "—"}</Text>
          </Box>
          <Box icon="map-marker" label="Shipping Address">
            <Text style={customer ? styles.value : styles.placeholder}>
              {customer ? head.shipping_address || "No shipping address selected." : "Select a customer first."}
            </Text>
          </Box>
          {customer ? (
            <View style={styles.row}>
              <Pressable style={[styles.addRow, styles.wide]} onPress={() => setPicking({ kind: "address" })}
                         accessibilityRole="button">
                <Text style={styles.addRowText} numberOfLines={1}>Change Shipping Address</Text>
              </Pressable>
              {shipping.mayEdit ? (
                <Pressable style={styles.iconButton} onPress={shipping.edit}
                           accessibilityRole="button" accessibilityLabel="Edit address">
                  <AppIcon name="pencil-outline" size={20} color={colors.tint} />
                </Pressable>
              ) : null}
              {shipping.mayAdd ? (
                <Pressable style={styles.iconButton} onPress={shipping.add}
                           accessibilityRole="button" accessibilityLabel="New address">
                  <AppIcon name="plus" size={20} color={colors.tint} />
                </Pressable>
              ) : null}
            </View>
          ) : null}
        </Section>

        <Section
          number={2} icon="bird"
          title={`Sale Items (${lines.length})`}
          open={open.items} onToggle={toggle("items")}
          action={
            <Pressable style={styles.addItem} onPress={addLine} accessibilityRole="button">
              <AppIcon name="plus" size={16} color="#fff" />
              <Text style={styles.addItemText}>Add Row</Text>
            </Pressable>
          }
        >
          {lines.map((line, i) => {
            const info = data.items.find((it) => String(it.id) === line.item);
            const held = stockOf(line.item);
            const figures = chickLineFigures(line);
            return (
              <View key={i} style={styles.line}>
                <View style={styles.lineHead}>
                  <View style={styles.badge}><Text style={styles.badgeText}>{i + 1}</Text></View>
                  <AppIcon name="bird" size={20} color={colors.warning} />
                  <Text style={styles.lineTitle}>{`Row ${i + 1}`}</Text>
                  <Pressable hitSlop={10} accessibilityLabel={`Remove line ${i + 1}`}
                             onPress={() => setLines((cur) => cur.filter((_, j) => j !== i))}>
                    <AppIcon name="trash-can-outline" size={22} color={colors.danger} />
                  </Pressable>
                </View>
                <View style={styles.row}>
                  <Pressable
                    style={[styles.itemSelect, styles.itemSelectWide, !info && styles.itemSelectEmpty]}
                    onPress={() => setPicking({ kind: "item", index: i })}
                    accessibilityRole="button" accessibilityLabel={`Item on line ${i + 1}`}
                  >
                    <View style={styles.boxMiddle}>
                      <Text style={styles.boxLabel}>Item<Text style={styles.star}> *</Text></Text>
                      <Text style={info ? styles.itemName : styles.placeholder} numberOfLines={2}>
                        {info ? info.name : "Select Item"}
                      </Text>
                      {info?.code ? <Text style={styles.boxLabel}>{info.code}</Text> : null}
                    </View>
                    <AppIcon name="menu-down" size={22} color={colors.text} />
                  </Pressable>
                  {shown("UOM", info?.unit || "—")}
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
                    <TextBox label="Total Qty" numeric placeholder="0" value={line.total_qty}
                             onChange={onLine(i, "total_qty")} />
                  </View>
                  <View style={styles.cell}>
                    <TextBox label="Mortality" numeric placeholder="0" value={line.mortality}
                             onChange={onLine(i, "mortality")} />
                  </View>
                  <View style={styles.cell}>
                    <TextBox label="Culls" numeric placeholder="0" value={line.culls}
                             onChange={onLine(i, "culls")} />
                  </View>
                </View>
                <View style={styles.row}>
                  {shown("Sale Qty", figures.sale)}
                  <View style={styles.cell}>
                    <TextBox label="Disc %" numeric placeholder="0" value={line.discount_percent}
                             onChange={onLine(i, "discount_percent")} />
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
                  {line.discount_basis === "unit" && figures.flat > 0 ? (
                    <Text style={styles.boxLabel}>{`= ${rupees(figures.flat)}`}</Text>
                  ) : null}
                </View>
                {figures.overDiscount ? (
                  <Text style={styles.overText}>The discount is more than the line.</Text>
                ) : null}
                <View style={styles.row}>
                  {/* With a Disc % the free chicks follow from it. */}
                  {Number(line.discount_percent) > 0 ? shown("Free Qty", figures.free) : (
                    <View style={styles.cell}>
                      <TextBox label="Free Qty" numeric placeholder="0" value={line.free_qty}
                               onChange={onLine(i, "free_qty")} />
                    </View>
                  )}
                  {shown("Billed Qty", figures.billed)}
                  <View style={styles.cell}>
                    <TextBox label="Sale Rate" numeric placeholder="0" value={line.sale_rate}
                             onChange={onLine(i, "sale_rate")} />
                  </View>
                </View>
                <View style={styles.row}>
                  <View style={styles.cell}>
                    <TextBox label="GST %" numeric placeholder="0" value={line.tax_percent}
                             onChange={onLine(i, "tax_percent")} />
                    {figures.tax > 0 ? (
                      <Text style={styles.boxLabel}>{`= ${rupees(figures.tax)}`}</Text>
                    ) : null}
                  </View>
                  <View style={styles.wide}>
                    <View style={styles.lineTotal}>
                      <Text style={styles.lineTotalLabel}>Amount:</Text>
                      <Text style={styles.lineTotalValue}>{rupees(figures.amount)}</Text>
                    </View>
                  </View>
                </View>
                <TextBox icon="home-outline" label="Farm" value={line.farm}
                         onChange={onLine(i, "farm")} maxLength={150} />
              </View>
            );
          })}
          <Pressable style={styles.addRow} onPress={() => setLines((cur) => [...cur, emptyChickLine()])}
                     accessibilityRole="button">
            <AppIcon name="plus" size={18} color={colors.tint} />
            <Text style={styles.addRowText}>Add Row</Text>
          </Pressable>
          <View style={styles.summary}>
            <Text style={styles.summaryTitle}>Total</Text>
            <View style={styles.summaryGrid}>
              {([
                ["Total Qty", Math.round(totals.birds)], ["Sale Qty", Math.round(totals.sale)],
                ["Free Qty", Math.round(totals.free)], ["Billed Qty", Math.round(totals.billed)],
                ["Amount", rupees(totals.amount)],
              ] as const).map(([label, figure]) => (
                <View key={label} style={styles.summaryCell}>
                  <Text style={styles.boxLabel}>{label}</Text>
                  <Text style={styles.totalValue}>{figure}</Text>
                </View>
              ))}
            </View>
          </View>
        </Section>

        <Section number={3} icon="truck-outline" title="Freight & Payment"
                 open={open.freight} onToggle={toggle("freight")}>
          <View style={styles.row}>
            <View style={styles.cell}>
              <Box label="Freight Type" right="menu-down" onPress={() => setPicking({ kind: "freight" })}>
                <Text style={styles.value} numberOfLines={1}>{head.freight_type}</Text>
              </Box>
            </View>
            <View style={styles.cell}>
              <Box label="Payment">
                {PAYMENT_TERMS.map(([value, label]) => (
                  <Pressable
                    key={value} style={styles.radio} onPress={() => set("payment_mode")(value)}
                    accessibilityRole="radio"
                    accessibilityState={{ checked: head.payment_mode === value }}
                  >
                    <AppIcon
                      name={head.payment_mode === value ? "radiobox-marked" : "radiobox-blank"}
                      size={18} color={colors.tint}
                    />
                    <Text style={styles.value}>{label}</Text>
                  </Pressable>
                ))}
              </Box>
            </View>
          </View>
          <View style={styles.row}>
            <View style={styles.cell}>
              <Box label="Pay Account" right="menu-down" onPress={() => setPicking({ kind: "pay" })}>
                <Text style={payName ? styles.value : styles.placeholder} numberOfLines={1}>
                  {payName ?? "select"}
                </Text>
              </Box>
            </View>
            <View style={styles.cell}>
              <Box label="Freight Account" right="menu-down"
                   onPress={() => setPicking({ kind: "freightAccount" })}>
                <Text style={freightAccountName ? styles.value : styles.placeholder} numberOfLines={1}>
                  {freightAccountName ?? "select"}
                </Text>
              </Box>
            </View>
          </View>
          <View style={styles.row}>
            <View style={styles.cell}>
              <TextBox label="Freight Amount" numeric placeholder="0" value={head.freight_amount}
                       onChange={set("freight_amount")} />
            </View>
            {shown("Final Amount", rupees(totals.final))}
          </View>
          <View style={styles.row}>
            {shown("Avg Rate", rupees(totals.average))}
            {/* The ERP works the profit out when the sale is saved. */}
            {shown("Profit Amount", rupees(profit))}
          </View>
          <Text style={styles.boxLabel}>Remarks</Text>
          <TextInput
            style={styles.terms} value={head.remarks} onChangeText={set("remarks")}
            multiline accessibilityLabel="Remarks"
          />
        </Section>

        <Section number={4} icon="file-document-outline" title="Terms and Conditions"
                 open={open.notes} onToggle={toggle("notes")}>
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
                   options={customerOptions(data.customers)} onPick={chooseCustomer} />
      ) : null}
      {picking?.kind === "address" ? (
        <PickSheet title="Shipping Address" value={shipping.addressId} onClose={() => setPicking(null)}
                   options={shipping.options} onPick={shipping.pick} />
      ) : null}
      {picking?.kind === "item" ? (
        <PickSheet title="Item" value={lines[picking.index]?.item ?? ""} onClose={() => setPicking(null)}
                   options={itemOptions(data.items,
                     lines.filter((_, i) => i !== picking.index).map((l) => l.item), "On this sale")}
                   onPick={onLine(picking.index, "item")} />
      ) : null}
      {picking?.kind === "freight" ? (
        <PickSheet title="Freight Type" value={head.freight_type} onClose={() => setPicking(null)}
                   options={FREIGHT_TYPES.map((v) => ({ value: v, label: v }))}
                   onPick={set("freight_type")} />
      ) : null}
      {picking?.kind === "pay" ? (
        <PickSheet title="Pay Account" value={head.pay_account} onClose={() => setPicking(null)}
                   options={accountOptions(data.pay_accounts)} onPick={set("pay_account")} />
      ) : null}
      {picking?.kind === "freightAccount" ? (
        <PickSheet title="Freight Account" value={head.freight_account} onClose={() => setPicking(null)}
                   options={accountOptions(data.accounts)} onPick={set("freight_account")} />
      ) : null}
      {picking?.kind === "terms" ? (
        <PickSheet title="Terms & Conditions" value="" onClose={() => setPicking(null)}
                   options={data.terms.map((t, i) => ({ value: String(i), label: t.name }))}
                   onPick={(i) => set("terms")(data.terms[Number(i)].condition)} />
      ) : null}
      <AddressSheet shipping={shipping} states={data.states} />
    </View>
  );
}
