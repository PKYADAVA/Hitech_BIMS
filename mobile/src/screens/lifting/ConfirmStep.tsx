import { usePermissionsStore } from "@/store/permissionsStore";
import React, { useState } from "react";
import { Alert, Image, Pressable, ScrollView, Text, TextInput, View } from "react-native";

import { AppIcon } from "@/components/AppIcon";
import { SignaturePad } from "@/components/SignaturePad";
import { capturePhoto, CapturePermissionError } from "@/capture";
import {
  CHECKLIST, checklistComplete, kg, stockImpact, totals,
} from "@/domain/lifting";
import { isLocked, LiftingDraft, patchDraft, supervisorName } from "@/domain/liftingDraft";
import { makeStyles, radius, shadow, spacing, type, useTheme } from "@/theme";
import { formatDateTime } from "@/utils/format";
import { ChallanRecord } from "./ChallanRecord";
import { Fact, Figure, GREEN, GREEN_LIGHT, LiftSection, Pair } from "./LiftingUi";

type Update = (f: (d: LiftingDraft) => LiftingDraft) => Promise<LiftingDraft | null>;

const stamp = (iso: string | null, fallback: string) => (iso ? formatDateTime(iso) : fallback);

/**
 * Step 3 — what the supervisor signs off.
 *
 * Everything is shown from the draft on the phone, so it reads the same with no signal; the
 * stock impact is the last figure the phone was given and is checked again by the server at the
 * moment of posting, which is the figure that counts.
 */
export function ConfirmStep({ draft, update, posting, problem, onPost }: {
  draft: LiftingDraft; update: Update; posting: boolean; problem: string | null; onPost: () => void;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  const locked = isLocked(draft);
  const [scrollable, setScrollable] = useState(true);
  const t = totals(draft.weighments);
  const impact = draft.stock.available == null ? null : stockImpact(draft.stock.available, t.birds);
  const now = () => new Date().toISOString();
  const patch = (change: Partial<LiftingDraft>) => update((d) => patchDraft(d, change, now()));
  const ready = checklistComplete(draft.checklist) && !!draft.supervisorSignature?.length && t.birds > 0;

  const canPhoto = usePermissionsStore((s) => s.canUpload)("ready-bird-lifting");

  const tick = (key: string) => {
    if (locked) return;
    void patch({ checklist: { ...draft.checklist, [key]: !draft.checklist[key] } });
  };

  const addPhoto = async (kind: "vehicle" | "dispatch") => {
    try {
      const shot = await capturePhoto();
      if (shot) await patch({ photos: { ...draft.photos, [kind]: [...draft.photos[kind], shot.uri] } });
    } catch (e) {
      if (e instanceof CapturePermissionError) Alert.alert("Camera needed", "Allow camera access to attach a photo.");
    }
  };
  const dropPhoto = (kind: "vehicle" | "dispatch", uri: string) =>
    patch({ photos: { ...draft.photos, [kind]: draft.photos[kind].filter((u) => u !== uri) } });

  return (
    <View style={{ flex: 1 }}>
      <ScrollView scrollEnabled={scrollable} keyboardShouldPersistTaps="handled"
                  contentContainerStyle={styles.body}>
        <LiftSection title="LIFTING SUMMARY" icon="clipboard-text-outline">
          <Pair>
            <Fact label="Challan No." value={draft.challanNo ?? "Auto on posting"} strong />
            <Fact label="Date" value={draft.header.date} />
          </Pair>
          <Pair>
            <Fact label="Farm" value={draft.labels.farm} />
            <Fact label="Batch" value={draft.labels.batch} />
          </Pair>
          <Pair>
            <Fact label="Farmer" value={draft.labels.farmer} />
            <Fact label="Buyer" value={draft.header.saleType === "customer" ? draft.labels.customer : "Farmer (buy-back)"} />
          </Pair>
          <Pair>
            <Fact label="Vehicle" value={draft.header.vehicle} />
            <Fact label="Driver" value={draft.header.driver} />
          </Pair>
          <Fact label="Supervisor" value={supervisorName(draft)} />
          <View style={styles.totals}>
            <Figure big label="Total Birds" value={t.birds.toLocaleString("en-IN")} />
            <Figure big label="Total Weight" value={`${kg(t.weight)}`} />
            <Figure big label="Avg Weight" value={t.average} />
          </View>
          <Text style={styles.sub}>{t.rows} weighment{t.rows === 1 ? "" : "s"} · weights in kg</Text>
        </LiftSection>

        <LiftSection title="LIFTING TIMINGS" icon="clock-outline">
          <Row label="Lifting start" value={stamp(draft.liftStart, "—")} />
          <Row label="Lifting end" value={stamp(draft.liftEnd, "Set when you post")} />
          <View style={styles.rowLine}>
            <Text style={styles.rowLabel}>Vehicle out</Text>
            <Text style={styles.rowValue}>{stamp(draft.vehicleOut, "Not yet")}</Text>
            {!locked ? (
              <Pressable onPress={() => patch({ vehicleOut: now() })} style={styles.mini}>
                <Text style={styles.miniText}>{draft.vehicleOut ? "Reset" : "Set now"}</Text>
              </Pressable>
            ) : null}
          </View>
        </LiftSection>

        <LiftSection title="BATCH STOCK IMPACT" icon="chart-box-outline">
          <Row label="Available birds" value={impact ? impact.available.toLocaleString("en-IN") : "Checked when you post"} />
          <Row label="Current lifting" value={`− ${t.birds.toLocaleString("en-IN")}`} />
          <View style={[styles.balance, impact?.over && styles.balanceBad]}>
            <Text style={[styles.balanceLabel, impact?.over && { color: colors.danger }]}>Closing balance</Text>
            <Text style={[styles.balanceValue, impact?.over && { color: colors.danger }]}>
              {impact ? impact.balance.toLocaleString("en-IN") : "—"}
            </Text>
          </View>
          {impact?.over ? (
            <Text style={styles.problem}>This is more birds than the batch holds. Correct the weighments before posting.</Text>
          ) : null}
          {draft.stock.feed.length ? (
            <View style={{ marginTop: spacing.sm }}>
              <Text style={styles.sub}>Feed stock on the farm</Text>
              {draft.stock.feed.map((f) => <Row key={f.name} label={f.name} value={`${f.balance}`} />)}
            </View>
          ) : null}
        </LiftSection>

        <LiftSection title="EVIDENCE" icon="camera-outline" open={false}>
          {(["vehicle", "dispatch"] as const).map((kind) => (
            <View key={kind} style={{ gap: 6 }}>
              <Text style={styles.sub}>{kind === "vehicle" ? "Vehicle photos" : "Dispatch photos"}</Text>
              <View style={styles.photos}>
                {draft.photos[kind].map((uri) => (
                  <Pressable key={uri} onLongPress={() => !locked && dropPhoto(kind, uri)}>
                    <Image source={{ uri }} style={styles.photo} />
                  </Pressable>
                ))}
                {!locked && canPhoto ? (
                  <Pressable style={[styles.photo, styles.photoAdd]} onPress={() => addPhoto(kind)}
                             accessibilityLabel={`Add ${kind} photo`}>
                    <AppIcon name="camera-plus-outline" size={22} color={GREEN} />
                  </Pressable>
                ) : null}
              </View>
            </View>
          ))}
          <Text style={styles.sub}>
            {draft.latitude ? `Location: ${draft.place || `${draft.latitude}, ${draft.longitude}`}` : "Location was not captured."}
          </Text>
        </LiftSection>

        <LiftSection title="VERIFICATION CHECKLIST" icon="check-decagram-outline">
          {CHECKLIST.map((c) => {
            const on = !!draft.checklist[c.key];
            return (
              <Pressable key={c.key} style={styles.check} onPress={() => tick(c.key)} accessibilityRole="checkbox"
                         accessibilityState={{ checked: on }}>
                <View style={[styles.box, on && styles.boxOn]}>
                  {on ? <AppIcon name="check" size={14} color="#fff" /> : null}
                </View>
                <Text style={styles.checkText}>{c.label}</Text>
              </Pressable>
            );
          })}
        </LiftSection>

        <LiftSection title="SIGNATURES" icon="draw">
          <SignaturePad label="Supervisor" value={draft.supervisorSignature} readOnly={locked}
                        onDrawing={(d) => setScrollable(!d)}
                        onChange={(s) => patch({ supervisorSignature: s })} />
          <SignaturePad label="Buyer / driver (optional)" value={draft.buyerSignature} readOnly={locked}
                        onDrawing={(d) => setScrollable(!d)}
                        onChange={(s) => patch({ buyerSignature: s })} />
          <Text style={styles.sub}>The supervisor's signature is required to post.</Text>
        </LiftSection>

        <LiftSection title="REMARKS" icon="note-text-outline" open={false}>
          <TextInput value={draft.remarks} onChangeText={(v) => patch({ remarks: v.slice(0, 255) })}
                     editable={!locked} multiline placeholder="Anything the office should know"
                     placeholderTextColor={colors.textFaint} style={styles.remarks} />
        </LiftSection>

        <ChallanRecord serverId={draft.serverId} />

        {problem ? <Text style={styles.problem}>{problem}</Text> : null}
      </ScrollView>

      {!locked ? (
        <View style={styles.footer}>
          <Pressable style={[styles.post, (!ready || posting) && { opacity: 0.55 }]} onPress={onPost}
                     disabled={posting} accessibilityRole="button" accessibilityLabel="Confirm and post lifting">
            <AppIcon name="check-circle-outline" size={22} color="#fff" />
            <Text style={styles.postText}>{posting ? "Posting…" : "CONFIRM & POST LIFTING"}</Text>
          </Pressable>
          {!ready ? (
            <Text style={styles.footNote}>Tick every item, sign, and have at least one weighment to post.</Text>
          ) : null}
        </View>
      ) : null}
    </View>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  const styles = useStyles();
  return (
    <View style={styles.rowLine}>
      <Text style={styles.rowLabel}>{label}</Text>
      <Text style={styles.rowValue}>{value}</Text>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  body: { padding: spacing.lg, paddingBottom: spacing.xxl },
  totals: {
    flexDirection: "row", backgroundColor: "#ecfdf5", borderRadius: radius.md, padding: spacing.sm,
    marginTop: spacing.sm,
  },
  sub: { ...type.caption, color: colors.textMuted },
  rowLine: { flexDirection: "row", alignItems: "center", paddingVertical: 5, gap: spacing.sm },
  rowLabel: { ...type.body, color: colors.textMuted, flex: 1 },
  rowValue: { ...type.body, color: colors.text, fontWeight: "700" },
  mini: { backgroundColor: GREEN_LIGHT, paddingHorizontal: spacing.md, paddingVertical: 5, borderRadius: radius.pill },
  miniText: { ...type.caption, color: "#14532d", fontWeight: "700" },
  balance: {
    flexDirection: "row", justifyContent: "space-between", alignItems: "center", backgroundColor: "#ecfdf5",
    borderRadius: radius.md, padding: spacing.md, marginTop: spacing.xs,
  },
  balanceBad: { backgroundColor: colors.dangerLight },
  balanceLabel: { ...type.label, color: "#14532d" },
  balanceValue: { ...type.h2, color: GREEN },
  photos: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  photo: { width: 64, height: 64, borderRadius: radius.sm, backgroundColor: colors.surfaceAlt },
  photoAdd: { alignItems: "center", justifyContent: "center", borderWidth: 1, borderColor: GREEN, borderStyle: "dashed", backgroundColor: "transparent" },
  check: { flexDirection: "row", alignItems: "center", gap: spacing.md, paddingVertical: spacing.sm },
  box: {
    width: 22, height: 22, borderRadius: 5, borderWidth: 1.5, borderColor: colors.borderStrong,
    alignItems: "center", justifyContent: "center", backgroundColor: colors.surface,
  },
  boxOn: { backgroundColor: GREEN, borderColor: GREEN },
  checkText: { ...type.body, color: colors.text, flex: 1 },
  remarks: {
    minHeight: 70, borderWidth: 1, borderColor: colors.borderStrong, borderRadius: radius.md, padding: spacing.md,
    color: colors.text, textAlignVertical: "top",
  },
  problem: {
    ...type.label, color: colors.danger, backgroundColor: colors.dangerLight, padding: spacing.md,
    borderRadius: radius.md, marginTop: spacing.sm,
  },
  footer: { padding: spacing.lg, backgroundColor: colors.surface, borderTopWidth: 1, borderTopColor: colors.border, gap: 6 },
  post: {
    flexDirection: "row", gap: spacing.sm, height: 56, borderRadius: radius.md, backgroundColor: GREEN,
    alignItems: "center", justifyContent: "center",
  },
  postText: { color: "#fff", fontSize: 16, fontWeight: "800", letterSpacing: 0.4 },
  footNote: { ...type.caption, color: colors.textMuted, textAlign: "center" },
}));

void shadow;
