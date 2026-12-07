import React from "react";
import { Image, Linking, Modal, Pressable, Text, View } from "react-native";

import { makeStyles, spacing, type } from "@/theme";
import { AppIcon } from "./AppIcon";

/** A picture opened over the page it belongs to. Tapping anywhere closes it. */
export function PictureViewer({
  picture,
  onClose,
}: {
  picture: { uri: string; label: string } | null;
  onClose: () => void;
}) {
  const styles = useStyles();
  if (!picture) return null;
  return (
    <Modal visible transparent animationType="fade" onRequestClose={onClose}>
      <Pressable style={styles.back} onPress={onClose}>
        <View style={styles.bar}>
          <Text style={styles.title} numberOfLines={1}>{picture.label}</Text>
          <Pressable hitSlop={12} onPress={onClose} accessibilityRole="button" accessibilityLabel="Close">
            <AppIcon name="close" size={24} color="#fff" />
          </Pressable>
        </View>
        <Image source={{ uri: picture.uri }} style={styles.image} resizeMode="contain" />
        <Pressable style={styles.open} onPress={() => Linking.openURL(picture.uri)} accessibilityRole="button">
          <AppIcon name="open-in-new" size={16} color="#fff" />
          <Text style={styles.openText}>Open full size</Text>
        </Pressable>
      </Pressable>
    </Modal>
  );
}

const useStyles = makeStyles(() => ({
  back: { flex: 1, backgroundColor: "rgba(0,0,0,0.92)", alignItems: "center", justifyContent: "center" },
  bar: {
    position: "absolute", top: 0, left: 0, right: 0,
    flexDirection: "row", alignItems: "center", justifyContent: "space-between",
    paddingHorizontal: spacing.lg, paddingVertical: spacing.xxl, gap: spacing.md,
  },
  title: { ...type.title, color: "#fff", flex: 1 },
  image: { width: "94%", height: "72%" },
  open: {
    position: "absolute", bottom: spacing.xxl,
    flexDirection: "row", alignItems: "center", gap: spacing.xs,
    paddingHorizontal: spacing.lg, paddingVertical: spacing.sm,
    borderRadius: 999, borderWidth: 1, borderColor: "#ffffff55",
  },
  openText: { ...type.label, color: "#fff" },
}));
