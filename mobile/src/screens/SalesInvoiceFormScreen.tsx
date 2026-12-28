import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useCallback, useEffect, useLayoutEffect, useState } from "react";
import { Pressable, Text, TextInput, View } from "react-native";

import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import { HeaderEnd } from "@/components/headerBack";
import { AppIcon, IconName } from "@/components/AppIcon";
import {
  AddressSheet, Box, DateBox, DocumentFooter, itemOptions, LedgerBalance, Option, PartyData,
  PickSheet, plain, rupees, Section, TextBox, useCustomerShipping, useDocumentStyles,
} from "@/components/documentForm";
import { KeyboardAwareScrollView } from "@/components/KeyboardAwareScrollView";
import { parseAddress } from "@/domain/deliveryChallan";
import {
  amountInWords, emptyHead, emptyLine, InvoiceHead, InvoiceLine, invoicePayload, invoiceProblem,
  invoiceTotals, lineFigures,
} from "@/domain/salesInvoice";
import { invoiceSheet, printPage } from "@/domain/salesInvoicePreview";
import { ModuleStackParams } from "@/navigation/types";
import { submitEditProposal } from "@/net/proposeEdit";
import { writeThrough } from "@/net/writeThrough";
import { queryClient } from "@/query/queryClient";
import { usePermissionsStore } from "@/store/permissionsStore";
import { useTheme } from "@/theme";
import { notify } from "@/ui/confirm";
import { localDay } from "@/utils/format";
import { goAheadDespiteTwins } from "@/ui/askAboutDuplicates";
import { salesInvoiceProbe } from "@/domain/duplicateProbes";

type Props = NativeStackScreenProps<ModuleStackParams, "SalesInvoiceForm">;

/**
 * Sales Invoice — one screen for the whole document, in the web New Sales Invoice page's
 * order and names, saved through the web's own save.
 */

const RESOURCE_KEY = "sales-invoices";
const LIST_PATH = "/sales/invoices/";
const SAVE_PATH = "/sales/invoices/save";
const FORM_PATH = "/sales/invoice-form";

interface FormData extends Omit<PartyData, "warehouses" | "terms"> {
  next_invoice_no: string;
  transaction_types: { value: string; label: string }[];
  customers: (PartyData["customers"][number] & { code: string; place: string })[];
  branches: { id: number; name: string }[];
  centres: { id: number; name: string }[];
  items: (PartyData["items"][number] & { rate: string })[];
  terms: { id: number; name: string; condition: string }[];
  bank: { name: string; account_no: string; ifsc: string; branch: string };
  company: { name: string; address: string; mobile: string; email: string; gstin: string; pan: string };
}

type Picking =
  | { kind: "type" | "customer" | "address" | "branch" | "centre" | "terms" }
  | { kind: "item"; index: number }
  | null;

export function SalesInvoiceFormScreen({ navigation, route }: Props) {
  const styles = useDocumentStyles();
  const { colors } = useTheme();
  const editing = route.params?.row ?? null;
  const propose = route.params?.propose ?? false;
  const canTab = usePermissionsStore((s) => s.canTabAction);

  const [data, setData] = useState<FormData | null>(null);
  const [head, setHead] = useState<InvoiceHead>(() => emptyHead(localDay()));
  const [lines, setLines] = useState<InvoiceLine[]>([emptyLine()]);
  const [printBank, setPrintBank] = useState(true);
  const [invoiceNo, setInvoiceNo] = useState("");
  const [open, setOpen] = useState({ details: true, items: true, terms: true, summary: true });
  const [picking, setPicking] = useState<Picking>(null);
  const [loadError, setLoadError] = useState("");
  const [saving, setSaving] = useState(false);

  const toggle = (key: keyof typeof open) => () => setOpen((cur) => ({ ...cur, [key]: !cur[key] }));
  const set = useCallback((key: keyof InvoiceHead) => (value: string) =>
    setHead((cur) => ({ ...cur, [key]: value })), []);

  useLayoutEffect(() => {
    navigation.setOptions({
      title: editing ? "Edit Sales Invoice" : "New Sales Invoice",
      headerRight: () => (
        <HeaderEnd navigation={navigation}>
          <Pressable
            onPress={() => navigation.navigate("List", { resourceKey: RESOURCE_KEY })}
            style={styles.register} accessibilityRole="button" accessibilityLabel="Sales Invoice register"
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
          const saved = await http.get<Envelope<{ header: Record<string, string>; items: InvoiceLine[] }>>(
            `${SAVE_PATH}/${editing.id}`);
          const { header, items } = saved.data.data;
          shipping.keepAddress.current = String(header.shipping_address ?? "");
          setHead({ ...emptyHead(localDay()), ...header } as InvoiceHead);
          setLines(items.length ? items : [emptyLine()]);
          setPrintBank(!!header.print_bank_details);
          setInvoiceNo(String(editing.invoice_no ?? ""));
        } else {
          setInvoiceNo(form.data.data.next_invoice_no);
        }
        setData(form.data.data);
      } catch (e) {
        setLoadError((e as { message?: string })?.message || "Could not open the form.");
      }
    })();
  }, [editing]);

  const customer = data?.customers.find((c) => String(c.id) === head.customer);
  const shipping = useCustomerShipping(customer, set("shipping_address"));

  /** The web copies the customer's address, GSTIN and state in when one is picked. */
  const chooseCustomer = (value: string) => {
    if (value === head.customer) return;
    const picked = data?.customers.find((c) => String(c.id) === value);
    shipping.reset();
    setHead((cur) => ({
      ...cur, customer: value, shipping_address: "",
      billing_address: picked ? [picked.address, picked.place].filter(Boolean).join(", ") : "",
      gstin: picked?.gstin ?? "",
      place_of_supply: cur.place_of_supply.trim() ? cur.place_of_supply : picked?.state ?? "",
    }));
  };

  const onLine = (index: number, key: keyof InvoiceLine) => (value: string) =>
    setLines((cur) => cur.map((line, i) => (i === index ? { ...line, [key]: value } : line)));
  /** A picked item fills the HSN, unit and rate the line has not got yet. */
  const chooseItem = (index: number, value: string) => {
    const info = data?.items.find((i) => String(i.id) === value);
    setLines((cur) => cur.map((line, i) => (i !== index ? line : {
      ...line, item: value,
      hsn_sac: line.hsn_sac || info?.hsn || "",
      uom: line.uom || info?.unit || "",
      rate: line.rate || (info && Number(info.rate) ? info.rate : ""),
    })));
  };
  const addLine = () => {
    const waiting = lines.findIndex((line) => !line.item);
    if (waiting < 0) setLines((cur) => [...cur, emptyLine()]);
    setOpen((cur) => ({ ...cur, items: true }));
    setPicking({ kind: "item", index: waiting < 0 ? lines.length : waiting });
  };

  const submit = async () => {
    const problem = invoiceProblem(head, lines);
    if (problem) {
      setOpen((cur) => ({ ...cur, details: true, items: true }));
      return notify("Not saved yet", problem);
    }
    setSaving(true);
    try {
      const payload = invoicePayload(head, lines, printBank);
      if (propose && editing) {
        if (await submitEditProposal(RESOURCE_KEY, editing, payload)) navigation.goBack();
        return;
      }
      if (!(await goAheadDespiteTwins(
        salesInvoiceProbe(payload, invoiceTotals(lines, head.other_charges_amount).grand, editing ? Number(editing.id) : null),
        "invoice"))) return;
      const written = await writeThrough({
        label: "Sales Invoice",
        method: editing ? "PUT" : "POST",
        path: editing ? `${SAVE_PATH}/${editing.id}` : SAVE_PATH,
        body: { fields: payload },
        date: head.date,
      });
      queryClient.invalidateQueries({ queryKey: ["list", LIST_PATH] });
      if (written.queued) {
        await notify("Saved on this phone",
          "No signal — this invoice is waiting to send, and will go to the ERP "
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

  const totals = invoiceTotals(lines, head.other_charges_amount);
  const typeLabel = data.transaction_types.find((t) => t.value === head.transaction_type)?.label;
  const branchName = data.branches.find((b) => String(b.id) === head.branch)?.name;
  const centreName = data.centres.find((o) => String(o.id) === head.organization_centre)?.name;
  const termsText = data.terms.find((t) => String(t.id) === head.terms_conditions)?.condition ?? "";
  const termsName = data.terms.find((t) => String(t.id) === head.terms_conditions)?.name;
  const shipTo = parseAddress(head.shipping_address);
  const shipContact = [shipping.chosen?.contact_person, shipping.chosen?.mobile]
    .filter(Boolean).join(" • ");

  const customerOptions: Option[] = data.customers.map((c) => ({
    value: String(c.id), label: c.code ? `${c.code} - ${c.name}` : c.name,
    detail: c.mobile || undefined,
  }));

  // The web's Preview: the Tax Invoice as the form stands, on the screen that prints and shares it.
  const preview = () => {
    const customer = data.customers.find((c) => String(c.id) === head.customer);
    const { styles: sheetStyles, body } = invoiceSheet({
      company: data.company, bank: data.bank, printBank, invoiceNo: invoiceNo || data.next_invoice_no,
      head: { ...head, transaction_type: typeLabel ?? head.transaction_type },
      customerName: customer ? (customer.code ? `${customer.code} - ${customer.name}` : customer.name) : "",
      lines,
      itemOf: (id) => { const it = data.items.find((i) => String(i.id) === id); return { code: it?.code ?? "", name: it?.name ?? "" }; },
      termsText,
    });
    navigation.navigate("DocumentPrint", {
      html: printPage("Invoice Preview", sheetStyles, body), title: "Invoice Preview", action: "preview",
    });
  };

  const footer = (
    <DocumentFooter saving={saving} propose={propose} onSave={submit}
                    saveLabel={editing ? "Update" : "Save"}
                    printLabel="Preview" onPrint={preview}
                    onCancel={() => navigation.goBack()} />
  );

  const shown = (label: string, value: string) => (
    <View style={styles.cell}>
      <Box label={label}>
        <Text style={styles.value} numberOfLines={1}>{value}</Text>
      </Box>
    </View>
  );
  const pickBox = (
    icon: IconName, label: string, text: string | undefined, kind: "type" | "branch" | "centre",
    placeholder: string, required?: boolean,
  ) => (
    <View style={styles.cell}>
      <Box icon={icon} label={label} required={required} right="menu-down"
           onPress={() => setPicking({ kind })}>
        <Text style={text ? styles.value : styles.placeholder} numberOfLines={1}>
          {text ?? placeholder}
        </Text>
      </Box>
    </View>
  );

  // The fields, their names and their order are the web New Sales Invoice page's.
  return (
    <View style={styles.screen}>
      <KeyboardAwareScrollView contentContainerStyle={styles.body} footer={footer}>
        <Section number={1} icon="file-outline" title="Transaction Information"
                 open={open.details} onToggle={toggle("details")}>
          <View style={styles.row}>
            {pickBox("swap-horizontal", "Transaction Type", typeLabel, "type", "select", true)}
          </View>
          <View style={styles.row}>
            <View style={styles.cell}>
              <Box icon="pound-box-outline" label="Invoice No." right="lock-outline">
                <Text style={styles.value} numberOfLines={1}>{invoiceNo}</Text>
              </Box>
            </View>
            <DateBox label="Invoice Date" required value={head.date} onChange={set("date")} />
          </View>
          <View style={styles.row}>
            <LedgerBalance label="Customer Ledger Balance" balance={shipping.balance} />
          </View>
          <View style={styles.row}>
            <View style={styles.cell}>
              <Box icon="account-group-outline" label="Customer" required right="menu-down"
                   onPress={() => setPicking({ kind: "customer" })}>
                <Text style={customer ? styles.value : styles.placeholder} numberOfLines={1}>
                  {customer ? (customer.code ? `${customer.code} - ${customer.name}` : customer.name)
                    : "Select customer"}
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
              <TextBox icon="file-document-outline" label="Reference No." value={head.reference_no}
                       onChange={set("reference_no")} maxLength={50} />
            </View>
            <DateBox label="Reference Date" value={head.reference_date} onChange={set("reference_date")} />
          </View>
          <Box icon="map-marker-outline" label="Billing Address">
            {customer ? (
              <>
                <Text style={styles.itemName}>{customer.name}</Text>
                <Text style={styles.value}>{head.billing_address || "No address on file"}</Text>
              </>
            ) : <Text style={styles.placeholder}>Select a customer.</Text>}
          </Box>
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
          <Text style={styles.boxLabel}>Addresses are saved in the Customer master.</Text>
          {customer && head.shipping_address ? (
            <Box icon="map-marker" label="Shipping to">
              <Text style={styles.itemName}>{shipTo.city || shipTo.state || "Shipping Address"}</Text>
              <Text style={styles.value}>{head.shipping_address}</Text>
              {shipContact ? <Text style={styles.boxLabel}>{shipContact}</Text> : null}
            </Box>
          ) : null}
          <TextBox icon="card-account-details-outline" label="GSTIN" value={head.gstin}
                   onChange={set("gstin")} maxLength={20} />
          <View style={styles.row}>
            <View style={styles.cell}>
              <TextBox icon="truck-outline" label="Transportation" value={head.transportation}
                       onChange={set("transportation")} maxLength={100} />
            </View>
            <View style={styles.cell}>
              <TextBox icon="card-text-outline" label="Vehicle No." value={head.vehicle_no}
                       onChange={set("vehicle_no")} maxLength={50} />
            </View>
          </View>
          <View style={styles.row}>
            <View style={styles.cell}>
              <TextBox icon="map-marker-outline" label="Place of Supply" value={head.place_of_supply}
                       onChange={set("place_of_supply")} maxLength={100} />
            </View>
            <View style={styles.cell}>
              <TextBox icon="receipt" label="E-Way Bill No." value={head.eway_bill_no}
                       onChange={set("eway_bill_no")} maxLength={50} />
            </View>
          </View>
          <View style={styles.row}>
            {pickBox("warehouse", "Branch", branchName, "branch", "select branch")}
            {pickBox("sitemap-outline", "Organization Centre", centreName, "centre", "select centre")}
          </View>
          <TextBox icon="account-tie-outline" label="Sales Person" value={head.sales_person}
                   onChange={set("sales_person")} maxLength={100} />
          <View style={styles.row}>
            <View style={styles.cell}>
              <TextBox icon="calendar-clock-outline" label="Payment Terms" value={head.payment_terms}
                       placeholder="e.g. 15 Days" onChange={set("payment_terms")} maxLength={100} />
            </View>
            <DateBox label="Due Date" value={head.due_date} onChange={set("due_date")} />
          </View>
          <TextBox icon="text-box-outline" label="Remarks" value={head.remarks}
                   onChange={set("remarks")} maxLength={255} />
        </Section>

        <Section
          number={2} icon="package-variant-closed" title={`Item Details (${lines.length})`}
          open={open.items} onToggle={toggle("items")}
          action={
            <Pressable style={styles.addItem} onPress={addLine} accessibilityRole="button">
              <AppIcon name="plus" size={16} color="#fff" />
              <Text style={styles.addItemText}>Add Item</Text>
            </Pressable>
          }
        >
          {lines.map((line, i) => {
            const info = data.items.find((it) => String(it.id) === line.item);
            const figures = lineFigures(line);
            return (
              <View key={i} style={styles.line}>
                <View style={styles.lineHead}>
                  <View style={styles.badge}><Text style={styles.badgeText}>{i + 1}</Text></View>
                  <Text style={styles.lineTitle}>{`Item ${i + 1}`}</Text>
                  <Pressable hitSlop={10} accessibilityLabel={`Remove line ${i + 1}`}
                             onPress={() => setLines((cur) => (cur.length > 1
                               ? cur.filter((_, j) => j !== i) : [emptyLine()]))}>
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
                      <Text style={styles.boxLabel}>Item Name<Text style={styles.star}> *</Text></Text>
                      <Text style={info ? styles.itemName : styles.placeholder} numberOfLines={2}>
                        {info ? info.name : "Select item"}
                      </Text>
                      {info?.code ? <Text style={styles.boxLabel}>{`Item Code: ${info.code}`}</Text> : null}
                    </View>
                    <AppIcon name="menu-down" size={22} color={colors.text} />
                  </Pressable>
                </View>
                <View style={styles.row}>
                  <View style={styles.cell}>
                    <TextBox label="Batch No." value={line.batch_no} onChange={onLine(i, "batch_no")} />
                  </View>
                  <View style={styles.cell}>
                    <TextBox label="HSN/SAC" value={line.hsn_sac} onChange={onLine(i, "hsn_sac")} />
                  </View>
                  <View style={styles.cell}>
                    <TextBox label="UOM" value={line.uom} onChange={onLine(i, "uom")} />
                  </View>
                </View>
                <View style={styles.row}>
                  <View style={styles.cell}>
                    <TextBox label="Quantity" numeric value={line.quantity} onChange={onLine(i, "quantity")} />
                  </View>
                  <View style={styles.cell}>
                    <TextBox label="Free Qty" numeric value={line.free_qty} onChange={onLine(i, "free_qty")} />
                  </View>
                  <View style={styles.cell}>
                    <TextBox label="Rate" numeric value={line.rate} onChange={onLine(i, "rate")} />
                  </View>
                </View>
                <View style={styles.row}>
                  <View style={styles.cell}>
                    <TextBox label="Disc %" numeric placeholder="0" value={line.discount_percent}
                             onChange={onLine(i, "discount_percent")} />
                  </View>
                  {shown("Taxable Amt", plain(figures.taxable))}
                </View>
                <View style={styles.row}>
                  <View style={styles.cell}>
                    <TextBox label="GST %" numeric placeholder="0" value={line.gst_percent}
                             onChange={onLine(i, "gst_percent")} />
                  </View>
                  {shown("GST Amt", plain(figures.gst))}
                </View>
                <View style={styles.lineTotal}>
                  <Text style={styles.lineTotalLabel}>Amount:</Text>
                  <Text style={styles.lineTotalValue}>{rupees(figures.amount)}</Text>
                </View>
              </View>
            );
          })}
          <Pressable style={styles.addRow} onPress={() => setLines((cur) => [...cur, emptyLine()])}
                     accessibilityRole="button">
            <AppIcon name="plus" size={18} color={colors.tint} />
            <Text style={styles.addRowText}>Add Item</Text>
          </Pressable>
          <View style={styles.panel}>
            {([
              ["Total Quantity", plain(totals.quantity)], ["Total Free Qty", plain(totals.free)],
              ["Total Taxable Amt", rupees(totals.before)], ["Total GST Amt", rupees(totals.gst)],
              ["Total Amount", rupees(totals.amount)],
            ] as const).map(([label, figure]) => (
              <View key={label} style={styles.totalRow}>
                <Text style={styles.value}>{label}</Text>
                <Text style={styles.totalValue}>{figure}</Text>
              </View>
            ))}
          </View>
        </Section>

        <Section number={3} icon="file-document-outline" title="Terms & Conditions"
                 open={open.terms} onToggle={toggle("terms")}>
          <Pressable style={styles.box} onPress={() => setPicking({ kind: "terms" })}
                     accessibilityLabel="Terms from master">
            <Text style={[termsName ? styles.value : styles.placeholder, styles.boxMiddle]} numberOfLines={1}>
              {termsName ?? "Select terms"}
            </Text>
            <AppIcon name="menu-down" size={18} color={colors.text} />
          </Pressable>
          {termsText ? <Text style={styles.value}>{termsText}</Text> : null}
        </Section>

        <Section number={4} icon="calculator-variant-outline" title="Invoice Summary"
                 open={open.summary} onToggle={toggle("summary")}>
          <Box label="Amount in Words">
            <Text style={styles.value}>
              {totals.grand > 0 ? amountInWords(totals.grand) : "Calculated automatically when the invoice is saved."}
            </Text>
          </Box>
          <View style={styles.panel}>
            <Pressable style={styles.totalRow} onPress={() => setPrintBank((v) => !v)}
                       accessibilityRole="switch" accessibilityState={{ checked: printBank }}>
              <Text style={styles.value}>Bank Details — Print</Text>
              <AppIcon
                name={printBank ? "toggle-switch" : "toggle-switch-off-outline"}
                size={40} color={printBank ? colors.success : colors.textFaint}
              />
            </Pressable>
            {([
              ["Bank Name", data.bank.name], ["A/C No.", data.bank.account_no],
              ["IFSC Code", data.bank.ifsc], ["Branch", data.bank.branch],
            ] as const).map(([label, figure]) => (
              <View key={label} style={styles.totalRow}>
                <Text style={styles.value}>{label}</Text>
                <Text style={styles.totalValue}>{figure || "—"}</Text>
              </View>
            ))}
          </View>
          <View style={styles.panel}>
            <View style={styles.totalRow}>
              <Text style={styles.value}>No. of Items</Text>
              <Text style={styles.totalValue}>{totals.items}</Text>
            </View>
            <View style={styles.totalRow}>
              <Text style={styles.value}>Total Before Tax</Text>
              <Text style={styles.totalValue}>{rupees(totals.before)}</Text>
            </View>
            <View style={styles.totalRow}>
              <Text style={styles.value}>Add : Other Charges</Text>
              <TextInput
                style={[styles.input, styles.discountInput]} value={head.other_charges_amount}
                onChangeText={set("other_charges_amount")} keyboardType="decimal-pad"
                placeholder="0" placeholderTextColor={colors.textFaint}
                accessibilityLabel="Other Charges"
              />
            </View>
            <View style={styles.totalRow}>
              <Text style={styles.value}>Taxable Amount</Text>
              <Text style={styles.totalValue}>{rupees(totals.taxable)}</Text>
            </View>
            <View style={styles.totalRow}>
              <Text style={styles.value}>Total GST</Text>
              <Text style={styles.totalValue}>{rupees(totals.gst)}</Text>
            </View>
            <View style={styles.totalRow}>
              <Text style={styles.value}>Round Off</Text>
              <Text style={styles.totalValue}>{plain(totals.roundOff)}</Text>
            </View>
          </View>
          <View style={styles.grand}>
            <Text style={styles.grandText}>Grand Total</Text>
            <Text style={styles.grandText}>{rupees(totals.grand)}</Text>
          </View>
        </Section>
      </KeyboardAwareScrollView>

      {picking?.kind === "type" ? (
        <PickSheet title="Transaction Type" value={head.transaction_type} onClose={() => setPicking(null)}
                   options={data.transaction_types.map((t) => ({ value: t.value, label: t.label }))}
                   onPick={set("transaction_type")} />
      ) : null}
      {picking?.kind === "customer" ? (
        <PickSheet title="Customer" value={head.customer} onClose={() => setPicking(null)}
                   options={customerOptions} onPick={chooseCustomer} />
      ) : null}
      {picking?.kind === "address" ? (
        <PickSheet title="Shipping Address" value={shipping.addressId} onClose={() => setPicking(null)}
                   options={shipping.options} onPick={shipping.pick} />
      ) : null}
      {picking?.kind === "branch" ? (
        <PickSheet title="Branch" value={head.branch} onClose={() => setPicking(null)}
                   options={data.branches.map((b) => ({ value: String(b.id), label: b.name }))}
                   onPick={set("branch")} />
      ) : null}
      {picking?.kind === "centre" ? (
        <PickSheet title="Organization Centre" value={head.organization_centre}
                   onClose={() => setPicking(null)}
                   options={data.centres.map((o) => ({ value: String(o.id), label: o.name }))}
                   onPick={set("organization_centre")} />
      ) : null}
      {picking?.kind === "terms" ? (
        <PickSheet title="Terms & Conditions" value={head.terms_conditions}
                   onClose={() => setPicking(null)}
                   options={data.terms.map((t) => ({ value: String(t.id), label: t.name }))}
                   onPick={set("terms_conditions")} />
      ) : null}
      {picking?.kind === "item" ? (
        <PickSheet title="Item" value={lines[picking.index]?.item ?? ""} onClose={() => setPicking(null)}
                   options={itemOptions(data.items,
                     lines.filter((_, i) => i !== picking.index).map((l) => l.item), "On invoice")}
                   onPick={(value) => chooseItem(picking.index, value)} />
      ) : null}
      <AddressSheet shipping={shipping} states={data.states} />
    </View>
  );
}
