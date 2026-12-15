/** Pieces the Security & Access screens share. */
import { useQuery } from "@tanstack/react-query";
import React, { useState } from "react";
import { Pressable, Text, View } from "react-native";

import { DeviceAction, DeviceRow, deviceAction, fetchSecurityMe } from "@/api/security";
import { BadgeTone } from "@/components/ui";
import { deviceActions } from "@/domain/security";
import { queryClient } from "@/query/queryClient";
import { makeStyles, spacing, type } from "@/theme";
import { confirm, notify } from "@/ui/confirm";

const TONES: Record<string, BadgeTone> = {
  active: "success", trusted: "success", approved: "info", pending: "warning", untrusted: "warning",
  blocked: "danger",
};
export const toneFor = (label: string): BadgeTone => TONES[label.toLowerCase().replace(" ", "_")] ?? "neutral";

/** What this person may do in the module, from the server. */
export function useSecurityMe() {
  const query = useQuery({ queryKey: ["security", "me"], queryFn: fetchSecurityMe });
  return {
    ...query,
    permissions: query.data?.permissions ?? [],
    can: (code: string) => query.data?.permissions.includes(code) ?? false,
  };
}

export const refreshSecurity = () => queryClient.invalidateQueries({ queryKey: ["security"] });

/** Run something the server may refuse, and say so either way. */
export async function attempt(work: () => Promise<unknown>, done: string): Promise<boolean> {
  try {
    await work();
    notify("Done", done);
    return true;
  } catch (e) {
    notify("Not done", (e as Error)?.message ?? "Try again.");
    return false;
  } finally {
    void refreshSecurity();
  }
}

export function LinkButton({ title, onPress, danger, disabled }: {
  title: string;
  onPress: () => void;
  danger?: boolean;
  disabled?: boolean;
}) {
  const styles = useStyles();
  return (
    <Pressable onPress={onPress} disabled={disabled} hitSlop={6} accessibilityRole="button"
      style={[styles.button, danger && styles.danger, disabled && styles.off]}>
      <Text style={[styles.text, danger && styles.dangerText]}>{title}</Text>
    </Pressable>
  );
}

/** Approve, trust, block and revoke, as far as the status and the person's rights allow. */
export function DeviceButtons({ deviceId, status, trusted, own, permissions, extra }: {
  deviceId: number;
  status: DeviceRow["status"] | "";
  trusted: boolean;
  own?: boolean;
  permissions: string[];
  extra?: React.ReactNode;
}) {
  const styles = useStyles();
  const [busy, setBusy] = useState<DeviceAction | null>(null);
  const offered = deviceActions(status, trusted, permissions, own);
  if (!offered.length && !extra) return null;
  return (
    <View style={styles.row}>
      {extra}
      {offered.map((o) => (
        <LinkButton key={o.action} title={o.title} danger={o.destructive} disabled={busy !== null}
          onPress={async () => {
            if (!(await confirm({
              title: `${o.title} device`, message: o.message, confirmLabel: o.title,
              destructive: o.destructive,
            }))) return;
            setBusy(o.action);
            await attempt(() => deviceAction(o.action, deviceId), "The device is updated.");
            setBusy(null);
          }} />
      ))}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  row: { flexDirection: "row", flexWrap: "wrap", gap: spacing.xs, marginTop: spacing.sm },
  button: {
    borderWidth: 1, borderColor: colors.border, borderRadius: 8,
    paddingHorizontal: spacing.md, paddingVertical: 6, backgroundColor: colors.surface,
  },
  danger: { borderColor: colors.danger },
  off: { opacity: 0.5 },
  text: { ...type.caption, color: colors.tint, fontWeight: "700" },
  dangerText: { color: colors.danger },
}));
