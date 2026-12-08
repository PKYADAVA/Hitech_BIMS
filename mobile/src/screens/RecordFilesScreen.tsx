import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useCallback, useEffect, useLayoutEffect, useState } from "react";
import { Alert, Image, Linking, Pressable, ScrollView, Text, View } from "react-native";

import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import { CapturedImage } from "@/capture";
import { AppIcon } from "@/components/AppIcon";
import { PictureViewer } from "@/components/PictureViewer";
import { Button, Card, EmptyOrError, Loading } from "@/components/ui";
import { MEDIA_BASE_URL } from "@/config";
import { AttachmentPicker } from "@/layer/Attachments";
import { fileUrl, isImageFile } from "@/layer/files";
import { ModuleStackParams } from "@/navigation/types";
import { queryClient } from "@/query/queryClient";
import { makeStyles, spacing, type, useTheme } from "@/theme";
import { notify } from "@/ui/confirm";

type Props = NativeStackScreenProps<ModuleStackParams, "RecordFiles">;

interface Filed {
  id: number;
  name: string;
  url: string;
  caption?: string;
}

const RULES = { kinds: [], default_kind: "", max_files: 10, max_mb: 10 };

/**
 * Files on one record: what is already filed, and add more. It only ever adds,
 * as the web list's own Upload button does.
 */
export function RecordFilesScreen({ navigation, route }: Props) {
  const styles = useStyles();
  const { colors } = useTheme();
  const { path, listPath, title, hint } = route.params;
  const [filed, setFiled] = useState<Filed[] | null>(null);
  const [error, setError] = useState("");
  const [pending, setPending] = useState<CapturedImage[]>([]);
  const [sending, setSending] = useState(false);
  const [viewing, setViewing] = useState<{ uri: string; label: string } | null>(null);

  useLayoutEffect(() => {
    navigation.setOptions({ title });
  }, [navigation, title]);

  const load = useCallback(async () => {
    try {
      setFiled((await http.get<Envelope<Filed[]>>(path)).data.data);
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }, [path]);

  useEffect(() => { load(); }, [load]);

  // Sent straight away, never queued: the pictures are only in the phone's
  // cache, and a queued upload could outlive them.
  const send = async () => {
    setSending(true);
    try {
      const form = new FormData();
      for (const f of pending) {
        form.append("files", { uri: f.uri, name: f.name, type: f.mimeType } as unknown as Blob);
      }
      await http.post(path, form, { headers: { "Content-Type": "multipart/form-data" } });
      setPending([]);
      queryClient.invalidateQueries({ queryKey: ["list", listPath] });
      notify("Uploaded", "The files are filed with the record.");
      await load();
    } catch (e) {
      Alert.alert("Not uploaded", (e as Error)?.message || "Try again with a connection.");
    } finally {
      setSending(false);
    }
  };

  if (error && !filed) return <EmptyOrError icon="⚠️" message={error} onRetry={load} />;
  if (!filed) return <Loading />;

  return (
    <ScrollView style={styles.screen} contentContainerStyle={styles.content}>
      <Card style={styles.card}>
        <Text style={styles.heading}>Filed{filed.length ? ` (${filed.length})` : ""}</Text>
        {filed.length ? (
          <View style={styles.row}>
            {filed.map((a) => {
              const uri = fileUrl(MEDIA_BASE_URL, a.url);
              const picture = isImageFile(a.name);
              return (
                <Pressable
                  key={a.id}
                  style={styles.tile}
                  accessibilityLabel={`Open ${a.name}`}
                  onPress={() => (picture
                    ? setViewing({ uri, label: a.caption || a.name })
                    : Linking.openURL(uri).catch(() =>
                      Alert.alert("Cannot open", "No app on this phone opens that file.")))}
                >
                  <View style={styles.face}>
                    {picture ? <Image source={{ uri }} style={styles.image} />
                      : <AppIcon name="file-document-outline" size={30} color={colors.danger} />}
                  </View>
                  <Text style={styles.name} numberOfLines={1}>{a.caption || a.name}</Text>
                </Pressable>
              );
            })}
          </View>
        ) : <Text style={styles.muted}>Nothing filed yet.</Text>}
      </Card>

      <Card style={styles.card}>
        <Text style={styles.heading}>Add</Text>
        <AttachmentPicker rules={RULES} kind="" files={pending} onChange={setPending} />
        <Text style={styles.muted}>{hint}</Text>
        {pending.length ? (
          <Button title={`Upload ${pending.length} file(s)`} loading={sending} onPress={send} />
        ) : null}
        <Button title="Cancel" variant="ghost" onPress={() => navigation.goBack()} />
      </Card>
      <PictureViewer
        picture={viewing}
        pictures={filed.filter((a) => isImageFile(a.name))
          .map((a) => ({ uri: fileUrl(MEDIA_BASE_URL, a.url), label: a.caption || a.name }))}
        onClose={() => setViewing(null)}
      />
    </ScrollView>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  content: { padding: spacing.md, gap: spacing.md },
  card: { gap: spacing.sm },
  heading: { ...type.h3, color: colors.text },
  muted: { ...type.caption, color: colors.textMuted },
  row: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm },
  tile: { width: 92 },
  face: {
    width: 92, height: 84, borderRadius: 10, borderWidth: 1, borderColor: colors.border,
    overflow: "hidden", alignItems: "center", justifyContent: "center",
  },
  image: { width: "100%", height: "100%" },
  name: { ...type.caption, color: colors.textMuted },
}));
