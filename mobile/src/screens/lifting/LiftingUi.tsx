import React, { useState } from "react";
import { Pressable, Text, View } from "react-native";

import { AppIcon, IconName } from "@/components/AppIcon";
import { Badge } from "@/components/ui";
import { statusLabel, statusTone } from "@/domain/lifting";
import { makeStyles, radius, shadow, spacing, type, useTheme } from "@/theme";

/** The one green the lifting screens use for their main action, as in the mockup. */
export const GREEN = "#15803d";
export const GREEN_LIGHT = "#dcfce7";

/** Details · Weighment · Confirm. */
export function StepBar({ step, onPick, reachable }: {
  step: 1 | 2 | 3;
  onPick: (s: 1 | 2 | 3) => void;
  /** Steps the person may jump to; the rest are greyed. */
  reachable: (s: 1 | 2 | 3) => boolean;
}) {
  const styles = useStyles();
  const steps: [1 | 2 | 3, string][] = [[1, "Details"], [2, "Weighment"], [3, "Confirm"]];
  return (
    <View style={styles.stepBar}>
      {steps.map(([n, label], i) => {
        const done = n < step;
        const here = n === step;
        const ok = reachable(n);
        return (
          <React.Fragment key={n}>
            {i > 0 ? <View style={[styles.stepLine, (done || here) && styles.stepLineOn]} /> : null}
            <Pressable onPress={() => ok && onPick(n)} style={styles.stepItem} accessibilityRole="button"
                       accessibilityLabel={`Step ${n}: ${label}`} accessibilityState={{ selected: here, disabled: !ok }}>
              <View style={[styles.stepDot, here && styles.stepDotHere, done && styles.stepDotDone, !ok && !here && !done && styles.stepDotOff]}>
                {done ? <AppIcon name="check" size={14} color="#fff" /> : (
                  <Text style={[styles.stepNum, (here || done) && { color: "#fff" }]}>{n}</Text>
                )}
              </View>
              <Text style={[styles.stepLabel, here && styles.stepLabelHere]}>{label}</Text>
            </Pressable>
          </React.Fragment>
        );
      })}
    </View>
  );
}

/** A folding section with a tinted title bar, as in the mockup. */
export function LiftSection({ title, icon, children, open: initiallyOpen = true, right }: {
  title: string; icon?: IconName; children: React.ReactNode; open?: boolean; right?: React.ReactNode;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  const [open, setOpen] = useState(initiallyOpen);
  return (
    <View style={[styles.section, shadow(1)]}>
      <Pressable style={styles.sectionHead} onPress={() => setOpen((o) => !o)} accessibilityRole="button"
                 accessibilityState={{ expanded: open }}>
        {icon ? <AppIcon name={icon} size={16} color={GREEN} /> : null}
        <Text style={styles.sectionTitle}>{title}</Text>
        {right}
        <View style={{ flex: 1 }} />
        <AppIcon name={open ? "chevron-up" : "chevron-down"} size={18} color={colors.textMuted} />
      </Pressable>
      {open ? <View style={styles.sectionBody}>{children}</View> : null}
    </View>
  );
}

export function Pair({ children }: { children: React.ReactNode }) {
  const styles = useStyles();
  const kids = React.Children.toArray(children);
  return (
    <View style={styles.pair}>
      {kids.map((k, i) => <View key={i} style={styles.pairCell}>{k}</View>)}
    </View>
  );
}

/** A label over a read-only value. */
export function Fact({ label, value, strong, tone }: {
  label: string; value: string; strong?: boolean; tone?: "good" | "bad";
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  return (
    <View style={styles.fact}>
      <Text style={styles.factLabel}>{label}</Text>
      <Text style={[styles.factValue, strong && styles.factStrong,
        tone === "good" && { color: GREEN }, tone === "bad" && { color: colors.danger }]} numberOfLines={2}>
        {value || "—"}
      </Text>
    </View>
  );
}

/** A figure with a caption, for the running summary and the success screen. */
export function Figure({ label, value, big }: { label: string; value: string; big?: boolean }) {
  const styles = useStyles();
  return (
    <View style={styles.figure}>
      <Text style={[styles.figureValue, big && styles.figureBig]} numberOfLines={1} adjustsFontSizeToFit>{value}</Text>
      <Text style={styles.figureLabel}>{label}</Text>
    </View>
  );
}

export function StatusBadge({ status }: { status: string }) {
  return <Badge label={statusLabel(status)} tone={statusTone(status)} />;
}

const useStyles = makeStyles((colors) => ({
  stepBar: {
    flexDirection: "row", alignItems: "flex-start", justifyContent: "center",
    paddingVertical: spacing.md, paddingHorizontal: spacing.lg, backgroundColor: colors.surface,
    borderBottomWidth: 1, borderBottomColor: colors.border,
  },
  stepItem: { alignItems: "center", width: 84, gap: 4 },
  stepLine: { flex: 1, height: 2, backgroundColor: colors.border, marginTop: 13, marginHorizontal: -8 },
  stepLineOn: { backgroundColor: GREEN },
  stepDot: {
    width: 28, height: 28, borderRadius: 14, alignItems: "center", justifyContent: "center",
    backgroundColor: colors.surfaceAlt, borderWidth: 1, borderColor: colors.borderStrong,
  },
  stepDotHere: { backgroundColor: GREEN, borderColor: GREEN },
  stepDotDone: { backgroundColor: GREEN, borderColor: GREEN },
  stepDotOff: { opacity: 0.5 },
  stepNum: { ...type.label, color: colors.textMuted },
  stepLabel: { ...type.caption, color: colors.textMuted },
  stepLabelHere: { color: colors.text, fontWeight: "800" },

  section: { backgroundColor: colors.surface, borderRadius: radius.md, overflow: "hidden", marginBottom: spacing.md },
  sectionHead: {
    flexDirection: "row", alignItems: "center", gap: spacing.sm, paddingHorizontal: spacing.md,
    paddingVertical: spacing.sm + 2, backgroundColor: GREEN_LIGHT,
  },
  sectionTitle: { ...type.label, color: "#14532d", letterSpacing: 0.3 },
  sectionBody: { padding: spacing.md, gap: spacing.xs },

  pair: { flexDirection: "row", gap: spacing.md },
  pairCell: { flex: 1 },

  fact: { paddingVertical: 4, gap: 2 },
  factLabel: { ...type.caption, color: colors.textMuted },
  factValue: { ...type.body, color: colors.text },
  factStrong: { fontWeight: "800" },

  figure: { flex: 1, alignItems: "center", paddingVertical: spacing.xs },
  figureValue: { fontSize: 15, fontWeight: "800", color: colors.text },
  figureBig: { ...type.h2 },
  figureLabel: { ...type.caption, color: colors.textMuted, marginTop: 2 },
}));
