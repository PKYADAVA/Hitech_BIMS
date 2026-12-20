import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useEffect, useState } from "react";
import { Alert, Pressable, ScrollView, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { AppIcon, IconName } from "@/components/AppIcon";
import { Loading } from "@/components/ui";
import { listChallans } from "@/api/lifting";
import { Row } from "@/api/types";
import { challanHtml } from "@/domain/liftingChallanHtml";
import { kg, totals } from "@/domain/lifting";
import { LiftingDraft } from "@/domain/liftingDraft";
import { ModuleStackParams } from "@/navigation/types";
import { loadDraft } from "@/offline/liftingDraft";
import { usePermissionsStore } from "@/store/permissionsStore";
import { makeStyles, radius, spacing, type } from "@/theme";
import { printSheet, sharePdf } from "@/utils/printing";
import { docFromDraft } from "./doc";
import { Figure, GREEN, GREEN_LIGHT } from "./LiftingUi";

type Props = NativeStackScreenProps<ModuleStackParams, "LiftingCompleted">;

/**
 * The end of a lifting: posted, or kept on the phone to post when there is a signal.
 *
 * "Create Bird Sale Invoice" opens the existing Bird Sale form with the lifting already in it —
 * there is no second invoice screen. The challan's number rides along, so the sale that is saved
 * takes over the birds this challan has already taken off the flock.
 */
export function LiftingCompletedScreen({ route, navigation }: Props) {
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const { uuid, row: given } = route.params;
  const [seen, setSeen] = useState<Row | null>(null);
  const row = given ?? seen ?? undefined;
  const [draft, setDraft] = useState<LiftingDraft | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const canSell = usePermissionsStore((s) => s.canResource)("broiler-bird-sales", "broiler", "add");

  useEffect(() => { void loadDraft(uuid).then(setDraft); }, [uuid]);

  // Saved with no signal: look again every few seconds, and turn into the posted screen by
  // itself once the queue has taken the challan up and posted it.
  useEffect(() => {
    if (given) return undefined;
    let stop = false;
    const look = async () => {
      try {
        const page = await listChallans({ page_size: 20 });
        const hit = page.items.find((r) => String(r.client_uuid) === uuid);
        if (!stop && hit && hit.status === "posted") setSeen(hit);
      } catch { /* still no signal */ }
    };
    const timer = setInterval(() => void look(), 5000);
    return () => { stop = true; clearInterval(timer); };
  }, [given, uuid]);
  if (!draft) return <Loading />;

  const posted = !!row;
  const t = totals(draft.weighments);
  const doc = docFromDraft(draft, row);
  const prefill = row?.invoice_prefill as Record<string, unknown> | null | undefined;

  const run = async (name: string, work: () => Promise<void>) => {
    setBusy(name);
    try { await work(); }
    catch (e) { Alert.alert("Could not do that", (e as Error)?.message || "Please try again."); }
    finally { setBusy(null); }
  };

  const actions: { key: string; icon: IconName; label: string; sub?: string; onPress: () => void; show: boolean; primary?: boolean }[] = [
    {
      key: "invoice", icon: "file-document-edit-outline", label: "Create Bird Sale Invoice", sub: "Opens the Bird Sale form with this lifting",
      show: posted && !!prefill && canSell, primary: true,
      onPress: () => navigation.navigate("BirdSaleForm", { mode: "create", prefill: prefill as Record<string, unknown> }),
    },
    { key: "view", icon: "eye-outline", label: "View Challan", show: true,
      onPress: () => navigation.navigate("LiftingWizard", { uuid }) },
    { key: "print", icon: "printer-outline", label: "Print Challan", show: true,
      onPress: () => void run("print", () => printSheet(challanHtml(doc))) },
    { key: "share", icon: "share-variant-outline", label: "Share Challan", show: true,
      onPress: () => void run("share", () => sharePdf(challanHtml(doc), doc.challanNo)) },
  ];

  return (
    <ScrollView style={styles.screen} contentContainerStyle={[styles.body, { paddingBottom: insets.bottom + spacing.xl }]}>
      <View style={[styles.badge, !posted && styles.badgeWait]}>
        <AppIcon name={posted ? "check" : "cloud-upload-outline"} size={44} color="#fff" />
      </View>
      <Text style={styles.title}>{posted ? "Lifting Posted Successfully" : "Saved on this phone"}</Text>
      {!posted ? (
        <Text style={styles.sub}>
          There is no signal, so nothing has left the batch yet. It will post by itself when the phone is back online.
        </Text>
      ) : null}

      <View style={styles.card}>
        <Text style={styles.cardLabel}>Challan No.</Text>
        <Text style={styles.challan}>{doc.challanNo}</Text>
        <View style={styles.figures}>
          <Figure label="Birds" value={t.birds.toLocaleString("en-IN")} />
          <Figure label="Weight" value={`${kg(t.weight)} kg`} />
          <Figure label="Avg. Wt." value={`${t.average} kg`} />
        </View>
        <View style={styles.meta}>
          <Text style={styles.metaText}>Vehicle {draft.header.vehicle || "—"}</Text>
          <Text style={[styles.metaText, posted ? { color: GREEN } : { color: "#b45309" }]}>
            {posted ? "Posted" : "Pending sync"}
          </Text>
        </View>
      </View>

      {actions.filter((a) => a.show).map((a) => (
        <Pressable key={a.key} onPress={a.onPress} disabled={!!busy} accessibilityRole="button"
                   style={[styles.action, a.primary && styles.actionPrimary, busy === a.key && { opacity: 0.6 }]}>
          <AppIcon name={a.icon} size={24} color={a.primary ? "#fff" : GREEN} />
          <View style={{ flex: 1 }}>
            <Text style={[styles.actionLabel, a.primary && { color: "#fff" }]}>{a.label}</Text>
            {a.sub ? <Text style={[styles.actionSub, a.primary && { color: "#d1fae5" }]}>{a.sub}</Text> : null}
          </View>
        </Pressable>
      ))}

      <Pressable style={styles.action} accessibilityRole="button"
                 onPress={() => navigation.navigate("LiftingDashboard")}>
        <AppIcon name="view-dashboard-outline" size={24} color={GREEN} />
        <Text style={styles.actionLabel}>Back to Dashboard</Text>
      </Pressable>
      {canSell ? (
        <Pressable style={styles.again} onPress={() => navigation.navigate("LiftingWizard", {})}>
          <AppIcon name="plus" size={18} color={GREEN} />
          <Text style={styles.againText}>New Lifting</Text>
        </Pressable>
      ) : null}
    </ScrollView>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  body: { padding: spacing.lg, alignItems: "stretch", gap: spacing.md },
  badge: {
    width: 88, height: 88, borderRadius: 44, backgroundColor: GREEN, alignSelf: "center",
    alignItems: "center", justifyContent: "center", marginTop: spacing.lg,
  },
  badgeWait: { backgroundColor: "#d97706" },
  title: { ...type.h1, color: colors.text, textAlign: "center" },
  sub: { ...type.body, color: colors.textMuted, textAlign: "center" },
  card: {
    backgroundColor: colors.surface, borderRadius: radius.lg, padding: spacing.lg, gap: 4,
    borderWidth: 1, borderColor: colors.border,
  },
  cardLabel: { ...type.caption, color: colors.textMuted, textAlign: "center" },
  challan: { ...type.h2, color: colors.text, textAlign: "center", marginBottom: spacing.sm },
  figures: { flexDirection: "row", backgroundColor: "#ecfdf5", borderRadius: radius.md, padding: spacing.sm },
  meta: { flexDirection: "row", justifyContent: "space-between", marginTop: spacing.sm },
  metaText: { ...type.label, color: colors.textMuted },
  action: {
    flexDirection: "row", alignItems: "center", gap: spacing.md, padding: spacing.md, minHeight: 58,
    borderRadius: radius.md, borderWidth: 1, borderColor: colors.border, backgroundColor: colors.surface,
  },
  actionPrimary: { backgroundColor: GREEN, borderColor: GREEN },
  actionLabel: { ...type.title, color: colors.text },
  actionSub: { ...type.caption, color: colors.textMuted },
  again: {
    flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 6, height: 46,
    borderRadius: radius.pill, backgroundColor: GREEN_LIGHT,
  },
  againText: { ...type.label, color: "#14532d" },
}));
