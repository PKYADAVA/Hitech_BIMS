import React, { useRef, useState } from "react";
import {
  Image, Linking, Modal, Pressable, ScrollView, Text, useWindowDimensions, View,
} from "react-native";

import { makeStyles, spacing, type } from "@/theme";
import { AppIcon } from "./AppIcon";

export interface ViewedPicture {
  uri: string;
  label: string;
}

/**
 * A picture opened over the page it belongs to. Given the record's other
 * pictures too, a sideways swipe moves between them. Tapping closes it.
 */
export function PictureViewer({
  picture,
  pictures,
  onClose,
}: {
  picture: ViewedPicture | null;
  /** Everything that can be swiped through, the opened one among them. */
  pictures?: ViewedPicture[];
  onClose: () => void;
}) {
  if (!picture) return null;
  const all = pictures?.length ? pictures : [picture];
  // Mounted afresh each time, so it starts on the picture that was tapped.
  return <Open all={all} start={Math.max(0, all.findIndex((p) => p.uri === picture.uri))} onClose={onClose} />;
}

function Open({ all, start, onClose }: { all: ViewedPicture[]; start: number; onClose: () => void }) {
  const styles = useStyles();
  const { width } = useWindowDimensions();
  const [page, setPage] = useState(start);
  const pager = useRef<ScrollView>(null);
  const shown = all[Math.min(page, all.length - 1)];
  return (
    <Modal visible transparent animationType="fade" onRequestClose={onClose}>
      <View style={styles.back}>
        <ScrollView
          ref={pager} horizontal pagingEnabled showsHorizontalScrollIndicator={false}
          scrollEventThrottle={32}
          onScroll={(e) => setPage(Math.round(e.nativeEvent.contentOffset.x / width))}
          onLayout={() => pager.current?.scrollTo({ x: start * width, animated: false })}
        >
          {all.map((p, i) => (
            <Pressable key={`${p.uri}-${i}`} style={[styles.page, { width }]} onPress={onClose}>
              <Image source={{ uri: p.uri }} style={styles.image} resizeMode="contain" />
            </Pressable>
          ))}
        </ScrollView>
        <View style={styles.bar}>
          <Text style={styles.title} numberOfLines={1}>{shown.label}</Text>
          {all.length > 1 ? <Text style={styles.count}>{page + 1} / {all.length}</Text> : null}
          <Pressable hitSlop={12} onPress={onClose} accessibilityRole="button" accessibilityLabel="Close">
            <AppIcon name="close" size={24} color="#fff" />
          </Pressable>
        </View>
        {all.length > 1 ? (
          <View style={styles.dots} pointerEvents="none">
            {all.map((p, i) => <View key={`${p.uri}-${i}`} style={[styles.dot, i === page && styles.dotOn]} />)}
          </View>
        ) : null}
        <Pressable style={styles.open} onPress={() => Linking.openURL(shown.uri)} accessibilityRole="button">
          <AppIcon name="open-in-new" size={16} color="#fff" />
          <Text style={styles.openText}>Open full size</Text>
        </Pressable>
      </View>
    </Modal>
  );
}

const useStyles = makeStyles(() => ({
  back: { flex: 1, backgroundColor: "rgba(0,0,0,0.92)", alignItems: "center", justifyContent: "center" },
  page: { alignItems: "center", justifyContent: "center" },
  count: { ...type.label, color: "#ffffffcc" },
  dots: { position: "absolute", bottom: 90, flexDirection: "row", gap: 6 },
  dot: { width: 7, height: 7, borderRadius: 4, backgroundColor: "#ffffff55" },
  dotOn: { backgroundColor: "#fff", width: 16 },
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
