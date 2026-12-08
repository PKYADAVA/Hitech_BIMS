import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { useQueries, useQueryClient } from "@tanstack/react-query";
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";

import { ApiError } from "@/api/types";
import { AppIcon } from "@/components/AppIcon";
import { FormControl } from "@/components/form";
import { Button, Card, EmptyOrError, Loading } from "@/components/ui";
import { makeStyles, spacing, useTheme } from "@/theme";
import { notify } from "@/ui/confirm";

import { createBatch, fetchOptions, saveMasterBatch } from "./api";
import { BatchRow, batchBodies, batchFields, errorsByRow, missingIn, touched } from "./batch";
import { agreed } from "./confirms";
import { applyFills, drawable, narrowOptions, startingValues, toFormField } from "./fields";
import { findItem, useLayerManifest } from "./hooks";
import { LayerStackParams } from "./LayerStack";
import { captureEntryPoint } from "./location";
import { EntryPoint, pointFields, soon } from "./place";
import { LayerBatchResult, LayerField, LayerOption } from "./types";

/**
 * Several records in one go, as the web's table: the shared fields once, then a card per row. Which
 * fields go where, and what a choice fills in, is the server's description - this screen knows no
 * Layer document by name. All the rows are saved, or none.
 */
export function LayerBatchScreen({ route, navigation }: NativeStackScreenProps<LayerStackParams, "Batch">) {
  const { key, kind } = route.params;
  const styles = useStyles();
  const { colors } = useTheme();
  const qc = useQueryClient();
  const manifest = useLayerManifest();
  const item = findItem(manifest.data, kind, key);
  const rules = item?.multi;
  const parts = useMemo(
    () => (rules ? batchFields(drawable(item?.fields ?? []), rules) : { common: [], row: [] }),
    [item, rules]);

  const rowStart = useMemo(() => startingValues(parts.row), [parts]);
  const nextKey = useRef(2);
  const [common, setCommon] = useState<Record<string, string> | null>(null);
  const [rows, setRows] = useState<BatchRow[]>([]);
  const [commonErrors, setCommonErrors] = useState<Record<string, string>>({});
  const [fieldErrors, setFieldErrors] = useState<Record<number, Record<string, string>>>({});
  const [rowErrors, setRowErrors] = useState<Record<number, string[]>>({});
  const [banner, setBanner] = useState("");
  const [busy, setBusy] = useState(false);

  useLayoutEffect(() => {
    navigation.setOptions({ title: item ? `Several: ${item.title}` : "Layer" });
  }, [navigation, item]);

  useEffect(() => {
    if (common !== null || !rules) return;
    setCommon(startingValues(parts.common));
    setRows([{ key: 1, values: { ...rowStart } }]);
  }, [common, rules, parts, rowStart]);

  // Where the entries are being made, read once while the rows are filled in.
  const wantsPlace = kind === "doc" && !!item?.location;
  const placeRead = useRef<Promise<EntryPoint | null> | null>(null);
  useEffect(() => { if (wantsPlace) placeRead.current = captureEntryPoint(); }, [wantsPlace]);

  const pickers = [...parts.common, ...parts.row].filter((f) => f.type === "select" && f.options_url);
  const optionResults = useQueries({
    queries: pickers.map((f) => ({
      queryKey: ["layer", "options", f.options_url, null],
      queryFn: () => fetchOptions(f.options_url!), staleTime: 5 * 60_000,
    })),
  });
  const byField: Record<string, LayerOption[] | undefined> = {};
  pickers.forEach((f, i) => { byField[f.name] = optionResults[i].data; });

  if (manifest.isLoading || (rules && common === null)) return <Loading />;
  if (!item || !rules) return <EmptyOrError icon="🗂️" message="This screen is not available to you." />;
  const shared = common!;

  const control = (
    f: LayerField, values: Record<string, string>, value: string, error: string | undefined,
    onChange: (next: string) => void,
  ) => {
    const all = byField[f.name];
    const options = all ? narrowOptions(f, all, values, byField) : undefined;
    return (
      <FormControl key={f.name} field={toFormField(f, options)} value={value} values={values}
        error={error} onChange={onChange} />
    );
  };

  const changeRow = (rowKey: number, name: string, next: string) => {
    setRows((cur) => cur.map((r) => (r.key === rowKey ? { ...r, values: applyFills(item.fills, name, next, r.values) } : r)));
    setFieldErrors((cur) => ({ ...cur, [rowKey]: { ...(cur[rowKey] ?? {}), [name]: "" } }));
  };

  const addRow = () => {
    const added = { key: nextKey.current++, values: { ...rowStart } };
    setRows((cur) => [...cur, added]);
  };
  const removeRow = (rowKey: number) => setRows((cur) => cur.filter((r) => r.key !== rowKey));

  const submit = async (post: boolean) => {
    const filled = rows.filter((r) => touched(r, rowStart));
    if (!filled.length) { setBanner("Fill in at least one row."); return; }
    const gaps = missingIn(parts.common, shared);
    const perRow: Record<number, Record<string, string>> = {};
    for (const r of filled) {
      const found = missingIn(parts.row, r.values);
      if (Object.keys(found).length) perRow[r.key] = found;
    }
    setCommonErrors(gaps); setFieldErrors(perRow); setRowErrors({});
    if (Object.keys(gaps).length || Object.keys(perRow).length) { setBanner("Please fill the marked fields."); return; }
    if (!(await agreed(item.confirms, filled.map((r) => ({ ...shared, ...r.values }))))) return;

    setBusy(true); setBanner("");
    try {
      const count = `${filled.length} ${filled.length === 1 ? "entry" : "entries"}`;
      let result: LayerBatchResult;
      if (kind === "master") {
        result = await saveMasterBatch(rules.path, batchBodies(filled, shared));
      } else {
        // A reading still in progress gets a few seconds; the entries are never held up for it.
        const point = wantsPlace ? await soon(placeRead.current, 3000) : null;
        const bodies = batchBodies(filled, shared, pointFields(point) as Record<string, string>);
        const res = await createBatch(key, `${item.title} (${count})`, rules.path, bodies, post,
          shared.date || filled[0].values.date || null);
        if (res.queued) {
          notify("Saved on this phone",
            `${count} (${res.offlineNo}) will be sent together when there is a signal.`
            + (post ? " They will be posted then; if the ERP cannot post them, the Sync Center will tell you." : ""));
          navigation.goBack();
          return;
        }
        result = res.data as LayerBatchResult;
      }
      await qc.invalidateQueries({ queryKey: ["layer"] });
      if (result.warnings?.length) notify("Saved, not posted", result.warnings.join("\n"));
      else notify("Saved", `${result.count} saved${result.posted ? " and posted" : ""}.`);
      navigation.goBack();
    } catch (e) {
      if (e instanceof ApiError) {
        const named = errorsByRow(e.fields, filled);
        setRowErrors(named);
        setBanner(Object.keys(named).length ? "Nothing was saved. Correct the marked rows."
          : e.fields.non_field_errors?.join(" ") || e.message);
      } else {
        setBanner((e as Error)?.message ?? "Something went wrong.");
      }
    } finally {
      setBusy(false);
    }
  };

  const canPost = kind === "doc" && !!item.quick_post && !!item.may_post;

  return (
    <ScrollView contentContainerStyle={{ padding: spacing.lg, paddingBottom: 120 }} keyboardShouldPersistTaps="handled">
      {banner ? <Text style={styles.banner}>{banner}</Text> : null}
      {parts.common.length ? (
        <Card style={{ marginBottom: spacing.md }}>
          <Text style={styles.heading}>For every row</Text>
          {parts.common.map((f) => control(f, shared, shared[f.name] ?? "", commonErrors[f.name], (next) => {
            setCommon((cur) => ({ ...(cur ?? {}), [f.name]: next }));
            setCommonErrors((cur) => ({ ...cur, [f.name]: "" }));
          }))}
        </Card>
      ) : null}
      {rows.map((r, i) => (
        <Card key={r.key} style={{ marginBottom: spacing.md, ...(rowErrors[r.key] ? { borderColor: colors.danger, borderWidth: 1 } : {}) }}>
          <View style={styles.rowHead}>
            <Text style={styles.heading}>Row {i + 1}</Text>
            {rows.length > 1 ? (
              <Pressable hitSlop={10} onPress={() => removeRow(r.key)} accessibilityLabel={`Remove row ${i + 1}`}>
                <AppIcon name="close" size={18} color={colors.danger} />
              </Pressable>
            ) : null}
          </View>
          {rowErrors[r.key]?.map((text) => <Text key={text} style={styles.rowError}>{text}</Text>)}
          {parts.row.map((f) => control(f, { ...shared, ...r.values }, r.values[f.name] ?? "",
            fieldErrors[r.key]?.[f.name], (next) => changeRow(r.key, f.name, next)))}
        </Card>
      ))}
      {rows.length < rules.max_rows ? <Button title="Add row" variant="ghost" onPress={addRow} /> : null}
      {wantsPlace ? <Text style={styles.note}>This phone's location is saved with each entry, when it can be read.</Text> : null}
      <View style={{ marginTop: spacing.md, gap: spacing.sm }}>
        {kind === "master" ? (
          <Button title="Save all" loading={busy} onPress={() => submit(false)} />
        ) : (
          <>
            <Button title="Save all as drafts" variant={canPost ? "ghost" : "primary"} loading={busy} onPress={() => submit(false)} />
            {canPost ? <Button title="Save & post all" loading={busy} onPress={() => submit(true)} /> : null}
          </>
        )}
        <Button title="Cancel" variant="ghost" onPress={() => navigation.goBack()} />
      </View>
    </ScrollView>
  );
}

const useStyles = makeStyles((c) => ({
  banner: { color: c.danger, marginBottom: spacing.md, fontWeight: "600" },
  heading: { color: c.text, fontSize: 14, fontWeight: "800", marginBottom: spacing.sm },
  rowHead: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  rowError: { color: c.danger, fontSize: 12, marginBottom: spacing.xs },
  note: { color: c.textMuted, fontSize: 12, marginTop: spacing.sm },
}));
