import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Alert, Linking, Modal, Pressable, ScrollView, Text, TextInput, View } from "react-native";

import { FormControl } from "@/components/form";
import { Badge, Button, Card, DetailRow, EmptyOrError, Loading, SectionHeader } from "@/components/ui";
import { ApiError } from "@/api/types";
import { CapturedImage } from "@/capture";
import { makeStyles, spacing, useTheme } from "@/theme";

import { actOnDoc, actOnMaster, createDoc, fetchContext, deleteDoc, deleteMaster, fetchOptions, getDoc, getMaster, saveMaster, updateDoc, uploadAttachments } from "./api";
import { AttachmentPicker, AttachmentsCard } from "./Attachments";
import { agreed } from "./confirms";
import {
  NEEDS_REASON, WORKFLOW_LABELS, applyFills, drawable, narrowOptions, payloadOf, startingValues, statusTone, toFormField,
  withInitial,
} from "./fields";
import { arrange } from "./groups";
import { findItem, useLayerManifest } from "./hooks";
import { LayerStackParams } from "./LayerStack";
import { captureEntryPoint } from "./location";
import { EntryPoint, coordinate, pointFields, pointText, soon } from "./place";
import { LayerAttachment, LayerContext, LayerOption } from "./types";

/** Why a step is being taken: asked in a box, because Alert.prompt exists only on iOS. */
function ReasonModal({ title, onCancel, onConfirm }: {
  title: string; onCancel: () => void; onConfirm: (reason: string) => void;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  const [reason, setReason] = useState("");
  return (
    <Modal transparent animationType="fade" onRequestClose={onCancel}>
      <View style={styles.scrim}>
        <View style={styles.sheet}>
          <Text style={styles.sheetTitle}>{title}</Text>
          <TextInput value={reason} onChangeText={setReason} placeholder="Reason" multiline autoFocus
            placeholderTextColor={colors.textFaint} style={styles.reason} />
          <View style={{ flexDirection: "row", gap: spacing.sm }}>
            <View style={{ flex: 1 }}><Button title="Back" variant="ghost" onPress={onCancel} /></View>
            <View style={{ flex: 1 }}>
              <Button title="Confirm" disabled={!reason.trim()} onPress={() => onConfirm(reason.trim())} />
            </View>
          </View>
        </View>
      </View>
    </Modal>
  );
}

function errorText(e: unknown): { fields: Record<string, string>; banner: string } {
  if (e instanceof ApiError) {
    const fields: Record<string, string> = {};
    let banner = "";
    for (const [name, msgs] of Object.entries(e.fields)) {
      const text = (Array.isArray(msgs) ? msgs : [String(msgs)]).join(" ");
      if (name === "non_field_errors" || name === "amend_reason" || name === "reason") banner += `${text} `;
      else fields[name] = text;
    }
    return { fields, banner: (banner || (Object.keys(fields).length ? "Please correct the marked fields." : e.message)).trim() };
  }
  return { fields: {}, banner: (e as Error)?.message ?? "Something went wrong." };
}

/** What the form needs of whichever record it is editing; documents and masters differ in the rest. */
interface FormDetail {
  values: Record<string, unknown>;
  status?: string;
  status_label?: string;
  can_remove?: boolean;
  can_edit?: boolean;
  note?: string;
  needs_reason?: boolean;
  delete_note?: string;
  actions?: { name: string; label: string }[];
  attachments?: LayerAttachment[];
  can_attach?: boolean;
  can_detach?: boolean;
}

/**
 * Add or change a document. Every field, label, requirement and dropdown comes from the server's
 * description of the form; this screen knows no Layer document by name.
 */
export function LayerFormScreen({ route, navigation }: NativeStackScreenProps<LayerStackParams, "Form">) {
  const { key, id } = route.params;
  const kind = route.params.kind ?? "doc";
  const styles = useStyles();
  const { colors } = useTheme();
  const qc = useQueryClient();
  const manifest = useLayerManifest();
  const item = findItem(manifest.data, kind, key);
  // A document or a master: one form, whichever the server describes. Only documents have a workflow.
  const detail = useQuery<FormDetail>({
    queryKey: ["layer", kind, key, id],
    queryFn: async () => (kind === "doc" ? await getDoc(key, id!) : await getMaster(key, id!)) as unknown as FormDetail,
    enabled: !!id,
  });
  const fields = useMemo(() => drawable(item?.fields ?? []), [item]);
  const [values, setValues] = useState<Record<string, string> | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [banner, setBanner] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [askDelete, setAskDelete] = useState(false);
  const [files, setFiles] = useState<CapturedImage[]>([]);

  // Where a new field entry is being made. Read while the form is filled in, so saving does not wait for it.
  const wantsPlace = kind === "doc" && !id && !!item?.location;
  const [place, setPlace] = useState<EntryPoint | null>(null);
  const [placing, setPlacing] = useState(false);
  const [opened, setOpened] = useState<Record<string, boolean>>({});      // grade groups opened or closed by hand
  // The figures of the flock, shed or day the entry is for, asked of the server a moment after typing stops. With
  // no signal the last answer stays; an older server, which has no such address, simply shows none.
  const [context, setContext] = useState<LayerContext | null>(null);
  useEffect(() => {
    if (kind !== "doc" || !item?.context || values === null) return;
    const timer = setTimeout(() => {
      fetchContext(key, payloadOf(fields, values), id).then(setContext).catch(() => undefined);
    }, 700);
    return () => clearTimeout(timer);
  }, [kind, item?.context, key, id, fields, values]);
  const placeRead = useRef<Promise<EntryPoint | null> | null>(null);
  const readPlace = useCallback(() => {
    setPlacing(true);
    placeRead.current = captureEntryPoint().then((point) => {
      setPlace(point);
      setPlacing(false);
      return point;
    });
  }, []);
  useEffect(() => { if (wantsPlace) readPlace(); }, [wantsPlace, readPlace]);

  const pickers = fields.filter((f) => f.type === "select" && f.options_url);
  const optionResults = useQueries({
    queries: pickers.map((f) => ({
      // Editing asks for the record's own choices: a farm or shed switched off since is still among them.
      queryKey: ["layer", "options", f.options_url, id ?? null],
      queryFn: () => fetchOptions(f.options_url!, id ? { record: id } : undefined), staleTime: 5 * 60_000,
    })),
  });
  const byField: Record<string, LayerOption[] | undefined> = {};
  pickers.forEach((f, i) => { byField[f.name] = optionResults[i].data; });

  useLayoutEffect(() => {
    navigation.setOptions({ title: item ? `${id ? "Edit" : "New"} ${item.title}` : "Layer" });
  }, [navigation, item, id]);

  useEffect(() => {
    if (values !== null || !item) return;
    if (id && !detail.data) return;
    const start = startingValues(fields, id ? detail.data!.values : undefined);
    setValues(id ? start : withInitial(start, route.params.initial));
  }, [values, item, id, detail.data, fields, route.params.initial]);

  if (manifest.isLoading || (id && detail.isLoading) || (item && values === null)) return <Loading />;
  if (!item) return <EmptyOrError icon="🗂️" message="This screen is not available to you." />;

  const amending = kind === "doc" && !!detail.data && detail.data.status !== "draft";
  const v = values!;
  // A record in use (an active production standard) may be changed by those allowed, after a warning and with a reason.
  const inUse = kind === "master" && !!id && !!detail.data?.needs_reason && detail.data?.can_edit !== false;

  const confirmThenSave = () => {
    if (!inUse) { submit(false); return; }
    Alert.alert("Warning: this is in use", detail.data?.note ?? "", [
      { text: "Cancel", style: "cancel" },
      { text: "Save change", style: "destructive", onPress: () => submit(false) },
    ]);
  };

  const missing = () => {
    const out: Record<string, string> = {};
    for (const f of fields) if (f.required && !(v[f.name] ?? "").trim()) out[f.name] = "This field is required.";
    return out;
  };

  const submit = async (post: boolean) => {
    const gaps = missing();
    if (Object.keys(gaps).length) { setErrors(gaps); setBanner("Please fill the marked fields."); return; }
    if (amending && !reason.trim()) { setBanner("Give a reason for the correction."); return; }
    if (inUse && !reason.trim()) { setBanner("Give a reason for this change."); return; }
    if (!(await agreed(item.confirms, [v]))) return;
    setBusy(true); setErrors({}); setBanner("");
    try {
      const body = payloadOf(fields, v);
      if (kind === "master") {
        await saveMaster(key, inUse ? { ...body, amend_reason: reason.trim() } : body, id);
        await qc.invalidateQueries({ queryKey: ["layer"] });
        navigation.goBack();
        return;
      }
      if (id) {
        const saved = await updateDoc(key, id, amending ? { ...body, amend_reason: reason.trim() } : body);
        await qc.invalidateQueries({ queryKey: ["layer"] });
        navigation.replace("Detail", { key, id: saved.id });
        return;
      }
      // A reading still in progress gets a few seconds; the entry is never held up for it.
      const point = wantsPlace ? place ?? await soon(placeRead.current, 3000) : null;
      // Where the server takes them with the entry, the files travel (and wait for a signal) with it.
      const together = !!item.attachments?.with_entry;
      const res = await createDoc(key, item.title, { ...body, ...pointFields(point) }, post, v.date || null, point,
        together ? files : []);
      if (res.queued) {
        const kept = !files.length ? ""
          : together ? " Its files are kept with it and will be sent too."
          : " The files are not kept with it: attach them to the entry after it has been sent.";
        Alert.alert("Saved on this phone",
          `${item.title} ${res.offlineNo} will be sent when there is a signal.`
          + (post ? " It will be posted then; if the ERP cannot post it, the Sync Center will tell you." : "") + kept);
        navigation.goBack();
        return;
      }
      const saved = res.data as { id: number; warnings?: string[]; not_posted?: boolean };
      if (files.length && !together) {
        // The entry is saved either way; a file that cannot go now is added from the entry's own screen.
        try {
          const sent = await uploadAttachments("docs", key, saved.id, files);
          if (sent.refused?.length) Alert.alert("Some files were left out", sent.refused.join("\n"));
        } catch {
          Alert.alert("Saved, without its files", "The entry saved; its files did not. Add them from the entry.");
        }
      }
      await qc.invalidateQueries({ queryKey: ["layer"] });
      if (saved.warnings?.length) {
        Alert.alert(saved.not_posted === false ? "Saved, check these" : "Saved, not posted", saved.warnings.join("\n"));
      }
      navigation.replace("Detail", { key, id: saved.id });
    } catch (e) {
      const t = errorText(e);
      setErrors(t.fields); setBanner(t.banner);
    } finally {
      setBusy(false);
    }
  };

  // A master the server says is locked is read here, not edited.
  const locked = kind === "master" && !!id && detail.data?.can_edit === false;
  const stepMaster = async (name: string) => {
    setBusy(true); setBanner("");
    try {
      const done = await actOnMaster(key, id!, name);
      await qc.invalidateQueries({ queryKey: ["layer"] });
      // A step may hand back another record (New version): open that one.
      if (done.id !== id) navigation.replace("Form", { key, id: done.id, kind: "master" });
    } catch (e) { setBanner(errorText(e).banner); } finally { setBusy(false); }
  };

  const dropMaster = async (why: string) => {
    setBusy(true); setAskDelete(false);
    try {
      await deleteMaster(key, id!, why);
      await qc.invalidateQueries({ queryKey: ["layer"] });
      navigation.goBack();
    } catch (e) { setBanner(errorText(e).banner); } finally { setBusy(false); }
  };

  const removeMaster = () => {
    if (detail.data?.needs_reason) { setAskDelete(true); return; }
    Alert.alert("Delete this?", detail.data ? String((detail.data as { title?: string }).title ?? "") : "", [
      { text: "Keep", style: "cancel" },
      { text: "Delete", style: "destructive", onPress: async () => {
          setBusy(true);
          try {
            await deleteMaster(key, id!);
            await qc.invalidateQueries({ queryKey: ["layer"] });
            navigation.goBack();
          } catch (e) { setBanner(errorText(e).banner); } finally { setBusy(false); }
        } },
    ]);
  };

  const fillCoordinates = async () => {
    setPlacing(true);
    const point = await captureEntryPoint();
    setPlacing(false);
    if (!point) {
      Alert.alert("No location", "Switch location on and allow it for this app, then try again.");
      return;
    }
    setValues((cur) => {
      const next = { ...(cur ?? {}) };
      for (const f of fields) if (f.gps) next[f.name] = coordinate(f.gps === "latitude" ? point.latitude : point.longitude);
      return next;
    });
  };

  return (
    <ScrollView contentContainerStyle={{ padding: spacing.lg, paddingBottom: 120 }} keyboardShouldPersistTaps="handled">
      {amending ? (
        <Card style={{ marginBottom: spacing.md }}>
          <Text style={styles.note}>This document is {(detail.data!.status_label ?? "").toLowerCase()}. Saving corrects it: the earlier
            entries are reversed and the new figures posted, and the change is logged with your reason.</Text>
        </Card>
      ) : null}
      {inUse && detail.data?.note ? <Text style={styles.banner}>Warning: {detail.data.note}</Text> : null}
      {askDelete ? (
        <ReasonModal title={`Warning: ${detail.data?.delete_note ?? ""} Why delete it?`}
          onCancel={() => setAskDelete(false)} onConfirm={dropMaster} />
      ) : null}
      {locked && detail.data?.note ? (
        <Card style={{ marginBottom: spacing.md }}><Text style={styles.note}>{detail.data.note}</Text></Card>
      ) : null}
      {banner ? <Text style={styles.banner}>{banner}</Text> : null}
      {context ? (
        <Card style={{ marginBottom: spacing.md }}>
          <Text style={styles.groupTitle}>{context.title}</Text>
          {context.items.map(([label, value, problem], i) => (
            <DetailRow key={`c${i}`} label={label} value={problem ? `${value} !` : value} />
          ))}
          {context.notes.map((note, i) => (
            <Text key={`n${i}`} style={[styles.note, note.problem && { color: colors.danger }]}>{note.text}</Text>
          ))}
        </Card>
      ) : null}
      {arrange(fields, v, opened).map((entry) => {
        if (entry.kind === "header") {
          return (
            <Pressable key={`group-${entry.group}`} accessibilityRole="button" style={styles.groupHead}
              onPress={() => setOpened((cur) => ({ ...cur, [entry.group]: !entry.open }))}>
              <Text style={styles.groupTitle}>{entry.group}</Text>
              <Text style={styles.groupNote}>{entry.filled ? `${entry.filled} filled in` : ""}  {entry.open ? "▲" : "▼"}</Text>
            </Pressable>
          );
        }
        const f = entry.field;
        const all = byField[f.name];
        const options = all ? narrowOptions(f, all, v, byField,
          id && detail.data ? startingValues(fields, detail.data.values) : undefined) : undefined;
        return (
          <React.Fragment key={f.name}>
            <FormControl field={toFormField(f, options)} value={v[f.name] ?? ""} values={v}
              error={errors[f.name]}
              onChange={(next) => {
                setValues((cur) => applyFills(item.fills, f.name, next, cur ?? {}));
                if (errors[f.name]) setErrors((e) => ({ ...e, [f.name]: "" }));
              }} />
            {f.gps === "longitude" && !locked ? (
              <View style={{ marginBottom: spacing.md }}>
                <Button title="Use my current location" variant="ghost" loading={placing} onPress={fillCoordinates} />
              </View>
            ) : null}
          </React.Fragment>
        );
      })}
      {amending ? (
        <FormControl field={{ name: "amend_reason", label: "Reason for the correction", type: "textarea", required: true }}
          value={reason} onChange={setReason} />
      ) : null}
      {inUse ? (
        <FormControl field={{ name: "amend_reason", label: "Reason for the change", type: "textarea", required: true }}
          value={reason} onChange={setReason} />
      ) : null}
      {wantsPlace ? (
        <Card style={{ marginTop: spacing.sm }}>
          <Text style={styles.note}>
            {place ? `Location: ${pointText(place)}` : placing ? "Reading this phone's location…"
              : "Location not available. The entry can be saved without it."}
          </Text>
          {!place && !placing ? (
            <View style={{ marginTop: spacing.sm }}><Button title="Try again" variant="ghost" onPress={readPlace} /></View>
          ) : null}
        </Card>
      ) : null}
      {kind === "doc" && !id && item.attachments && item.actions.add ? (
        <Card style={{ marginTop: spacing.sm }}>
          <Text style={styles.note}>Attachments - saved with the entry. Pictures and PDF, up to {item.attachments.max_mb} MB each.</Text>
          <View style={{ marginTop: spacing.sm }}>
            <AttachmentPicker rules={item.attachments} kind="" files={files} onChange={setFiles} />
          </View>
        </Card>
      ) : null}
      {kind === "master" && id && item.attachments && detail.data?.attachments ? (
        <AttachmentsCard kind="masters" recordKey={key} id={id} rules={item.attachments}
          files={detail.data.attachments}
          canAttach={!!detail.data.can_attach}
          canDetach={!!detail.data.can_detach}
          onChanged={() => detail.refetch()} />
      ) : null}
      <View style={{ marginTop: spacing.md, gap: spacing.sm }}>
        {kind === "master" ? (
          <>
            {locked ? null : <Button title="Save" loading={busy} onPress={confirmThenSave} />}
            {(detail.data?.actions ?? []).map((a) => (
              <Button key={a.name} title={a.label} variant="ghost" loading={busy} onPress={() => stepMaster(a.name)} />
            ))}
            {id && detail.data?.can_remove ? <Button title="Delete" variant="danger" onPress={removeMaster} /> : null}
          </>
        ) : id ? (
          <Button title={amending ? "Save correction" : "Save"} loading={busy} onPress={() => submit(false)} />
        ) : (
          <>
            <Button title="Save as draft" variant={item.quick_post && item.may_post ? "ghost" : "primary"} loading={busy}
              onPress={() => submit(false)} />
            {item.quick_post && item.may_post ? <Button title="Save & post" loading={busy} onPress={() => submit(true)} /> : null}
          </>
        )}
        <Button title="Cancel" variant="ghost" onPress={() => navigation.goBack()} />
      </View>
    </ScrollView>
  );
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "2026-03-10T14:05:00+05:30" as "10-Mar-2026 14:05", the date style used everywhere else in Layer. */
function trailTime(iso: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}:\d{2})/.exec(iso);
  return m ? `${m[3]}-${MONTHS[Number(m[2]) - 1]}-${m[1]} ${m[4]}` : iso.slice(0, 16).replace("T", " ");
}

/** One document: its figures, the steps open to this user, and its trail. */
export function LayerDetailScreen({ route, navigation }: NativeStackScreenProps<LayerStackParams, "Detail">) {
  const { key, id } = route.params;
  const styles = useStyles();
  const qc = useQueryClient();
  const manifest = useLayerManifest();
  const item = findItem(manifest.data, "doc", key);
  const q = useQuery({ queryKey: ["layer", "doc", key, id], queryFn: () => getDoc(key, id), staleTime: 0 });
  const [ask, setAsk] = useState<null | { title: string; run: (reason: string) => Promise<void> }>(null);
  const [busy, setBusy] = useState(false);

  useLayoutEffect(() => { navigation.setOptions({ title: item?.title ?? "Layer" }); }, [navigation, item?.title]);
  useEffect(() => navigation.addListener("focus", () => { q.refetch(); }), [navigation, q]);

  if (q.isLoading) return <Loading />;
  if (q.isError || !q.data) {
    return <EmptyOrError icon="⚠️" message={(q.error as Error)?.message ?? "Could not load."} onRetry={q.refetch} />;
  }
  const d = q.data;
  const labelOf = Object.fromEntries((item?.fields ?? []).map((f) => [f.name, f.label]));
  const shown = drawable(item?.fields ?? []).filter((f) => (d.display[f.name] ?? "") !== "" && d.display[f.name] !== "-");

  const run = async (work: () => Promise<unknown>) => {
    setBusy(true);
    try { await work(); await qc.invalidateQueries({ queryKey: ["layer"] }); await q.refetch(); }
    catch (e) { Alert.alert("Not done", errorText(e).banner); }
    finally { setBusy(false); setAsk(null); }
  };

  const act = (action: string) => {
    if (NEEDS_REASON.has(action)) {
      setAsk({ title: `${WORKFLOW_LABELS[action] ?? action}: why?`, run: (reason) => run(() => actOnDoc(key, id, action, reason)) });
    } else {
      run(() => actOnDoc(key, id, action));
    }
  };

  const remove = () => {
    if (d.status === "draft") {
      Alert.alert("Delete this draft?", d.number, [
        { text: "Keep", style: "cancel" },
        { text: "Delete", style: "destructive", onPress: () => run(async () => { await deleteDoc(key, id); navigation.goBack(); }) },
      ]);
    } else {
      setAsk({ title: "Delete: why? Anything it posted is reversed first.",
        run: (reason) => run(async () => { await deleteDoc(key, id, reason); navigation.goBack(); }) });
    }
  };

  return (
    <>
      <ScrollView contentContainerStyle={{ padding: spacing.lg, paddingBottom: spacing.xxl }}>
        <View style={styles.head}>
          <Text style={styles.number}>{d.number}</Text>
          <Badge label={d.status_label} tone={statusTone(d.status)} />
        </View>
        {d.figure ? (
          <View style={{ marginBottom: spacing.md }}>
            <Text style={styles.figureValue}>{String(d.figure.value)}</Text>
            <Text style={styles.figureLabel}>{d.figure.label}</Text>
          </View>
        ) : null}
        <Card style={{ marginBottom: spacing.md }}>
          {shown.map((f) => <DetailRow key={f.name} label={labelOf[f.name] ?? f.name} value={d.display[f.name]} />)}
          {d.rows.map(([label, value], i) => <DetailRow key={`r${i}`} label={label} value={value} />)}
          {d.location ? (
            <View style={{ marginTop: spacing.sm }}>
              <Button title="Open in maps" variant="ghost" onPress={() => Linking.openURL(d.location!.map_url)} />
            </View>
          ) : null}
        </Card>
        {d.narration ? <Card style={{ marginBottom: spacing.md }}><Text style={styles.note}>{d.narration}</Text></Card> : null}

        <View style={{ gap: spacing.sm, marginBottom: spacing.md }}>
          {d.actions.map((a) => (
            <Button key={a} title={WORKFLOW_LABELS[a] ?? a} loading={busy}
              variant={a === "cancel" || a === "reject" ? "ghost" : "primary"} onPress={() => act(a)} />
          ))}
          {d.can_edit || d.can_amend ? (
            <Button title={d.can_edit ? "Edit" : "Correct"} variant="ghost" onPress={() => navigation.navigate("Form", { key, id })} />
          ) : null}
          {d.can_remove ? <Button title="Delete" variant="danger" onPress={remove} /> : null}
        </View>

        {item?.attachments && d.attachments ? (
          <AttachmentsCard kind="docs" recordKey={key} id={id} rules={item.attachments} files={d.attachments}
            canAttach={!!d.can_attach} canDetach={!!d.can_detach} onChanged={() => q.refetch()} />
        ) : null}

        {d.stock_links.length ? (
          <>
            <SectionHeader title="Stock moved" />
            <Card style={{ marginBottom: spacing.md }}>
              {d.stock_links.map((l, i) => (
                <DetailRow key={i} label={`${l.kind}: ${l.item}`} value={`${l.quantity} @ ${l.rate}`} />
              ))}
            </Card>
          </>
        ) : null}
        {d.stamps.length ? (
          <>
            <SectionHeader title="Trail" />
            <Card style={{ marginBottom: spacing.md }}>
              {d.stamps.map((s, i) => (
                <DetailRow key={i} label={s.label} value={`${trailTime(s.at)}${s.by ? ` · ${s.by}` : ""}`} />
              ))}
            </Card>
          </>
        ) : null}
        {d.history.length ? (
          <>
            <SectionHeader title="Corrections" />
            <Card>
              {d.history.map((h, i) => (
                <View key={i} style={{ marginBottom: spacing.sm }}>
                  <Text style={styles.note}>{h.action} by {h.by || "-"} · {h.at.slice(0, 16).replace("T", " ")}</Text>
                  <Text style={styles.note}>{h.reason}</Text>
                </View>
              ))}
            </Card>
          </>
        ) : null}
      </ScrollView>
      {ask ? <ReasonModal title={ask.title} onCancel={() => setAsk(null)} onConfirm={(r) => ask.run(r)} /> : null}
    </>
  );
}

const useStyles = makeStyles((c) => ({
  head: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginBottom: spacing.md },
  number: { color: c.text, fontSize: 20, fontWeight: "800" },
  groupHead: { flexDirection: "row", justifyContent: "space-between", alignItems: "center", paddingVertical: spacing.md,
    paddingHorizontal: spacing.md, marginBottom: spacing.sm, borderRadius: 10, backgroundColor: c.surface,
    borderWidth: 1, borderColor: c.borderStrong },
  groupTitle: { color: c.text, fontSize: 15, fontWeight: "700" },
  groupNote: { color: c.textMuted, fontSize: 13 },
  figureValue: { color: c.text, fontSize: 28, fontWeight: "800" },
  figureLabel: { color: c.textMuted, fontSize: 13 },
  note: { color: c.textMuted, fontSize: 13, lineHeight: 19 },
  banner: { color: c.danger, backgroundColor: c.dangerLight, padding: spacing.md, borderRadius: 10, marginBottom: spacing.md, fontWeight: "600" },
  scrim: { flex: 1, backgroundColor: "rgba(0,0,0,0.45)", justifyContent: "center", padding: spacing.lg },
  sheet: { backgroundColor: c.surface, borderRadius: 14, padding: spacing.lg, gap: spacing.md },
  sheetTitle: { color: c.text, fontSize: 16, fontWeight: "700" },
  reason: { borderWidth: 1, borderColor: c.border, borderRadius: 10, padding: spacing.md, minHeight: 80, color: c.text, textAlignVertical: "top" },
}));
