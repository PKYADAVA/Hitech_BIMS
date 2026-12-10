import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useCallback, useEffect, useLayoutEffect, useState } from "react";
import { ScrollView, Text, View } from "react-native";

import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import { Card, EmptyOrError, Loading } from "@/components/ui";
import { ModuleStackParams } from "@/navigation/types";
import { makeStyles, spacing, type, useTheme } from "@/theme";

type Props = NativeStackScreenProps<ModuleStackParams, "TransactionHistory">;

interface Entry {
  sl_no: number;
  activity: string;
  date: string;
  mortality: string;
  culls: string;
  quantity: string;
  rate: string;
  amount: string;
  changed: string[];
  when: string;
  user: string;
}

interface History {
  number: string;
  rows: Entry[];
}

/** The fields the printed report shows for a transfer, in its column order. */
const FIELDS: { key: keyof Entry; label: string }[] = [
  { key: "date", label: "Transaction Date" },
  { key: "mortality", label: "Mortality" },
  { key: "culls", label: "Culls" },
  { key: "quantity", label: "Quantity" },
  { key: "rate", label: "Rate" },
  { key: "amount", label: "Amount" },
];

/** "10-Dec-2026 14:05" from the server's timestamp. */
export function stamp(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const two = (n: number) => String(n).padStart(2, "0");
  return `${two(d.getDate())}-${months[d.getMonth()]}-${d.getFullYear()} ${two(d.getHours())}:${two(d.getMinutes())}`;
}

/**
 * Who added and edited one record, and when — the web list's Transaction History.
 * What an edit changed is marked, so a one-field correction does not look like a
 * rewrite of the whole row.
 */
export function TransactionHistoryScreen({ navigation, route }: Props) {
  const styles = useStyles();
  const { colors } = useTheme();
  const { path, title } = route.params;
  const [history, setHistory] = useState<History | null>(null);
  const [error, setError] = useState("");

  useLayoutEffect(() => {
    navigation.setOptions({ title });
  }, [navigation, title]);

  const load = useCallback(async () => {
    try {
      setHistory((await http.get<Envelope<History>>(path)).data.data);
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }, [path]);

  useEffect(() => { load(); }, [load]);

  if (error && !history) return <EmptyOrError icon="⚠️" message={error} onRetry={load} />;
  if (!history) return <Loading />;

  return (
    <ScrollView style={styles.screen} contentContainerStyle={styles.content}>
      {history.rows.length === 0 ? (
        <Card><Text style={styles.muted}>No activity recorded for this transaction.</Text></Card>
      ) : history.rows.map((r) => (
        <Card key={r.sl_no} style={styles.card}>
          <View style={styles.head}>
            <Text style={[styles.activity, {
              color: r.activity === "Deleted" ? colors.danger
                : r.activity === "Edit" ? colors.warning : colors.success,
            }]}>{r.activity}</Text>
            <Text style={styles.muted}>#{r.sl_no}</Text>
          </View>
          <Text style={styles.muted}>{stamp(r.when)}{r.user ? ` · ${r.user}` : ""}</Text>
          {FIELDS.map((f) => (
            <View key={f.key} style={styles.line}>
              <Text style={styles.label}>{f.label}</Text>
              <Text style={[styles.value, r.changed.includes(f.key) && { color: colors.danger, fontWeight: "700" }]}>
                {String(r[f.key])}
              </Text>
            </View>
          ))}
        </Card>
      ))}
    </ScrollView>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  content: { padding: spacing.md, gap: spacing.md },
  card: { gap: spacing.xs },
  head: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  activity: { ...type.h3 },
  muted: { ...type.caption, color: colors.textMuted },
  line: { flexDirection: "row", justifyContent: "space-between", gap: spacing.sm },
  label: { ...type.body, color: colors.textMuted },
  value: { ...type.body, color: colors.text },
}));
