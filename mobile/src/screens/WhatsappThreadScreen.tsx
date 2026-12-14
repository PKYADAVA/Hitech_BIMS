import { useHeaderHeight } from "@react-navigation/elements";
import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { useQuery } from "@tanstack/react-query";
import React, { useLayoutEffect, useRef, useState } from "react";
import {
  KeyboardAvoidingView, Linking, Pressable, RefreshControl, ScrollView, Text, TextInput, View,
} from "react-native";

import { fetchMediaLink, fetchThread, sendReply, syncContact } from "@/api/whatsapp";
import { AppIcon } from "@/components/AppIcon";
import { EmptyOrError, Loading, Screen } from "@/components/ui";
import { ModuleStackParams } from "@/navigation/types";
import { queryClient } from "@/query/queryClient";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";
import { confirm, notify } from "@/ui/confirm";
import { formatDateTime } from "@/utils/format";

type Props = NativeStackScreenProps<ModuleStackParams, "WhatsappThread">;

/** One number's messages: the right side of the web's Conversations page. */
export function WhatsappThreadScreen({ route, navigation }: Props) {
  const styles = useStyles();
  const { colors } = useTheme();
  const headerHeight = useHeaderHeight();
  const { phone, name, partyType } = route.params;
  useLayoutEffect(() => navigation.setOptions({ title: name || phone }), [navigation, name, phone]);

  const scroller = useRef<ScrollView>(null);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const query = useQuery({ queryKey: ["wa-thread", phone], queryFn: () => fetchThread(phone) });
  const messages = query.data ?? [];

  const reply = async () => {
    const body = text.trim();
    if (!body) return;
    setSending(true);
    try {
      const res = await sendReply(phone, body);
      if (res.sent) {
        setText("");
        query.refetch();
        queryClient.invalidateQueries({ queryKey: ["wa-contacts"] });
      } else {
        notify("Not sent", res.error || "Failed to send reply — the 24-hour service window may have closed.");
      }
      queryClient.invalidateQueries({ queryKey: ["wa-history"] });
    } catch (e) {
      notify("Not sent", (e as Error)?.message);
    } finally {
      setSending(false);
    }
  };

  const sync = async () => {
    if (!name) return;
    if (!(await confirm({
      title: "Sync Contact",
      message: `Create/sync a WhatsApp contact for ${name} (${phone})?`,
      confirmLabel: "Sync",
    }))) return;
    try {
      await syncContact({ name, phone, party_type: partyType });
      notify("Contact synced", "Contact synced to WhatsApp (LemIn AI).");
    } catch (e) {
      notify("Failed to sync contact", (e as Error)?.message);
    }
  };

  const download = async (mediaId: string) => {
    try {
      const url = await fetchMediaLink(mediaId);
      if (url) await Linking.openURL(url);
    } catch (e) {
      notify("Failed to fetch download link", (e as Error)?.message);
    }
  };

  return (
    <Screen edges={["left", "right", "bottom"]}>
      <KeyboardAvoidingView style={{ flex: 1 }} behavior="padding" keyboardVerticalOffset={headerHeight}>
        <View style={styles.head}>
          <View style={{ flex: 1 }}>
            <Text style={styles.number}>{phone}</Text>
            {partyType ? <Text style={styles.kind}>{partyType}</Text> : null}
          </View>
          <Pressable style={[styles.sync, !name && styles.off]} disabled={!name} onPress={sync}
            accessibilityRole="button">
            <AppIcon name="account-sync" size={16} color={colors.tint} />
            <Text style={styles.syncText}>Sync Contact</Text>
          </Pressable>
        </View>

        <ScrollView
          ref={scroller}
          style={{ flex: 1 }}
          contentContainerStyle={styles.thread}
          keyboardShouldPersistTaps="handled"
          refreshControl={<RefreshControl refreshing={query.isRefetching} onRefresh={() => query.refetch()} />}
          // Newest is last, so the thread opens at the bottom.
          onContentSizeChange={() => scroller.current?.scrollToEnd({ animated: false })}
        >
          {query.isError ? (
            <EmptyOrError icon="⚠️" message={(query.error as Error)?.message ?? "Failed to load conversation."}
              onRetry={() => query.refetch()} />
          ) : query.isLoading ? (
            <Loading label="Loading…" />
          ) : messages.length === 0 ? (
            <Text style={styles.empty}>No messages yet with this number.</Text>
          ) : messages.map((m) => {
            const out = m.direction === "outbound";
            return (
              <View key={String(m.id)} style={[styles.bubble, out ? styles.outbound : styles.inbound]}>
                <Text style={out ? styles.outText : styles.inText} selectable>{m.preview}</Text>
                {m.media_id ? (
                  <Pressable style={styles.media} onPress={() => download(m.media_id!)} accessibilityRole="button">
                    <AppIcon name="download" size={16} color={colors.tint} />
                    <Text style={styles.syncText}>Download</Text>
                  </Pressable>
                ) : null}
                <Text style={[styles.meta, out && styles.outMeta]}>
                  {[formatDateTime(m.created_at), m.status].filter(Boolean).join("  ·  ")}
                </Text>
              </View>
            );
          })}
        </ScrollView>

        <View style={styles.replyBar}>
          <TextInput
            style={styles.input}
            value={text}
            onChangeText={setText}
            multiline
            placeholder="Type a reply (only works within the 24-hour service window)..."
            placeholderTextColor={colors.textFaint}
          />
          <Pressable style={[styles.send, (!text.trim() || sending) && styles.off]}
            disabled={!text.trim() || sending} onPress={reply}
            accessibilityRole="button" accessibilityLabel="Send reply">
            <AppIcon name="send" size={20} color="#fff" />
          </Pressable>
        </View>
      </KeyboardAvoidingView>
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  head: {
    flexDirection: "row", alignItems: "center", gap: spacing.sm, padding: spacing.md,
    borderBottomWidth: 1, borderBottomColor: colors.border, backgroundColor: colors.surface,
  },
  number: { ...type.title, color: colors.text },
  kind: { ...type.caption, color: colors.textMuted, textTransform: "capitalize" },
  sync: {
    flexDirection: "row", alignItems: "center", gap: spacing.xs,
    paddingHorizontal: spacing.md, paddingVertical: spacing.sm,
    borderRadius: radius.md, borderWidth: 1, borderColor: colors.border,
  },
  syncText: { ...type.label, color: colors.tint },
  off: { opacity: 0.45 },
  thread: { padding: spacing.md, gap: spacing.sm },
  empty: { ...type.caption, color: colors.textMuted },
  bubble: { maxWidth: "80%", borderRadius: radius.lg, padding: spacing.sm },
  inbound: {
    alignSelf: "flex-start", backgroundColor: colors.surface, borderWidth: 1, borderColor: colors.border,
  },
  // WhatsApp's own green, with its dark text in either theme.
  outbound: { alignSelf: "flex-end", backgroundColor: "#d9fdd3" },
  inText: { ...type.body, color: colors.text },
  outText: { ...type.body, color: "#1f2d23" },
  media: { flexDirection: "row", alignItems: "center", gap: spacing.xs, marginTop: spacing.xs },
  meta: { ...type.caption, fontSize: 10, color: colors.textMuted, marginTop: 2 },
  outMeta: { color: "#5b6b60" },
  replyBar: {
    flexDirection: "row", alignItems: "flex-end", gap: spacing.sm, padding: spacing.sm,
    borderTopWidth: 1, borderTopColor: colors.border, backgroundColor: colors.surface,
  },
  input: {
    ...type.body, flex: 1, maxHeight: 110, color: colors.text,
    borderWidth: 1, borderColor: colors.border, borderRadius: radius.md,
    paddingHorizontal: spacing.md, paddingVertical: spacing.sm,
  },
  send: {
    width: 44, height: 44, borderRadius: 22, alignItems: "center", justifyContent: "center",
    backgroundColor: "#1fa855",
  },
}));
