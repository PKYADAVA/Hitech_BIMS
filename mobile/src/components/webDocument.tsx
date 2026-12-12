/**
 * The body of a document form laid out as the website's page: a heading per
 * block, each row of the web grid as a block of its own with the web's columns
 * in order, and the column totals at the foot. State and saving stay with
 * DocumentFormScreen; this only draws.
 */
import React, { useEffect, useState } from "react";
import { Pressable, Text, View } from "react-native";

import { AppIcon } from "@/components/AppIcon";
import { Box, DateBox, Option, PickSheet, TextBox, useDocumentStyles } from "@/components/documentForm";
import { Stacked, Title, useWebStyles } from "@/components/webForm";
import { DocConfig, DocField } from "@/config/documents";
import { columnTotal, previewNo } from "@/domain/gcPayment";
import { usePickerOptions } from "@/query/usePickerOptions";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";

type Dict = Record<string, string>;

function WebField({ field, values, onChange, dynamic }: {
  field: DocField; values: Dict; onChange: (v: string) => void; dynamic?: Option[];
}) {
  const styles = useWebStyles();
  const local = useStyles();
  const shared = useDocumentStyles();
  const value = values[field.name] ?? "";
  const [open, setOpen] = useState(false);
  const depends = field.dynamicOptions;
  const fetched = usePickerOptions(depends ? undefined : field.optionsPath, field.optionLabelKeys ?? []);

  // A saved row arrives with its choice made but its list not yet asked for.
  const parent = depends ? values[depends.on] ?? "" : "";
  const [own, setOwn] = useState<Option[]>([]);
  useEffect(() => {
    if (!depends || dynamic || !parent) return;
    let live = true;
    depends.load(parent).then((rows) => { if (live) setOwn(rows); }).catch(() => {});
    return () => { live = false; };
  }, [parent, dynamic]);

  // A list the server gives for the whole form, such as the payment modes.
  const [asked, setAsked] = useState<Option[]>([]);
  useEffect(() => {
    if (!field.loadOptions) return;
    let live = true;
    field.loadOptions().then((rows) => { if (live) setAsked(rows); }).catch(() => {});
    return () => { live = false; };
  }, []);

  if (field.type === "readonly") return <Stacked name={field.label} values={[value]} />;
  if (field.type === "date") {
    return (
      <View style={{ flexDirection: "row" }}>
        <DateBox label={field.label} value={value} onChange={onChange} required={field.required} />
      </View>
    );
  }
  if (field.type === "toggle") {
    return (
      <View>
        <Text style={styles.over}>{field.label}{field.required ? <Text style={shared.star}> *</Text> : null}</Text>
        <View style={local.chips}>
          {(field.options ?? []).map((o) => (
            <Pressable
              key={o.value} onPress={() => onChange(o.value)}
              style={[local.chip, value === o.value && local.chipOn]}
              accessibilityRole="button" accessibilityState={{ selected: value === o.value }}
            >
              <Text style={[local.chipText, value === o.value && local.chipTextOn]}>{o.label}</Text>
            </Pressable>
          ))}
        </View>
      </View>
    );
  }
  if (field.type === "select") {
    const options: Option[] = depends ? dynamic ?? (parent ? own : [])
      : field.options ?? (field.loadOptions ? asked : fetched.options);
    // A saved choice that has since left the list still shows its name.
    const text = options.find((o) => o.value === value)?.label ?? (field.loadOptions ? value : "");
    const empty = depends && !parent ? depends.emptyHint ?? "select"
      : fetched.unavailable ? "Not available offline" : "select";
    return (
      <>
        <Box label={field.label} required={field.required} right="chevron-down" onPress={() => setOpen(true)}>
          <Text style={text ? shared.value : shared.placeholder}>{text || empty}</Text>
        </Box>
        {open ? (
          <PickSheet title={field.label} options={options} value={value}
                     onPick={onChange} onClose={() => setOpen(false)} />
        ) : null}
      </>
    );
  }
  return (
    <TextBox
      label={field.label} value={value} onChange={onChange} required={field.required}
      placeholder={field.placeholder} numeric={field.type === "decimal" || field.type === "number"}
    />
  );
}

/** A row's fields in order, neighbours marked `half` sharing a line. */
function Fields({ fields, values, set, dynamic }: {
  fields: DocField[]; values: Dict; set: (key: string, val: string) => void;
  dynamic?: (name: string) => Option[] | undefined;
}) {
  const styles = useWebStyles();
  const one = (f: DocField) => (
    <WebField field={f} values={values} onChange={(v) => set(f.name, v)} dynamic={dynamic?.(f.name)} />
  );
  const out: React.ReactNode[] = [];
  for (let i = 0; i < fields.length; i += 1) {
    const f = fields[i];
    const next = fields[i + 1];
    if (f.half && next?.half) {
      out.push(
        <View key={f.name} style={styles.halves}>
          <View style={styles.half}>{one(f)}</View>
          <View style={styles.half}>{one(next)}</View>
        </View>,
      );
      i += 1;
    } else {
      out.push(<View key={f.name}>{one(f)}</View>);
    }
  }
  return <>{out}</>;
}

export function WebDocumentBody({
  doc, header, items, setHeaderKey, setItemKey, addItem, removeItem, dynamic, editing, savedNo,
}: {
  doc: DocConfig; header: Dict; items: Dict[];
  setHeaderKey: (key: string, val: string) => void;
  setItemKey: (idx: number, key: string, val: string) => void;
  addItem: () => void; removeItem: (idx: number) => void;
  dynamic: Record<string, Option[]>;
  editing: boolean;
  /** The number a saved record already carries. */
  savedNo?: string;
}) {
  const styles = useWebStyles();
  const local = useStyles();
  const { colors } = useTheme();
  const look = doc.webLook!;
  const [next, setNext] = useState("");
  useEffect(() => {
    if (editing || !look.nextNo) return;
    let live = true;
    // A preview only: the server issues the real number on save.
    look.nextNo().then((n) => { if (live) setNext(n); }).catch(() => {});
    return () => { live = false; };
  }, [editing]);

  return (
    <>
      <Title>{look.headerTitle}</Title>
      <Fields fields={doc.header} values={header} set={setHeaderKey} />

      <Title>{doc.itemTitle}</Title>
      {items.map((it, idx) => (
        <View key={idx} style={local.row}>
          <View style={local.rowHead}>
            <Text style={local.sr}>Sr. {idx + 1}</Text>
            {items.length > 1 ? (
              <Pressable hitSlop={8} onPress={() => removeItem(idx)}
                         accessibilityRole="button" accessibilityLabel={`Delete row ${idx + 1}`}>
                <AppIcon name="trash-can-outline" size={20} color={colors.danger} />
              </Pressable>
            ) : null}
          </View>
          {look.nextNo ? (
            <Stacked name="Trans No" values={[editing ? savedNo : previewNo(next, idx)]} />
          ) : null}
          <Fields
            fields={doc.itemFields} values={it}
            set={(key, val) => setItemKey(idx, key, val)}
            dynamic={(name) => dynamic[`${idx}:${name}`]}
          />
        </View>
      ))}
      {editing ? null : (
        <Pressable onPress={addItem} style={local.add} accessibilityRole="button">
          <Text style={local.addText}>＋ Add Row</Text>
        </Pressable>
      )}
      {look.totals ? (
        <View style={styles.halves}>
          {look.totals.map(([field, name]) => (
            <View key={field} style={styles.half}>
              <Stacked name={name} values={[columnTotal(items, field)]} />
            </View>
          ))}
        </View>
      ) : null}
    </>
  );
}

const useStyles = makeStyles((colors) => ({
  row: {
    gap: 6, padding: spacing.sm,
    borderWidth: 1, borderColor: colors.border, borderRadius: radius.md,
  },
  rowHead: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  sr: { ...type.title, color: colors.text },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: 6, marginTop: 4 },
  chip: {
    borderWidth: 1, borderColor: colors.borderStrong, borderRadius: radius.sm,
    paddingHorizontal: spacing.sm, paddingVertical: 6,
  },
  chipOn: { backgroundColor: colors.tint, borderColor: colors.tint },
  chipText: { ...type.caption, color: colors.text, fontWeight: "700" },
  chipTextOn: { color: "#fff" },
  add: {
    borderWidth: 1, borderStyle: "dashed", borderColor: colors.tint, borderRadius: radius.md,
    paddingVertical: spacing.sm, alignItems: "center",
  },
  addText: { ...type.label, color: colors.tint, fontWeight: "700" },
}));
