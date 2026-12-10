/**
 * The Disease box on a Daily Entry: type any names, or open the Disease master's
 * list and tap names to add or remove them. Both land in one comma-separated
 * text, the shape the server keeps.
 *
 * The list opens in a pop-up sheet of its own, with a search box and a list that
 * scrolls inside it however long the master is, and shows each disease's
 * symptoms and diagnosis so the right one can be chosen. Once picked, the box
 * keeps just the name.
 */
import { useQuery } from "@tanstack/react-query";
import React, { useState } from "react";
import { FlatList, Modal, Pressable, Text, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { dailyEntryDiseases } from "@/api/lookups";
import { AppIcon } from "@/components/AppIcon";
import { FormControl } from "@/components/form";
import { SearchBar } from "@/components/ui";
import { FormField } from "@/config/forms";
import { diseaseList, hasDisease, searchDiseases, toggleDisease } from "@/domain/entryDiseases";
import { makeStyles, radius, spacing, type, withAlpha } from "@/theme";

const FIELD: FormField = {
  name: "diseases", label: "Disease", type: "text",
  placeholder: "Type a name, or pick from the list",
};

export function DiseaseField({
  value,
  onChange,
}: {
  value: string;
  onChange: (next: string) => void;
}) {
  const styles = useStyles();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  // The list is a convenience: offline or refused, the box still takes typing.
  const master = useQuery({
    queryKey: ["daily-entry-diseases"],
    queryFn: dailyEntryDiseases,
    staleTime: 10 * 60 * 1000,
    retry: false,
  });
  const list = master.data ?? [];
  const matches = searchDiseases(list, query);
  const picked = diseaseList(value).length;
  const close = () => { setOpen(false); setQuery(""); };

  return (
    <View>
      <FormControl field={FIELD} value={value} onChange={onChange} />
      {list.length ? (
        <Pressable
          style={styles.toggle}
          onPress={() => setOpen(true)}
          accessibilityRole="button"
        >
          <AppIcon name="format-list-checks" size={18} color={styles.toggleText.color as string} />
          <Text style={styles.toggleText}>
            {picked ? `Pick from disease list (${picked} chosen)` : "Pick from disease list"}
          </Text>
        </Pressable>
      ) : null}

      <Modal visible={open} animationType="slide" onRequestClose={close}>
        <SafeAreaView style={styles.sheet} edges={["top", "bottom"]}>
          <View style={styles.head}>
            <Text style={styles.title}>Diseases</Text>
            <Pressable onPress={close} hitSlop={12} accessibilityRole="button">
              <Text style={styles.done}>Done</Text>
            </Pressable>
          </View>
          <View style={styles.search}>
            <SearchBar value={query} onChangeText={setQuery} placeholder="Search name or symptoms" />
          </View>
          <FlatList
            data={matches}
            keyExtractor={(d) => d.name}
            keyboardShouldPersistTaps="handled"
            ListEmptyComponent={<Text style={styles.empty}>No disease matches.</Text>}
            renderItem={({ item: d }) => {
              const on = hasDisease(value, d.name);
              return (
                <Pressable
                  style={[styles.item, on && styles.itemOn]}
                  onPress={() => onChange(toggleDisease(value, d.name))}
                  accessibilityRole="checkbox"
                  accessibilityState={{ checked: on }}
                >
                  <AppIcon
                    name={on ? "checkbox-marked" : "checkbox-blank-outline"}
                    size={22}
                    color={on ? (styles.itemNameOn.color as string) : (styles.info.color as string)}
                  />
                  <View style={styles.itemBody}>
                    <Text style={[styles.itemName, on && styles.itemNameOn]}>{d.name}</Text>
                    {d.symptoms ? <Text style={styles.info}>Symptoms: {d.symptoms}</Text> : null}
                    {d.diagnosis ? <Text style={styles.info}>Diagnosis: {d.diagnosis}</Text> : null}
                  </View>
                </Pressable>
              );
            }}
          />
          <View style={styles.foot}>
            <Text style={styles.info}>{picked ? `${picked} chosen` : "None chosen"}</Text>
            <Pressable style={styles.footButton} onPress={close} accessibilityRole="button">
              <Text style={styles.footButtonText}>Done</Text>
            </Pressable>
          </View>
        </SafeAreaView>
      </Modal>
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  // A real button, the size of the fields around it: a 12px link was easy to miss.
  toggle: {
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    marginTop: spacing.sm,
    marginBottom: spacing.lg,
    minHeight: 36,
    paddingHorizontal: spacing.md,
    borderWidth: 1,
    borderColor: colors.primary,
    borderRadius: radius.sm,
    backgroundColor: withAlpha(colors.primary, 0.06),
  },
  toggleText: { fontSize: 14, color: colors.primary, fontWeight: "600", flexShrink: 1 },
  sheet: { flex: 1, backgroundColor: colors.bg },
  head: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    padding: spacing.md,
    borderBottomWidth: 1,
    borderBottomColor: colors.border,
  },
  title: { ...type.title, color: colors.text },
  done: { ...type.body, color: colors.primary, fontWeight: "700" },
  search: { padding: spacing.sm },
  empty: { ...type.body, color: colors.textMuted, textAlign: "center", padding: spacing.lg },
  item: {
    flexDirection: "row",
    gap: spacing.sm,
    padding: spacing.md,
    borderBottomWidth: 1,
    borderBottomColor: colors.border,
  },
  itemOn: { backgroundColor: withAlpha(colors.primary, 0.08) },
  itemBody: { flex: 1, gap: 2 },
  itemName: { ...type.title, color: colors.text },
  itemNameOn: { color: colors.primary },
  info: { fontSize: 13, lineHeight: 18, color: colors.textMuted },
  foot: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    padding: spacing.md,
    borderTopWidth: 1,
    borderTopColor: colors.border,
    backgroundColor: colors.surface,
  },
  footButton: {
    backgroundColor: colors.primary,
    borderRadius: radius.sm,
    paddingHorizontal: spacing.lg,
    paddingVertical: spacing.sm,
  },
  footButtonText: { ...type.body, color: "#fff", fontWeight: "700" },
}));
