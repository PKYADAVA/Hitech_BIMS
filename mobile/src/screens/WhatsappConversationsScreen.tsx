import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { useQuery } from "@tanstack/react-query";
import React, { useLayoutEffect, useState } from "react";
import { FlatList, RefreshControl, Text, View } from "react-native";

import { fetchRecentContacts } from "@/api/whatsapp";
import { useHideOnScroll } from "@/components/HideOnScroll";
import { Button, Card, EmptyOrError, Loading, Screen, SearchBar } from "@/components/ui";
import { ModuleStackParams } from "@/navigation/types";
import { makeStyles, spacing, type } from "@/theme";

type Props = NativeStackScreenProps<ModuleStackParams, "WhatsappConversations">;

/** The left side of the web's Conversations page: a number to open, and who was messaged lately. */
export function WhatsappConversationsScreen({ navigation }: Props) {
  const { scrollProps } = useHideOnScroll();
  const styles = useStyles();
  // The strip under the header carries the full name; the header has no room for it.
  useLayoutEffect(() => navigation.setOptions({ title: "Conversations" }), [navigation]);
  const [number, setNumber] = useState("");

  const query = useQuery({ queryKey: ["wa-contacts"], queryFn: fetchRecentContacts });

  const openThread = (phone: string, name = "", partyType = "") =>
    navigation.navigate("WhatsappThread", { phone, name, partyType });

  return (
    <Screen edges={["left", "right"]}>
      <FlatList
        {...scrollProps}
        data={query.data ?? []}
        keyExtractor={(c) => c.mobile}
        style={styles.screen}
        contentContainerStyle={styles.content}
        keyboardShouldPersistTaps="handled"
        refreshControl={<RefreshControl refreshing={query.isRefetching} onRefresh={() => query.refetch()} />}
        ListHeaderComponent={
          <View>
            <SearchBar value={number} onChangeText={setNumber} placeholder="Search mobile number..." />
            <View style={styles.open}>
              <Button title="Open conversation" disabled={!number.trim()}
                onPress={() => openThread(number.trim())} />
            </View>
            <Text style={styles.section}>Recent contacts from WhatsApp sends</Text>
          </View>
        }
        ListEmptyComponent={
          query.isError ? (
            <EmptyOrError icon="⚠️" message={(query.error as Error)?.message ?? "Failed to load recent contacts."}
              onRetry={() => query.refetch()} />
          ) : query.isLoading ? (
            <Loading label="Loading contacts…" />
          ) : (
            <EmptyOrError icon="💬" message="No WhatsApp contacts yet." />
          )
        }
        renderItem={({ item: c }) => (
          <Card onPress={() => openThread(c.mobile, c.party_name, c.party_type)} style={styles.card}>
            <Text style={styles.name}>{c.party_name || c.mobile}</Text>
            <Text style={styles.meta}>{c.mobile}</Text>
          </Card>
        )}
      />
    </Screen>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  content: { padding: spacing.md, paddingBottom: spacing.xxl },
  open: { marginTop: spacing.sm },
  section: { ...type.caption, color: colors.textMuted, marginVertical: spacing.sm },
  card: { marginBottom: spacing.sm, padding: spacing.md },
  name: { ...type.title, color: colors.text, textTransform: "capitalize" },
  meta: { ...type.caption, color: colors.textMuted, marginTop: 2 },
}));
