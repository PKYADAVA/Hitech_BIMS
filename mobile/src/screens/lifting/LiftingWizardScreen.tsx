import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { cancelLifting, errorText, reopenOnServer, submitLifting } from "@/api/lifting";
import { requireLocation } from "@/capture";
import { Loading } from "@/components/ui";
import { AppIcon } from "@/components/AppIcon";
import { checkHeader, HeaderErrors, totals } from "@/domain/lifting";
import { isLocked, patchDraft } from "@/domain/liftingDraft";
import { ModuleStackParams } from "@/navigation/types";
import { removeDraft } from "@/offline/liftingDraft";
import { queryClient } from "@/query/queryClient";
import { usePermissionsStore } from "@/store/permissionsStore";
import { reverseGeocode } from "@/domain/reverseGeocode";
import { makeStyles, radius, spacing, type } from "@/theme";
import { confirm, notify } from "@/ui/confirm";
import { ConfirmStep } from "./ConfirmStep";
import { DetailsStep } from "./DetailsStep";
import { GREEN, StepBar } from "./LiftingUi";
import { ReasonModal } from "./ReasonModal";
import { useLiftingDraft } from "./useLiftingDraft";
import { WeighStep } from "./WeighStep";

type Props = NativeStackScreenProps<ModuleStackParams, "LiftingWizard">;

/** A fix, or nothing: the lifting is never held up waiting for a satellite. */
async function quickFix() {
  try {
    const point = await Promise.race([
      requireLocation(),
      new Promise<null>((resolve) => setTimeout(() => resolve(null), 7000)),
    ]);
    if (!point) return null;
    const found = await reverseGeocode(point.latitude, point.longitude).catch(() => null);
    return { latitude: String(point.latitude), longitude: String(point.longitude), place: found?.display ?? "" };
  } catch {
    return null;
  }
}

/**
 * Ready Bird Lifting, one screen holding the three steps so nothing typed is lost moving between
 * them. The draft behind it is on the phone's storage after every change (see useLiftingDraft).
 */
export function LiftingWizardScreen({ route, navigation }: Props) {
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const { draft, error, update, syncQuietly } = useLiftingDraft({
    uuid: route.params?.uuid, serverRow: route.params?.serverRow,
  });
  const [errors, setErrors] = useState<HeaderErrors>({});
  const [posting, setPosting] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [asking, setAsking] = useState(false);
  const canEdit = usePermissionsStore((s) => s.canResource)("ready-bird-lifting", "broiler", "edit");
  // Open batches the chosen farm has; -1 when the phone could not ask.
  const batchCount = useRef(-1);
  const seeded = useRef(false);

  useEffect(() => {
    if (draft && !seeded.current) {
      seeded.current = true;
      batchCount.current = draft.header.batch ? 1 : -1;
    }
  }, [draft]);

  /** Close the lifting for good: no birds leave the flock, and it can no longer be changed or posted. */
  const [cancelAsk, setCancelAsk] = useState(false);
  const cancelLift = async (reason: string) => {
    if (!draft || isLocked(draft)) return;
    setCancelAsk(false);
    try {
      await cancelLifting(draft, reason);
      await update((d) => patchDraft(d, { status: "cancelled" }, new Date().toISOString()));
      queryClient.invalidateQueries({ queryKey: ["lifting"] });
      navigation.goBack();
    } catch (e) {
      notify("Could not cancel", errorText(e));
    }
  };
  const cancelRef = useRef(() => setCancelAsk(true));
  cancelRef.current = () => setCancelAsk(true);
  /** Take a posted challan back for correction: the server puts its birds back, and this reopens from the server's copy. */
  const reopenLift = async (reason: string) => {
    if (!draft?.serverId) return;
    setAsking(false);
    try {
      await reopenOnServer(draft.serverId, reason);
      await removeDraft(draft.uuid);
      queryClient.invalidateQueries({ queryKey: ["lifting"] });
      navigation.replace("LiftingWizard", { serverRow: { id: draft.serverId, client_uuid: draft.uuid } });
    } catch (e) {
      notify("Could not reopen", errorText(e));
    }
  };
  const canCancel = !!draft && !isLocked(draft)
    && !!(draft.serverId || draft.weighments.length || draft.header.farm);

  useLayoutEffect(() => {
    navigation.setOptions({
      title: draft?.challanNo ?? "New Lifting",
      headerRight: () => draft && !isLocked(draft) ? (
        <View style={styles.headerActions}>
          <View style={styles.saved}>
            <AppIcon name="content-save-check-outline" size={14} color="#fff" />
            <Text style={styles.savedText}>Saved</Text>
          </View>
          {canCancel ? (
            <Pressable onPress={() => void cancelRef.current()} hitSlop={8} accessibilityRole="button"
                       accessibilityLabel="Cancel this lifting" style={styles.cancelBtn}>
              <AppIcon name="cancel" size={14} color="#fff" />
              <Text style={styles.savedText}>Cancel</Text>
            </Pressable>
          ) : null}
        </View>
      ) : null,
    });
  }, [navigation, draft?.challanNo, draft && isLocked(draft), canCancel, styles]);

  if (error) {
    return <View style={styles.center}><Text style={styles.errText}>{error}</Text></View>;
  }
  if (!draft) return <Loading label="Opening lifting…" />;

  const now = () => new Date().toISOString();
  const locked = isLocked(draft);
  const step = draft.step;
  const t = totals(draft.weighments);
  const headerOk = !Object.keys(checkHeader(draft.header, batchCount.current < 0 ? 1 : batchCount.current)).length;
  const goStep = (s: 1 | 2 | 3) => { void update((d) => patchDraft(d, { step: s }, now())); setProblem(null); };

  const start = async () => {
    const found = checkHeader(draft.header, batchCount.current < 0 ? 1 : batchCount.current);
    setErrors(found);
    if (Object.keys(found).length) return;
    setStarting(true);
    try {
      // Where the lifting was started, taken once and kept; a resumed draft keeps the first pin.
      const fix = draft.latitude ? null : await quickFix();
      await update((d) => patchDraft(d, {
        step: 2, liftStart: d.liftStart ?? now(),
        ...(fix ?? {}),
      }, now()));
      syncQuietly();
    } finally {
      setStarting(false);
    }
  };

  const post = async () => {
    if (posting) return;
    setProblem(null);
    const verified = Object.values(draft.checklist).every(Boolean);
    if (!t.birds) return setProblem("Record at least one weighment before posting.");
    if (!verified) return setProblem("Tick every item in the verification checklist.");
    if (!draft.supervisorSignature?.length) return setProblem("The supervisor's signature is required.");
    const yes = await confirm({
      title: "Post this lifting?",
      message: `${t.birds.toLocaleString("en-IN")} birds will be taken off ${draft.labels.batch || "the batch"}. `
        + "A posted challan cannot be edited.",
      confirmLabel: "Confirm & Post", cancelLabel: "Go back",
    });
    if (!yes) return;
    setPosting(true);
    try {
      const ready = await update((d) => patchDraft(d, {
        liftEnd: d.liftEnd ?? now(), vehicleOut: d.vehicleOut ?? now(), status: "pending_confirmation",
      }, now()));
      if (!ready) return;
      const result = await submitLifting(ready, (change) => { void update((c) => ({ ...c, ...change })); });
      queryClient.invalidateQueries({ queryKey: ["lifting"] });
      if (result.posted) {
        await update((c) => patchDraft(c, {
          status: "posted", queued: false, challanNo: String(result.posted!.challan_no ?? c.challanNo ?? ""),
        }, now()));
      } else {
        await update((c) => patchDraft(c, { queued: true }, now()));
      }
      navigation.replace("LiftingCompleted", { uuid: draft.uuid, row: result.posted ?? undefined });
    } catch (e) {
      setProblem(errorText(e));
    } finally {
      setPosting(false);
    }
  };

  return (
    <View style={styles.screen}>
      <ReasonModal open={asking} title="Reopen posted challan" confirmLabel="Reopen"
                   message="Its birds go back to the flock until it is posted again. Refused once a Bird Sale has been raised from it."
                   onClose={() => setAsking(false)} onSubmit={(r) => void reopenLift(r)} />
      <ReasonModal open={cancelAsk} title="Cancel this lifting" confirmLabel="Cancel Lifting" danger
                   message="It is closed with no birds taken off the batch, and cannot be reopened."
                   onClose={() => setCancelAsk(false)} onSubmit={(r) => void cancelLift(r)} />
      <StepBar step={step} onPick={goStep}
               reachable={(s) => s === 1 || (s === 2 && (headerOk || draft.weighments.length > 0 || locked))
                 || (s === 3 && (t.rows > 0))} />
      {locked ? (
        <View style={styles.banner}>
          <AppIcon name={draft.queued ? "cloud-upload-outline" : "lock-outline"} size={16} color="#92400e" />
          <Text style={styles.bannerText}>
            {draft.queued ? "Waiting to sync — it will post when the phone is back online." : "Posted — read only."}
          </Text>
          {draft.status === "posted" && !draft.queued && draft.serverId && canEdit ? (
            <Pressable onPress={() => setAsking(true)} hitSlop={8} accessibilityRole="button"
                       accessibilityLabel="Reopen to edit" style={styles.reopenBtn}>
              <AppIcon name="lock-open-variant-outline" size={14} color="#92400e" />
              <Text style={styles.reopenText}>Reopen</Text>
            </Pressable>
          ) : null}
        </View>
      ) : null}

      {step === 1 ? (
        <>
          <ScrollView contentContainerStyle={styles.scroll} keyboardShouldPersistTaps="handled">
            <DetailsStep draft={draft} update={update} errors={errors} setErrors={setErrors} batchCount={batchCount} />
          </ScrollView>
          <View style={[styles.footer, { paddingBottom: Math.max(insets.bottom, spacing.md) }]}>
            <Pressable style={[styles.start, starting && { opacity: 0.6 }]} onPress={locked ? () => goStep(2) : start}
                       disabled={starting} accessibilityRole="button">
              <Text style={styles.startText}>{locked ? "Next: Weighment" : starting ? "Starting…" : "Start Lifting"}</Text>
              <AppIcon name="arrow-right" size={20} color="#fff" />
            </Pressable>
          </View>
        </>
      ) : step === 2 ? (
        <WeighStep draft={draft} update={update} onChanged={syncQuietly} onContinue={() => goStep(3)} />
      ) : (
        <ConfirmStep draft={draft} update={update} posting={posting} problem={problem} onPost={post} />
      )}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  scroll: { padding: spacing.lg, paddingBottom: spacing.xxl },
  center: { flex: 1, alignItems: "center", justifyContent: "center", padding: spacing.xl },
  errText: { ...type.body, color: colors.danger, textAlign: "center" },
  footer: { padding: spacing.lg, backgroundColor: colors.surface, borderTopWidth: 1, borderTopColor: colors.border },
  start: {
    height: 56, borderRadius: radius.md, backgroundColor: GREEN, flexDirection: "row", gap: spacing.sm,
    alignItems: "center", justifyContent: "center",
  },
  startText: { color: "#fff", fontSize: 17, fontWeight: "800" },
  headerActions: { flexDirection: "row", alignItems: "center" },
  cancelBtn: {
    flexDirection: "row", alignItems: "center", gap: 4, marginRight: spacing.sm, paddingHorizontal: spacing.sm,
    paddingVertical: 4, borderRadius: radius.sm, backgroundColor: "rgba(255,255,255,0.18)",
  },
  saved: { flexDirection: "row", alignItems: "center", gap: 4, marginRight: spacing.md },
  savedText: { ...type.caption, color: "#fff" },
  banner: {
    flexDirection: "row", alignItems: "center", gap: spacing.sm, padding: spacing.md,
    backgroundColor: colors.warningLight,
  },
  bannerText: { ...type.label, color: "#92400e", flex: 1 },
  reopenBtn: {
    flexDirection: "row", alignItems: "center", gap: 4, paddingHorizontal: spacing.sm, paddingVertical: 5,
    borderRadius: radius.sm, borderWidth: 1, borderColor: "#92400e",
  },
  reopenText: { ...type.label, color: "#92400e" },
}));
