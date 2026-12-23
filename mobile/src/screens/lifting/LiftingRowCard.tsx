import React from "react";
import { Pressable, Text, View } from "react-native";

import { AppIcon, IconName } from "@/components/AppIcon";
import { Row } from "@/api/types";
import { kg, totals } from "@/domain/lifting";
import { LiftingDraft } from "@/domain/liftingDraft";
import { makeStyles, radius, shadow, spacing, type, useTheme } from "@/theme";
import { formatDate } from "@/utils/format";
import { StatusBadge } from "./LiftingUi";

/** One line of the dashboard's recent list and the register, whether it is on the server or only here. */
export interface LiftItem {
  key: string;
  challanNo: string;
  farm: string;
  batch: string;
  buyer: string;
  vehicle: string;
  date: string;
  birds: number;
  weight: string;
  status: string;
  /** Only on this phone, or waiting in the sync queue. */
  waiting: boolean;
  /** The Bird Sale raised from it, once there is one. */
  birdSale: string;
  /** Handed to the sync queue: read-only until the server confirms. */
  queued: boolean;
  /** The server's id for it; null while only the phone knows it. */
  serverId: number | null;
  uuid: string;
  /** Deleted on the website; only this phone's copy is left. */
  gone?: boolean;
  serverRow?: Row;
}

/** One button under a register card. */
export interface CardAction {
  key: string;
  label: string;
  icon: IconName;
  tone: "info" | "tint" | "warning" | "textMuted" | "danger";
  onPress: () => void;
  busy?: boolean;
}

const text = (v: unknown) => (v == null ? "" : String(v));

export function itemFromServer(r: Row): LiftItem {
  return {
    key: `s${r.id}`, challanNo: text(r.challan_no), farm: text(r.farm_label), batch: text(r.batch_label).replace(/\s*\(.*\)\s*$/, ""),
    buyer: text(r.customer_label) || text(r.farmer_label), vehicle: text(r.vehicle), date: text(r.date),
    birds: Number(r.total_birds) || 0, weight: Number(r.total_weight || 0).toFixed(3), status: text(r.status),
    waiting: false, birdSale: text(r.bird_sale_no), queued: false, serverId: Number(r.id) || null, uuid: text(r.client_uuid), serverRow: r,
  };
}

export function itemFromDraft(d: LiftingDraft, gone = false): LiftItem {
  const t = totals(d.weighments);
  return {
    key: `l${d.uuid}`, challanNo: d.challanNo ?? "Not synced yet", farm: d.labels.farm, batch: d.labels.batch,
    buyer: d.header.saleType === "customer" ? d.labels.customer : d.labels.farmer, vehicle: d.header.vehicle,
    date: d.header.date, birds: t.birds, weight: t.weight,
    status: d.queued ? "pending_confirmation" : d.status, waiting: true, birdSale: "", queued: d.queued, serverId: d.serverId,
    uuid: d.uuid, gone,
  };
}

export function LiftingRowCard({ item, onPress, actions }: {
  item: LiftItem; onPress: () => void;
  /** The register's Action column; the dashboard's recent list has none. */
  actions?: CardAction[];
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  return (
    <Pressable style={({ pressed }) => [styles.card, shadow(1), pressed && { opacity: 0.85 }]} onPress={onPress}
               accessibilityRole="button" accessibilityLabel={`Challan ${item.challanNo}, ${item.farm}`}>
      <View style={styles.top}>
        <Text style={styles.no}>{item.challanNo}</Text>
        <StatusBadge status={item.status} />
      </View>
      <Text style={styles.farm} numberOfLines={1}>
        {item.farm}{item.batch ? ` / ${item.batch}` : ""}
      </Text>
      {item.buyer ? <Text style={styles.sub} numberOfLines={1}>Buyer: {item.buyer}</Text> : null}
      {item.status === "posted" ? (
        <Text style={[styles.sub, !item.birdSale && { fontStyle: "italic" }]} numberOfLines={1}>
          Bird Sale: {item.birdSale || "Not invoiced"}
        </Text>
      ) : null}
      <View style={styles.meta}>
        <View style={styles.metaItem}>
          <AppIcon name="calendar-outline" size={13} color={styles.sub.color as string} />
          <Text style={styles.sub}>{formatDate(item.date)}</Text>
        </View>
        {item.vehicle ? (
          <View style={styles.metaItem}>
            <AppIcon name="truck-outline" size={13} color={styles.sub.color as string} />
            <Text style={styles.sub}>{item.vehicle}</Text>
          </View>
        ) : null}
        {item.waiting ? (
          <View style={styles.metaItem}>
            <AppIcon name="cellphone" size={13} color="#b45309" />
            <Text style={[styles.sub, { color: "#b45309" }]}>
              {item.gone ? "Deleted on the website" : "On this phone"}
            </Text>
          </View>
        ) : null}
      </View>
      <View style={styles.figures}>
        <View><Text style={styles.big}>{item.birds.toLocaleString("en-IN")}</Text><Text style={styles.cap}>Birds</Text></View>
        <View><Text style={styles.big}>{kg(item.weight)} kg</Text><Text style={styles.cap}>Weight</Text></View>
        <View>
          <Text style={styles.big}>{item.birds ? (Number(item.weight) / item.birds).toFixed(3) : "0.000"}</Text>
          <Text style={styles.cap}>Avg (kg)</Text>
        </View>
      </View>
      {actions?.length ? (
        <View style={styles.actions}>
          {actions.map((a) => {
            const colour = colors[a.tone];
            return (
              <Pressable key={a.key} onPress={a.onPress} disabled={a.busy} hitSlop={4} accessibilityRole="button"
                         accessibilityLabel={`${a.label} ${item.challanNo}`}
                         style={({ pressed }) => [styles.action, (pressed || a.busy) && { opacity: 0.55 }]}>
                <View style={[styles.actionIcon, { backgroundColor: colour + "1f" }]}>
                  <AppIcon name={a.icon} size={18} color={colour} />
                </View>
                <Text style={[styles.actionText, { color: colour }]} numberOfLines={1}>{a.label}</Text>
              </Pressable>
            );
          })}
        </View>
      ) : null}
    </Pressable>
  );
}

const useStyles = makeStyles((colors) => ({
  card: { backgroundColor: colors.surface, borderRadius: radius.md, padding: spacing.md, gap: 4, marginBottom: spacing.md },
  actions: {
    flexDirection: "row", gap: spacing.xs, marginTop: spacing.sm, paddingTop: spacing.sm,
    borderTopWidth: 1, borderTopColor: colors.border,
  },
  action: { flex: 1, alignItems: "center", gap: 3 },
  actionIcon: { width: 34, height: 34, borderRadius: 34 / 3, alignItems: "center", justifyContent: "center" },
  actionText: { ...type.caption, fontSize: 11, lineHeight: 14, fontWeight: "700", textAlign: "center" },
  top: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  no: { ...type.title, color: colors.text },
  farm: { ...type.body, color: colors.text },
  sub: { ...type.caption, color: colors.textMuted },
  meta: { flexDirection: "row", flexWrap: "wrap", gap: spacing.md, marginTop: 2 },
  metaItem: { flexDirection: "row", alignItems: "center", gap: 4 },
  figures: {
    flexDirection: "row", justifyContent: "space-between", marginTop: spacing.sm, paddingTop: spacing.sm,
    borderTopWidth: 1, borderTopColor: colors.border,
  },
  big: { ...type.title, color: colors.text },
  cap: { ...type.caption, color: colors.textMuted },
}));
