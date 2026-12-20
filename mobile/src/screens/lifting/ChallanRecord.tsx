import { useQuery } from "@tanstack/react-query";
import React, { useState } from "react";
import { Image, Linking, Pressable, Text, View } from "react-native";

import { getChallan } from "@/api/lifting";
import { Row } from "@/api/types";
import { AppIcon } from "@/components/AppIcon";
import { PictureViewer, ViewedPicture } from "@/components/PictureViewer";
import { MEDIA_BASE_URL } from "@/config";
import { fileUrl, isImageFile } from "@/layer/files";
import { makeStyles, radius, spacing, type } from "@/theme";
import { formatDateTime } from "@/utils/format";
import { LiftSection } from "./LiftingUi";

interface Entry { action: string; detail: string; at: string; user: string }
interface Attached { id: number; kind: string; url: string }

const KIND: Record<string, string> = { vehicle: "Vehicle", dispatch: "Dispatch", other: "Slip / signed copy" };
const WHAT: Record<string, string> = {
  create: "Created", start: "Started", finish: "Finished", post: "Posted", cancel: "Cancelled",
  reopen: "Reopened", timing: "Time corrected", invoice: "Bird Sale raised",
};
const label = (action: string) => WHAT[action] ?? action.charAt(0).toUpperCase() + action.slice(1);

/**
 * What only the server holds about a saved challan, as the website's form shows it: every picture
 * attached (including the signed copy and slips uploaded from the office) and the audit history.
 * Read when the challan is opened, so with no signal it says so rather than showing nothing.
 */
export function ChallanRecord({ serverId }: { serverId: number | null }) {
  const styles = useStyles();
  const [viewing, setViewing] = useState<ViewedPicture | null>(null);
  const record = useQuery({
    queryKey: ["lifting", "record", serverId], enabled: serverId != null, staleTime: 15_000, retry: 1,
    queryFn: () => getChallan(serverId as number),
  });
  if (serverId == null) return null;

  const row: Row | undefined = record.data;
  const files = ((row?.files as Attached[] | null) ?? []).filter((f) => f.url);
  const history = [...((row?.history as Entry[] | null) ?? [])].reverse();
  const pictures = files.filter((f) => isImageFile(f.url))
    .map((f) => ({ uri: fileUrl(MEDIA_BASE_URL, f.url), label: KIND[f.kind] ?? f.kind }));
  const note = record.isLoading ? "Loading…" : "Needs a signal to read what the server holds.";

  return (
    <>
      <LiftSection title="ATTACHMENTS" icon="paperclip" open={false}>
        {!row ? <Text style={styles.note}>{note}</Text> : !files.length ? (
          <Text style={styles.note}>Nothing attached yet.</Text>
        ) : (
          <View style={styles.grid}>
            {files.map((f) => {
              const uri = fileUrl(MEDIA_BASE_URL, f.url);
              const picture = isImageFile(f.url);
              return (
                <Pressable key={f.id} accessibilityRole="button" accessibilityLabel={`Open ${KIND[f.kind] ?? f.kind} attachment`}
                           onPress={() => (picture ? setViewing({ uri, label: KIND[f.kind] ?? f.kind })
                             : void Linking.openURL(uri).catch(() => undefined))}>
                  {picture ? <Image source={{ uri }} style={styles.thumb} /> : (
                    <View style={[styles.thumb, styles.file]}><AppIcon name="file-document-outline" size={26} color="#b91c1c" /></View>
                  )}
                  <Text style={styles.cap} numberOfLines={1}>{KIND[f.kind] ?? f.kind}</Text>
                </Pressable>
              );
            })}
          </View>
        )}
      </LiftSection>

      <LiftSection title="AUDIT HISTORY" icon="history" open={false}>
        {!row ? <Text style={styles.note}>{note}</Text> : !history.length ? (
          <Text style={styles.note}>Nothing yet.</Text>
        ) : history.map((h, i) => (
          <View key={`${h.at}-${i}`} style={styles.entry}>
            <Text style={styles.what}>{label(h.action)}{h.user ? ` · ${h.user}` : ""}</Text>
            {h.detail ? <Text style={styles.detail}>{h.detail}</Text> : null}
            <Text style={styles.when}>{formatDateTime(h.at)}</Text>
          </View>
        ))}
      </LiftSection>

      <PictureViewer picture={viewing} pictures={pictures} onClose={() => setViewing(null)} />
    </>
  );
}

const useStyles = makeStyles((colors) => ({
  note: { ...type.caption, color: colors.textMuted },
  grid: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  thumb: { width: 72, height: 72, borderRadius: radius.sm, backgroundColor: colors.surfaceAlt },
  file: { alignItems: "center", justifyContent: "center", borderWidth: 1, borderColor: colors.border },
  cap: { ...type.caption, color: colors.textMuted, width: 72, textAlign: "center", marginTop: 2 },
  entry: { paddingVertical: 6, borderBottomWidth: 1, borderBottomColor: colors.border, gap: 1 },
  what: { ...type.label, color: colors.text },
  detail: { ...type.caption, color: colors.textMuted },
  when: { ...type.caption, color: colors.textFaint },
}));
