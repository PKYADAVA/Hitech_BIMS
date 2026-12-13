/**
 * Global search: one box that reaches every screen and the master records, as on the website.
 *
 * Pages come from the same menu the module hubs draw, so only what this user may open is offered,
 * and they are found with no signal. Records are asked of the server.
 */
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import React, { useEffect, useState } from "react";
import { ActivityIndicator, Pressable, ScrollView, Text, TextInput, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { http } from "@/api/client";
import { getResource } from "@/api/resources";
import { Envelope } from "@/api/types";
import { AppIcon } from "@/components/AppIcon";
import { RESOURCES } from "@/config/catalog";
import {
  matchPages, MIN_QUERY, MODULE_ROUTE, RECORD_RESOURCE, ROOT_SCREENS, SearchRecord,
} from "@/domain/globalSearch";
import { usePages } from "@/navigation/usePages";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";
import { notify } from "@/ui/confirm";

export function SearchScreen({ navigation }: { navigation: any }) {
  const styles = useStyles();
  const { colors } = useTheme();
  const [text, setText] = useState("");
  const [asked, setAsked] = useState("");
  const [opening, setOpening] = useState("");

  // The server is asked once typing pauses; pages answer on every letter.
  useEffect(() => {
    const timer = setTimeout(() => setAsked(text.trim()), 250);
    return () => clearTimeout(timer);
  }, [text]);

  const long = text.trim().length >= MIN_QUERY;
  const pages = matchPages(usePages(), text);
  const found = useQuery({
    queryKey: ["global-search", asked],
    queryFn: async () =>
      (await http.get<Envelope<{ records: SearchRecord[] }>>("/search", { params: { q: asked } }))
        .data.data.records,
    enabled: asked.length >= MIN_QUERY,
    placeholderData: keepPreviousData,
  });
  const records = long ? (found.data ?? []).filter((r) => RECORD_RESOURCE[r.kind]) : [];
  const waiting = long && (asked !== text.trim() || found.isFetching);

  const open = (route: string, screen: string, params?: object) => {
    if (ROOT_SCREENS.includes(screen)) return navigation.navigate(screen, params);
    // Always a fresh page over the results, even for the module the search was opened from, so
    // Back returns here and the page does not keep what was typed into the last one.
    navigation.push(route, { screen, params: { ...params, fromSearch: true } });
  };

  const openRecord = async (record: SearchRecord) => {
    const resourceKey = RECORD_RESOURCE[record.kind];
    const resource = RESOURCES[resourceKey];
    setOpening(`${record.kind}:${record.id}`);
    try {
      const row = await getResource(resource.path, record.id);
      open(MODULE_ROUTE[resource.module], "Detail", { resourceKey, row });
    } catch (e) {
      notify("Could not open", (e as Error)?.message ?? "Please try again.");
    } finally {
      setOpening("");
    }
  };

  const hit = (key: string, icon: string, title: string, subtitle: string, onPress: () => void) => (
    <Pressable key={key} style={({ pressed }) => [styles.hit, pressed && { opacity: 0.6 }]}
               onPress={onPress} accessibilityRole="button" accessibilityLabel={title}>
      <View style={styles.hitIcon}><AppIcon emoji={icon} size={18} color={colors.tint} /></View>
      <View style={{ flex: 1 }}>
        <Text style={styles.hitTitle} numberOfLines={1}>{title}</Text>
        <Text style={styles.hitSub} numberOfLines={1}>{subtitle}</Text>
      </View>
      {opening === key ? <ActivityIndicator color={colors.tint} />
        : <AppIcon name="chevron-right" size={18} color={colors.textFaint} />}
    </Pressable>
  );

  return (
    <View style={styles.page}>
      {/* The navy of Home's top, so the phone's white clock and battery stay readable. */}
      <SafeAreaView style={styles.top} edges={["top", "left", "right"]}>
        <View style={styles.bar}>
          <Pressable onPress={() => navigation.goBack()} hitSlop={12} accessibilityRole="button"
                     accessibilityLabel="Back">
            <AppIcon name="arrow-left" size={24} color={colors.onDark} />
          </Pressable>
          <View style={styles.box}>
            <AppIcon name="magnify" size={20} color={colors.textMuted} />
            <TextInput
              style={styles.input}
              value={text}
              onChangeText={setText}
              placeholder="Search pages and records"
              placeholderTextColor={colors.textFaint}
              autoFocus
              autoCorrect={false}
              returnKeyType="search"
              accessibilityLabel="Search pages and records"
            />
            {text ? (
              <Pressable onPress={() => setText("")} hitSlop={10} accessibilityRole="button"
                         accessibilityLabel="Clear">
                <AppIcon name="close-circle" size={18} color={colors.textMuted} />
              </Pressable>
            ) : null}
          </View>
        </View>
      </SafeAreaView>

      <ScrollView keyboardShouldPersistTaps="handled" contentContainerStyle={styles.results}>
        {!long ? <Text style={styles.note}>Type at least two letters.</Text> : null}

        {pages.shown.length ? <Text style={styles.group}>Pages</Text> : null}
        {pages.shown.map((p) => hit(p.key, p.icon, p.title, `${p.moduleTitle} › ${p.section}`,
          () => open(p.route, p.target.screen, p.target.params)))}
        {pages.more ? (
          <Text style={styles.note}>
            and {pages.more} more page{pages.more === 1 ? "" : "s"} — keep typing to narrow it down
          </Text>
        ) : null}

        {records.length ? <Text style={styles.group}>Records</Text> : null}
        {records.map((r) => hit(`${r.kind}:${r.id}`, RESOURCES[RECORD_RESOURCE[r.kind]].icon,
          r.title, r.subtitle, () => openRecord(r)))}

        {long && found.isError ? (
          <Text style={styles.note}>Records could not be searched. Check the connection.</Text>
        ) : waiting ? (
          <ActivityIndicator style={{ marginTop: spacing.md }} color={colors.tint} />
        ) : long && !records.length && !pages.shown.length ? (
          <Text style={styles.note}>Nothing matches “{text.trim()}”.</Text>
        ) : null}
      </ScrollView>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  page: { flex: 1, backgroundColor: colors.bg },
  top: { backgroundColor: colors.primary },
  bar: { flexDirection: "row", alignItems: "center", gap: spacing.sm, padding: spacing.md },
  box: {
    flex: 1, flexDirection: "row", alignItems: "center", gap: spacing.xs,
    paddingHorizontal: spacing.sm, borderRadius: radius.md,
    borderWidth: 1, borderColor: colors.border, backgroundColor: colors.surface,
  },
  input: { ...type.body, flex: 1, color: colors.text, paddingVertical: spacing.sm },
  results: { paddingBottom: spacing.xxl },
  group: {
    ...type.label, color: colors.textMuted, textTransform: "uppercase",
    paddingHorizontal: spacing.md, paddingTop: spacing.md, paddingBottom: spacing.xs,
  },
  hit: {
    flexDirection: "row", alignItems: "center", gap: spacing.sm,
    paddingHorizontal: spacing.md, paddingVertical: spacing.sm,
    borderBottomWidth: 1, borderBottomColor: colors.border,
  },
  hitIcon: { width: 28, alignItems: "center" },
  hitTitle: { ...type.body, color: colors.text },
  hitSub: { ...type.caption, color: colors.textMuted },
  note: { ...type.body, color: colors.textFaint, padding: spacing.md, textAlign: "center" },
}));
