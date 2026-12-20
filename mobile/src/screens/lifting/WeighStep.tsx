import AsyncStorage from "@react-native-async-storage/async-storage";

import { usePermissionsStore } from "@/store/permissionsStore";
import React, { useEffect, useRef, useState } from "react";
import { Alert, Modal, Platform, Pressable, ScrollView, Text, TextInput, View } from "react-native";

import { AppIcon } from "@/components/AppIcon";
import { capturePhoto, CapturePermissionError } from "@/capture";
import {
  checkEntry, kg, lastPage, pageOf, PAGE_SIZE, parseBirds, parseWeight, rowsLeft, STANDARD_ROWS, totals,
  Weighment,
} from "@/domain/lifting";
import {
  addWeighment, deleteWeighment, editWeighment, isLocked, LiftingDraft, patchDraft,
} from "@/domain/liftingDraft";
import { newLocalId } from "@/offline/identity";
import { makeStyles, radius, shadow, spacing, type, useTheme } from "@/theme";
import { confirm } from "@/ui/confirm";
import { Figure, GREEN, GREEN_LIGHT } from "./LiftingUi";

/** The birds a crate usually holds, kept on this phone. Blank: each row keeps the birds of the row above. */
const PRESET_KEY = "lifting:preset-birds";

type Update = (f: (d: LiftingDraft) => LiftingDraft) => Promise<LiftingDraft | null>;

const clock = (iso: string) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: true });
};

/**
 * Step 2 — the weighing. Entry on one side of a switch, the records on the other.
 *
 * Built for a person with a crate in one hand: the bird count stays where it was left (it is
 * nearly always the same crate), the weight box takes focus again after every accept, and Accept
 * is one tap that writes to the phone and moves on — no pop-up per weighment.
 */
export function WeighStep({ draft, update, onChanged, onContinue }: {
  draft: LiftingDraft;
  update: Update;
  /** Called after any change to the rows, so the server copy can follow. */
  onChanged: () => void;
  onContinue: () => void;
}) {
  const styles = useStyles();
  const [tab, setTab] = useState<"entry" | "records">("entry");
  const t = totals(draft.weighments);
  return (
    <View style={{ flex: 1 }}>
      <View style={styles.switch}>
        {([["entry", "Weighment Entry"], ["records", `Records (${t.rows})`]] as const).map(([k, label]) => (
          <Pressable key={k} onPress={() => setTab(k)} style={[styles.switchBtn, tab === k && styles.switchOn]}
                     accessibilityRole="tab" accessibilityState={{ selected: tab === k }}>
            <Text style={[styles.switchText, tab === k && styles.switchTextOn]}>{label}</Text>
          </Pressable>
        ))}
      </View>
      {tab === "entry"
        ? <EntryPanel draft={draft} update={update} onChanged={onChanged}
                      onRecords={() => setTab("records")} onContinue={onContinue} />
        : <RecordsGrid draft={draft} update={update} onChanged={onChanged} />}
    </View>
  );
}

/* ------------------------------------------------------------------ entry */

function EntryPanel({ draft, update, onChanged, onRecords, onContinue }: {
  draft: LiftingDraft; update: Update; onChanged: () => void; onRecords: () => void; onContinue: () => void;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  const locked = isLocked(draft);
  const last = draft.weighments[draft.weighments.length - 1];
  const [birds, setBirds] = useState(last ? String(last.birds) : "");
  const [weight, setWeight] = useState("");
  const [preset, setPreset] = useState("");
  const [problem, setProblem] = useState<{ birds?: string; weight?: string }>({});
  const [busy, setBusy] = useState(false);

  // A preset set earlier starts the box off, every time the screen opens.
  useEffect(() => {
    void AsyncStorage.getItem(PRESET_KEY).then((v) => {
      if (v && /^\d+$/.test(v)) { setPreset(v); if (!locked) setBirds(v); }
    }).catch(() => undefined);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /** Keep the preset (or drop it when emptied): with one, the box returns to it; without, to the row above. */
  const commitPreset = () => {
    const v = preset.replace(/\D/g, "").replace(/^0+/, "");
    setPreset(v);
    if (v) { void AsyncStorage.setItem(PRESET_KEY, v).catch(() => undefined); setBirds(v); }
    else {
      void AsyncStorage.removeItem(PRESET_KEY).catch(() => undefined);
      setBirds(last ? String(last.birds) : "");
    }
  };
  const weightRef = useRef<TextInput>(null);
  const birdsRef = useRef<TextInput>(null);

  // Open on the field that is empty: the birds the first time, the weight every time after.
  useEffect(() => {
    const id = setTimeout(() => (birds ? weightRef : birdsRef).current?.focus(), 250);
    return () => clearTimeout(id);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const t = totals(draft.weighments);
  const shown = parseWeight(weight) ?? "0.000";
  const nextBirds = (parseBirds(birds) ?? 0) + t.birds;
  const available = draft.stock.available;
  const over = available != null && nextBirds > available;

  const bump = (by: number) => setBirds(String(Math.max(0, (parseBirds(birds) ?? 0) + by) || ""));

  const accept = async () => {
    if (busy || locked) return;
    const p = checkEntry(birds, weight);
    setProblem(p);
    if (p.birds || p.weight) { (p.birds ? birdsRef : weightRef).current?.focus(); return; }
    setBusy(true);
    try {
      const uuid = await newLocalId();
      await update((d) => addWeighment(d, {
        uuid, birds: parseBirds(birds)!, weight: parseWeight(weight)!, source: "manual",
      }, new Date().toISOString()));
      setWeight("");
      if (preset) setBirds(preset);                       // else the count stays, as the row above
      setProblem({});
      onChanged();
      // Straight to the next weighing.
      setTimeout(() => weightRef.current?.focus(), 50);
    } finally {
      setBusy(false);
    }
  };

  const canPhoto = usePermissionsStore((s) => s.canUpload)("ready-bird-lifting");

  const addPhoto = async () => {
    try {
      const shot = await capturePhoto();
      if (shot) await update((d) => patchDraft(d, {
        photos: { ...d.photos, dispatch: [...d.photos.dispatch, shot.uri] },
      }, new Date().toISOString()));
    } catch (e) {
      if (e instanceof CapturePermissionError) Alert.alert("Camera needed", "Allow camera access to attach a photo.");
    }
  };

  return (
    <View style={{ flex: 1 }}>
      <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
        <View style={[styles.panel, shadow(1)]}>
          <View style={styles.modeRow}>
            <View style={styles.mode}>
              <AppIcon name="keyboard-outline" size={14} color={GREEN} />
              <Text style={styles.modeText}>Manual entry</Text>
            </View>
            <Text style={styles.counter}>Entry {t.rows + 1}{t.rows < STANDARD_ROWS ? ` of ${STANDARD_ROWS}` : ""}</Text>
          </View>
          <Text style={styles.reading} adjustsFontSizeToFit numberOfLines={1} accessibilityLabel={`${shown} kilograms`}>
            {shown}<Text style={styles.readingUnit}> KG</Text>
          </Text>

          <View style={styles.inputs}>
            <View style={styles.inputCol}>
              <Text style={styles.inLabel}>Birds (Nos.)</Text>
              <View style={[styles.stepper, !!problem.birds && styles.bad]}>
                <Pressable style={styles.stepBtn} onPress={() => bump(-1)} disabled={locked} accessibilityLabel="One bird fewer">
                  <AppIcon name="minus" size={20} color={GREEN} />
                </Pressable>
                <TextInput ref={birdsRef} value={birds} onChangeText={(v) => setBirds(v.replace(/\D/g, ""))}
                           keyboardType="number-pad" returnKeyType="next" editable={!locked}
                           onSubmitEditing={() => weightRef.current?.focus()} selectTextOnFocus
                           style={styles.stepInput} placeholder="0" placeholderTextColor={colors.textFaint} />
                <Pressable style={styles.stepBtn} onPress={() => bump(1)} disabled={locked} accessibilityLabel="One bird more">
                  <AppIcon name="plus" size={20} color={GREEN} />
                </Pressable>
              </View>
              {problem.birds ? <Text style={styles.err}>{problem.birds}</Text> : null}
            </View>
            <View style={styles.inputCol}>
              <Text style={styles.inLabel}>Weight (Kg)</Text>
              <TextInput ref={weightRef} value={weight}
                         onChangeText={(v) => setWeight(v.replace(/[^0-9.,]/g, ""))}
                         keyboardType="decimal-pad" returnKeyType="done" editable={!locked}
                         onSubmitEditing={accept} blurOnSubmit={false}
                         style={[styles.weightInput, !!problem.weight && styles.bad]}
                         placeholder="0.000" placeholderTextColor={colors.textFaint} />
              {problem.weight ? <Text style={styles.err}>{problem.weight}</Text> : null}
            </View>
          </View>

          <View style={styles.presetRow}>
            <Text style={styles.presetLabel}>Preset birds / row</Text>
            <TextInput value={preset} onChangeText={(v) => setPreset(v.replace(/\D/g, ""))}
                       onEndEditing={commitPreset} onSubmitEditing={commitPreset}
                       keyboardType="number-pad" returnKeyType="done" editable={!locked} maxLength={5}
                       style={styles.presetInput} placeholder="none" placeholderTextColor={colors.textFaint}
                       accessibilityLabel="Preset birds per row" />
            <Text style={styles.presetHint}>fills each new row</Text>
          </View>

          {over ? (
            <Text style={styles.warn}>
              That makes {nextBirds.toLocaleString("en-IN")} birds — the batch holds {available!.toLocaleString("en-IN")}.
            </Text>
          ) : null}

          <Pressable style={[styles.accept, (busy || locked) && { opacity: 0.6 }]} onPress={accept}
                     disabled={busy || locked} accessibilityRole="button" accessibilityLabel="Accept weight">
            <AppIcon name="check" size={22} color="#fff" />
            <Text style={styles.acceptText}>Accept Weight</Text>
          </Pressable>

          <View style={styles.chips}>
            {canPhoto ? <Pressable style={styles.chip} onPress={addPhoto} disabled={locked}>
              <AppIcon name="camera-outline" size={16} color={colors.textMuted} />
              <Text style={styles.chipText}>Add Photo{draft.photos.dispatch.length ? ` (${draft.photos.dispatch.length})` : ""}</Text>
            </Pressable> : null}
            <View style={styles.chip}>
              <AppIcon name="map-marker-check-outline" size={16}
                       color={draft.latitude ? GREEN : colors.textFaint} />
              <Text style={styles.chipText}>{draft.latitude ? "GPS captured" : "GPS at start"}</Text>
            </View>
          </View>
        </View>

        <View style={[styles.summary, shadow(1)]}>
          <Text style={styles.summaryTitle}>Running Summary</Text>
          <View style={styles.figures}>
            <Figure label="Entries" value={`${t.rows}${t.rows <= STANDARD_ROWS ? ` / ${STANDARD_ROWS}` : ""}`} />
            <Figure label="Total Birds" value={t.birds.toLocaleString("en-IN")} />
            <Figure label="Total Wt (kg)" value={kg(t.weight)} />
            <Figure label="Avg Wt (kg)" value={t.average} />
          </View>
          {rowsLeft(t.rows) > 0 && t.rows > 0 ? (
            <Text style={styles.hintText}>Not every row has to be filled — continue whenever the lifting is done.</Text>
          ) : null}
        </View>
      </ScrollView>

      <View style={styles.footer}>
        <Pressable style={styles.ghost} onPress={onRecords}>
          <Text style={styles.ghostText}>View Records</Text>
        </Pressable>
        <Pressable style={[styles.primary, !t.rows && { opacity: 0.5 }]} onPress={onContinue} disabled={!t.rows}>
          <Text style={styles.primaryText}>Continue</Text>
          <AppIcon name="arrow-right" size={18} color="#fff" />
        </Pressable>
      </View>
    </View>
  );
}

/* ---------------------------------------------------------------- records */

function RecordsGrid({ draft, update, onChanged }: { draft: LiftingDraft; update: Update; onChanged: () => void }) {
  const styles = useStyles();
  const { colors } = useTheme();
  const locked = isLocked(draft);
  // Records open on the page holding the last filled row.
  const [page, setPage] = useState(() => lastPage(draft.weighments.length));
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState<{ uuid: string | null; birds: string; weight: string } | null>(null);
  const [problem, setProblem] = useState<{ birds?: string; weight?: string }>({});
  const view = pageOf(draft.weighments, page, search);
  const t = totals(draft.weighments);

  const startEdit = (w: Weighment) => setEditing({ uuid: w.uuid, birds: String(w.birds), weight: w.weight });
  const startAdd = () => setEditing({ uuid: null, birds: draft.weighments.length ? String(draft.weighments[draft.weighments.length - 1].birds) : "", weight: "" });

  const save = async () => {
    if (!editing) return;
    const p = checkEntry(editing.birds, editing.weight);
    setProblem(p);
    if (p.birds || p.weight) return;
    const birdsN = parseBirds(editing.birds)!;
    const weightN = parseWeight(editing.weight)!;
    const now = new Date().toISOString();
    if (editing.uuid) {
      await update((d) => editWeighment(d, editing.uuid!, { birds: birdsN, weight: weightN }, now));
    } else {
      const uuid = await newLocalId();
      await update((d) => addWeighment(d, { uuid, birds: birdsN, weight: weightN, source: "manual" }, now));
      setPage(lastPage(draft.weighments.length + 1));
    }
    setEditing(null);
    setProblem({});
    onChanged();
  };

  const remove = async (w: Weighment) => {
    const yes = await confirm({
      title: `Delete entry ${w.serial}?`,
      message: `${w.birds} birds, ${kg(w.weight)} kg. The entries after it move up by one.`,
      confirmLabel: "Delete", cancelLabel: "Keep",
    });
    if (!yes) return;
    await update((d) => deleteWeighment(d, w.uuid, new Date().toISOString()));
    onChanged();
  };

  const sourceText = (w: Weighment) => (w.source === "scale" ? "Scale" : "Manual");

  return (
    <View style={{ flex: 1 }}>
      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={{ paddingBottom: spacing.xl }}>
      <View style={styles.searchRow}>
        <View style={styles.search}>
          <AppIcon name="magnify" size={18} color={colors.textFaint} />
          <TextInput value={search} onChangeText={(v) => { setSearch(v.replace(/\D/g, "")); setPage(1); }}
                     placeholder="Search serial number" placeholderTextColor={colors.textFaint}
                     keyboardType="number-pad" style={styles.searchInput} />
        </View>
        <Pressable style={styles.jump} onPress={() => { setSearch(""); setPage(lastPage(draft.weighments.length)); }}
                   accessibilityLabel="Jump to the last entry">
          <AppIcon name="page-last" size={18} color={GREEN} />
          <Text style={styles.jumpText}>Last</Text>
        </Pressable>
      </View>

      <View style={[styles.grid, shadow(1)]}>
        <View style={[styles.gridRow, styles.gridHead]}>
          <Text style={[styles.cell, styles.cSl, styles.headText]}>Sl.</Text>
          <Text style={[styles.cell, styles.cBirds, styles.headText]}>Birds</Text>
          <Text style={[styles.cell, styles.cWeight, styles.headText]}>Weight (Kg)</Text>
          <Text style={[styles.cell, styles.cTime, styles.headText]}>Time</Text>
          <View style={styles.cAct} />
        </View>
        {view.rows.length === 0 ? (
          <Text style={styles.empty}>{search ? "No entry with that serial." : "No weighments yet."}</Text>
        ) : view.rows.map((w) => (
          <View key={w.uuid} style={styles.gridRow}>
            <Text style={[styles.cell, styles.cSl]}>{w.serial}</Text>
            <Text style={[styles.cell, styles.cBirds]}>{w.birds}</Text>
            <View style={styles.cWeight}>
              <Text style={styles.cell}>{w.weight}</Text>
              <Text style={styles.sub}>{sourceText(w)}</Text>
            </View>
            <Text style={[styles.cell, styles.cTime, styles.sub]}>{clock(w.capturedAt)}</Text>
            <View style={styles.cAct}>
              {!locked ? (
                <>
                  <Pressable onPress={() => startEdit(w)} hitSlop={8} accessibilityLabel={`Edit entry ${w.serial}`}>
                    <AppIcon name="pencil-outline" size={18} color={colors.textMuted} />
                  </Pressable>
                  <Pressable onPress={() => remove(w)} hitSlop={8} accessibilityLabel={`Delete entry ${w.serial}`}>
                    <AppIcon name="trash-can-outline" size={18} color={colors.danger} />
                  </Pressable>
                </>
              ) : null}
            </View>
          </View>
        ))}
      </View>

      {view.pages > 1 ? (
        <View style={styles.pager}>
          <Pressable onPress={() => setPage(1)} hitSlop={6}><AppIcon name="page-first" size={20} color={colors.textMuted} /></Pressable>
          <Pressable onPress={() => setPage(view.page - 1)} hitSlop={6}><AppIcon name="chevron-left" size={22} color={colors.textMuted} /></Pressable>
          <Text style={styles.pageText}>Page {view.page} of {view.pages}</Text>
          <Pressable onPress={() => setPage(view.page + 1)} hitSlop={6}><AppIcon name="chevron-right" size={22} color={colors.textMuted} /></Pressable>
          <Pressable onPress={() => setPage(view.pages)} hitSlop={6}><AppIcon name="page-last" size={20} color={colors.textMuted} /></Pressable>
        </View>
      ) : null}

      <View style={[styles.summary, shadow(1), { marginHorizontal: spacing.lg }]}>
        <View style={styles.figures}>
          <Figure label="Total Birds" value={t.birds.toLocaleString("en-IN")} />
          <Figure label="Total Wt (kg)" value={kg(t.weight)} />
          <Figure label="Avg Wt (kg)" value={t.average} />
        </View>
      </View>

      {!locked ? (
        <Pressable style={styles.addRow} onPress={startAdd}>
          <AppIcon name="plus" size={18} color={GREEN} />
          <Text style={styles.addRowText}>Add Row</Text>
        </Pressable>
      ) : null}
      </ScrollView>

      <Modal visible={!!editing} transparent animationType="fade" onRequestClose={() => setEditing(null)}>
        <View style={styles.modalBack}>
          <View style={styles.modal}>
            <Text style={styles.modalTitle}>
              {editing?.uuid ? `Edit entry ${draft.weighments.find((w) => w.uuid === editing.uuid)?.serial ?? ""}` : `New entry ${draft.weighments.length + 1}`}
            </Text>
            <Text style={styles.inLabel}>Birds (Nos.)</Text>
            <TextInput value={editing?.birds ?? ""} keyboardType="number-pad" autoFocus selectTextOnFocus
                       onChangeText={(v) => setEditing((e) => e && { ...e, birds: v.replace(/\D/g, "") })}
                       style={[styles.modalInput, !!problem.birds && styles.bad]} />
            {problem.birds ? <Text style={styles.err}>{problem.birds}</Text> : null}
            <Text style={[styles.inLabel, { marginTop: spacing.sm }]}>Weight (Kg)</Text>
            <TextInput value={editing?.weight ?? ""} keyboardType="decimal-pad" selectTextOnFocus
                       onChangeText={(v) => setEditing((e) => e && { ...e, weight: v.replace(/[^0-9.,]/g, "") })}
                       onSubmitEditing={save}
                       style={[styles.modalInput, !!problem.weight && styles.bad]} />
            {problem.weight ? <Text style={styles.err}>{problem.weight}</Text> : null}
            <View style={styles.modalBtns}>
              <Pressable style={styles.ghost} onPress={() => { setEditing(null); setProblem({}); }}>
                <Text style={styles.ghostText}>Cancel</Text>
              </Pressable>
              <Pressable style={styles.primary} onPress={save}>
                <Text style={styles.primaryText}>Save</Text>
              </Pressable>
            </View>
          </View>
        </View>
      </Modal>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  switch: {
    flexDirection: "row", margin: spacing.lg, marginBottom: spacing.sm, padding: 3,
    backgroundColor: colors.surfaceAlt, borderRadius: radius.pill,
  },
  switchBtn: { flex: 1, alignItems: "center", paddingVertical: spacing.sm, borderRadius: radius.pill },
  switchOn: { backgroundColor: GREEN },
  switchText: { ...type.label, color: colors.textMuted },
  switchTextOn: { color: "#fff" },

  body: { paddingHorizontal: spacing.lg, paddingBottom: spacing.lg, gap: spacing.md },
  panel: { backgroundColor: colors.surface, borderRadius: radius.lg, padding: spacing.lg, gap: spacing.sm },
  modeRow: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  mode: {
    flexDirection: "row", alignItems: "center", gap: 6, backgroundColor: GREEN_LIGHT,
    paddingHorizontal: spacing.sm, paddingVertical: 4, borderRadius: radius.pill,
  },
  modeText: { ...type.caption, color: "#14532d", fontWeight: "700" },
  counter: { ...type.caption, color: colors.textMuted },
  reading: { fontSize: 44, fontWeight: "800", color: colors.text, textAlign: "center", letterSpacing: -1, paddingVertical: spacing.xs },
  readingUnit: { fontSize: 22, fontWeight: "700", color: colors.textMuted },

  inputs: { flexDirection: "row", gap: spacing.md },
  presetRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm, marginTop: spacing.sm },
  presetLabel: { ...type.caption, color: colors.textMuted },
  presetInput: {
    minWidth: 64, height: 36, paddingHorizontal: spacing.sm, borderRadius: radius.sm, borderWidth: 1,
    borderColor: colors.border, color: colors.text, textAlign: "center", backgroundColor: colors.surface,
  },
  presetHint: { ...type.caption, color: colors.textFaint },
  inputCol: { flex: 1, gap: 4 },
  inLabel: { ...type.label, color: colors.textMuted },
  stepper: {
    flexDirection: "row", alignItems: "center", borderWidth: 1, borderColor: colors.borderStrong,
    borderRadius: radius.md, backgroundColor: colors.surface, height: 52,
  },
  stepBtn: { width: 44, height: 52, alignItems: "center", justifyContent: "center" },
  // minWidth 0: a web input otherwise keeps its intrinsic width and shoves the plus button out of the box.
  stepInput: {
    flex: 1, minWidth: 0, textAlign: "center", fontSize: 22, fontWeight: "800", color: colors.text, paddingVertical: 0,
    ...(Platform.OS === "web" ? ({ outlineStyle: "none" } as object) : null),
  },
  weightInput: {
    height: 52, borderWidth: 1, borderColor: colors.borderStrong, borderRadius: radius.md,
    textAlign: "center", fontSize: 22, fontWeight: "800", color: colors.text, backgroundColor: colors.surface,
    paddingVertical: 0,
  },
  bad: { borderColor: colors.danger },
  err: { ...type.caption, color: colors.danger },
  warn: { ...type.caption, color: "#b45309", backgroundColor: colors.warningLight, padding: spacing.sm, borderRadius: radius.sm },

  accept: {
    flexDirection: "row", alignItems: "center", justifyContent: "center", gap: spacing.sm,
    backgroundColor: GREEN, height: 56, borderRadius: radius.md, marginTop: spacing.xs,
  },
  acceptText: { color: "#fff", fontSize: 17, fontWeight: "800" },
  chips: { flexDirection: "row", gap: spacing.sm },
  chip: {
    flex: 1, flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 6, height: 40,
    borderWidth: 1, borderColor: colors.border, borderRadius: radius.md, backgroundColor: colors.surfaceAlt,
  },
  chipText: { ...type.caption, color: colors.textMuted, fontWeight: "600" },

  summary: { backgroundColor: colors.surface, borderRadius: radius.md, padding: spacing.md, gap: spacing.xs },
  summaryTitle: { ...type.label, color: colors.text },
  figures: { flexDirection: "row" },
  hintText: { ...type.caption, color: colors.textMuted, textAlign: "center" },

  footer: {
    flexDirection: "row", gap: spacing.md, padding: spacing.lg, backgroundColor: colors.surface,
    borderTopWidth: 1, borderTopColor: colors.border,
  },
  ghost: {
    flex: 1, height: 50, alignItems: "center", justifyContent: "center", borderRadius: radius.md,
    borderWidth: 1, borderColor: colors.borderStrong, backgroundColor: colors.surface,
  },
  ghostText: { ...type.title, color: colors.text },
  primary: {
    flex: 1, height: 50, flexDirection: "row", gap: spacing.sm, alignItems: "center", justifyContent: "center",
    borderRadius: radius.md, backgroundColor: GREEN,
  },
  primaryText: { ...type.title, color: "#fff", fontWeight: "800" },

  searchRow: { flexDirection: "row", gap: spacing.sm, paddingHorizontal: spacing.lg, marginBottom: spacing.sm },
  search: {
    flex: 1, flexDirection: "row", alignItems: "center", gap: 6, paddingHorizontal: spacing.md, height: 42,
    borderWidth: 1, borderColor: colors.border, borderRadius: radius.md, backgroundColor: colors.surface,
  },
  searchInput: { flex: 1, color: colors.text, paddingVertical: 0 },
  jump: {
    flexDirection: "row", alignItems: "center", gap: 4, paddingHorizontal: spacing.md, borderRadius: radius.md,
    backgroundColor: GREEN_LIGHT,
  },
  jumpText: { ...type.label, color: "#14532d" },

  grid: { marginHorizontal: spacing.lg, backgroundColor: colors.surface, borderRadius: radius.md, overflow: "hidden" },
  gridRow: {
    flexDirection: "row", alignItems: "center", paddingVertical: 9, paddingHorizontal: spacing.sm,
    borderBottomWidth: 1, borderBottomColor: colors.border,
  },
  gridHead: { backgroundColor: colors.surfaceAlt, paddingVertical: 8 },
  headText: { ...type.caption, fontWeight: "700", color: colors.textMuted },
  cell: { ...type.body, color: colors.text },
  sub: { ...type.caption, color: colors.textMuted },
  cSl: { width: 34 },
  cBirds: { width: 52 },
  cWeight: { flex: 1 },
  cTime: { width: 64 },
  cAct: { width: 62, flexDirection: "row", justifyContent: "flex-end", gap: spacing.md },
  empty: { ...type.body, color: colors.textMuted, textAlign: "center", padding: spacing.xl },

  pager: { flexDirection: "row", alignItems: "center", justifyContent: "center", gap: spacing.lg, paddingVertical: spacing.sm },
  pageText: { ...type.label, color: colors.textMuted },
  addRow: {
    flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 6, alignSelf: "center",
    paddingHorizontal: spacing.xl, height: 42, marginVertical: spacing.sm, borderRadius: radius.pill,
    borderWidth: 1, borderColor: GREEN,
  },
  addRowText: { ...type.label, color: GREEN },

  modalBack: { flex: 1, backgroundColor: "rgba(15,23,42,0.5)", justifyContent: "center", padding: spacing.xl },
  modal: { backgroundColor: colors.surface, borderRadius: radius.lg, padding: spacing.lg, gap: 4 },
  modalTitle: { ...type.h3, color: colors.text, marginBottom: spacing.sm },
  modalInput: {
    height: 50, borderWidth: 1, borderColor: colors.borderStrong, borderRadius: radius.md,
    paddingHorizontal: spacing.md, fontSize: 20, fontWeight: "700", color: colors.text, backgroundColor: colors.surface,
  },
  modalBtns: { flexDirection: "row", gap: spacing.md, marginTop: spacing.lg },
}));
