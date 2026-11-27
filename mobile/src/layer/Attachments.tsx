import React, { useState } from "react";
import { Alert, Image, Linking, Modal, Pressable, Text, TextInput, View } from "react-native";

import { AppIcon } from "@/components/AppIcon";
import { FormControl } from "@/components/form";
import { Button, Card } from "@/components/ui";
import { CapturedImage, CapturePermissionError, capturePhoto, pickDocument, pickPhoto } from "@/capture";
import { MEDIA_BASE_URL } from "@/config";
import { withPrivilegedUI } from "@/lockSuppress";
import { makeStyles, spacing, useTheme } from "@/theme";

import { removeAttachment, uploadAttachments } from "./api";
import { acceptable, fileUrl, isImageFile } from "./files";
import { LayerAttachment, LayerAttachmentRules, LayerAttachKind } from "./types";

/**
 * Files on a Layer record, as the other modules' phone screens handle them: photograph it, choose it
 * from the gallery or pick a file. Limits and (for a farm) the kinds of paper come from the server.
 */

type Source = "camera" | "library" | "file";

const SOURCES: { source: Source; icon: "camera" | "image-multiple-outline" | "file-document-outline"; label: string }[] = [
  { source: "camera", icon: "camera", label: "Photo" },
  { source: "library", icon: "image-multiple-outline", label: "Gallery" },
  { source: "file", icon: "file-document-outline", label: "File" },
];

async function choose(source: Source): Promise<CapturedImage | null> {
  try {
    if (source === "camera") return await capturePhoto();
    if (source === "library") return await pickPhoto();
    return await withPrivilegedUI(pickDocument);
  } catch (e) {
    if (e instanceof CapturePermissionError) {
      Alert.alert("Permission needed", e.kind === "camera" ? "Allow the camera to take a photo." : "Allow photo access to attach a picture.");
    } else {
      Alert.alert("That did not work", "The file could not be added.");
    }
    return null;
  }
}

/** The three ways to add a file, and the ones picked but not yet sent. */
export function AttachmentPicker({ rules, kind, files, onChange }: {
  rules: LayerAttachmentRules; kind: string; files: CapturedImage[]; onChange: (files: CapturedImage[]) => void;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  const add = async (source: Source) => {
    const picked = await choose(source);
    if (!picked) return;
    if (!acceptable(picked.name, rules.kinds.length > 0 && kind !== "photo")) {
      Alert.alert("Not accepted", "Attach a picture or a PDF.");
      return;
    }
    if (files.length >= rules.max_files) {
      Alert.alert("Too many files", `At most ${rules.max_files} at a time.`);
      return;
    }
    onChange([...files, picked]);
  };
  return (
    <View style={styles.row}>
      {SOURCES.map((s) => (
        <Pressable key={s.source} style={styles.add} onPress={() => add(s.source)} accessibilityLabel={`Add: ${s.label}`}>
          <AppIcon name={s.icon} size={18} color={colors.tint} />
          <Text style={styles.addText}>{s.label}</Text>
        </Pressable>
      ))}
      {files.map((f, i) => (
        <View key={`${f.uri}-${i}`} style={styles.tile}>
          <View style={styles.face}>
            {isImageFile(f.name) ? <Image source={{ uri: f.uri }} style={styles.image} />
              : <AppIcon name="file-document-outline" size={22} color={colors.danger} />}
          </View>
          <Text style={styles.name} numberOfLines={1}>{f.name}</Text>
          <Pressable style={styles.x} onPress={() => onChange(files.filter((_, n) => n !== i))} accessibilityLabel={`Leave out ${f.name}`}>
            <AppIcon name="close" size={11} color={colors.onDark} />
          </Pressable>
        </View>
      ))}
    </View>
  );
}

/** A saved record's files: look, add and remove, each only where the server says this user may. */
export function AttachmentsCard({ kind, recordKey, id, rules, files, canAttach, canDetach, onChanged }: {
  kind: LayerAttachKind; recordKey: string; id: number; rules: LayerAttachmentRules; files: LayerAttachment[];
  canAttach: boolean; canDetach: boolean; onChanged: () => Promise<unknown> | void;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  const [pending, setPending] = useState<CapturedImage[]>([]);
  const [caption, setCaption] = useState("");
  const [fileKind, setFileKind] = useState(rules.default_kind);
  const [busy, setBusy] = useState(false);
  const [viewing, setViewing] = useState<LayerAttachment | null>(null);

  const open = (a: LayerAttachment) => {
    if (a.image) { setViewing(a); return; }
    Linking.openURL(fileUrl(MEDIA_BASE_URL, a.url)).catch(() => Alert.alert("Cannot open", "No app on this phone opens that file."));
  };

  const send = async () => {
    setBusy(true);
    try {
      const done = await uploadAttachments(kind, recordKey, id, pending, caption.trim(), fileKind);
      setPending([]); setCaption(""); setFileKind(rules.default_kind);
      if (done.refused?.length) Alert.alert("Some files were left out", done.refused.join("\n"));
      await onChanged();
    } catch (e) {
      Alert.alert("Not uploaded", (e as Error)?.message || "The files could not be sent. Try again with a signal.");
    } finally {
      setBusy(false);
    }
  };

  const drop = (a: LayerAttachment) => {
    Alert.alert("Delete this attachment?", a.caption || a.name, [
      { text: "Keep", style: "cancel" },
      { text: "Delete", style: "destructive", onPress: async () => {
          setBusy(true);
          try { await removeAttachment(kind, recordKey, id, a.id); await onChanged(); }
          catch (e) { Alert.alert("Not deleted", (e as Error)?.message || "Try again with a signal."); }
          finally { setBusy(false); }
        } },
    ]);
  };

  return (
    <Card style={{ marginBottom: spacing.md }}>
      <Text style={styles.title}>Attachments{files.length ? ` (${files.length})` : ""}</Text>
      {files.length ? (
        <View style={styles.row}>
          {files.map((a) => (
            <View key={a.id} style={styles.tile}>
              <Pressable style={styles.face} onPress={() => open(a)} accessibilityLabel={`Open ${a.name}`}>
                {a.image ? <Image source={{ uri: fileUrl(MEDIA_BASE_URL, a.url) }} style={styles.image} />
                  : <AppIcon name="file-document-outline" size={22} color={colors.danger} />}
              </Pressable>
              <Text style={styles.name} numberOfLines={1}>{a.caption || a.name}</Text>
              {canDetach ? (
                <Pressable style={styles.x} onPress={() => drop(a)} disabled={busy} accessibilityLabel={`Delete ${a.name}`}>
                  <AppIcon name="close" size={11} color={colors.onDark} />
                </Pressable>
              ) : null}
            </View>
          ))}
        </View>
      ) : <Text style={styles.muted}>No attachments yet.</Text>}
      {canAttach ? (
        <View style={{ marginTop: spacing.md, gap: spacing.sm }}>
          {rules.kinds.length ? (
            <FormControl field={{ name: "kind", label: "What is it?", type: "select", required: false, options: rules.kinds }}
              value={fileKind} onChange={(v) => setFileKind(v || rules.default_kind)} />
          ) : null}
          <AttachmentPicker rules={rules} kind={fileKind} files={pending} onChange={setPending} />
          <Text style={styles.muted}>Pictures and PDF, up to {rules.max_mb} MB each.</Text>
          {pending.length ? (
            <>
              <TextInput value={caption} onChangeText={setCaption} placeholder="Caption (optional)" maxLength={150}
                placeholderTextColor={colors.textFaint} style={styles.caption} />
              <Button title={`Upload ${pending.length} file(s)`} loading={busy} onPress={send} />
            </>
          ) : null}
        </View>
      ) : null}
      {viewing ? (
        <Modal transparent animationType="fade" onRequestClose={() => setViewing(null)}>
          <Pressable style={styles.viewer} onPress={() => setViewing(null)} accessibilityLabel="Close picture">
            <Image source={{ uri: fileUrl(MEDIA_BASE_URL, viewing.url) }} style={styles.full} resizeMode="contain" />
            <Text style={styles.viewerText}>{viewing.caption || viewing.name}</Text>
            <Text style={styles.viewerText}>{`${viewing.uploaded_by} ${viewing.uploaded_at}`.trim()}</Text>
          </Pressable>
        </Modal>
      ) : null}
    </Card>
  );
}

const useStyles = makeStyles((c) => ({
  title: { color: c.text, fontSize: 15, fontWeight: "700", marginBottom: spacing.sm },
  muted: { color: c.textMuted, fontSize: 12 },
  row: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  add: { width: 68, height: 62, borderRadius: 10, borderWidth: 1, borderStyle: "dashed", borderColor: c.borderStrong,
         alignItems: "center", justifyContent: "center", gap: 3 },
  addText: { color: c.tint, fontSize: 11, fontWeight: "700" },
  tile: { width: 68 },
  face: { width: 68, height: 62, borderRadius: 10, borderWidth: 1, borderColor: c.border, overflow: "hidden",
          alignItems: "center", justifyContent: "center", backgroundColor: c.surfaceAlt },
  image: { width: "100%", height: "100%" },
  name: { color: c.textMuted, fontSize: 10, marginTop: 2 },
  x: { position: "absolute", top: -6, right: -6, width: 20, height: 20, borderRadius: 10, backgroundColor: c.danger,
       alignItems: "center", justifyContent: "center" },
  caption: { borderWidth: 1, borderColor: c.border, borderRadius: 10, padding: spacing.md, color: c.text },
  viewer: { flex: 1, backgroundColor: "rgba(0,0,0,0.92)", justifyContent: "center", padding: spacing.lg },
  full: { width: "100%", height: "75%" },
  viewerText: { color: c.onDark, textAlign: "center", marginTop: spacing.xs },
}));
