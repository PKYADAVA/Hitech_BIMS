import React from "react";
import { Pressable, View } from "react-native";

import { AppIcon } from "@/components/AppIcon";
import { colors } from "@/theme";

/**
 * A screen opened from the search is the first in its module, which gets no back arrow of its own.
 * This gives it one, leading to the results. Nothing for every other screen.
 */
export function searchBack(route: { params?: object }, navigation: any, color: string) {
  if (!(route.params as { fromSearch?: boolean } | undefined)?.fromSearch) return {};
  return {
    // Android keeps drawing its own arrow beside ours unless told not to.
    headerBackVisible: false,
    headerLeft: () => (
      <Pressable onPress={() => navigation.goBack()} hitSlop={12} accessibilityRole="button"
                 accessibilityLabel="Back" style={{ marginRight: 16 }}>
        <AppIcon name="arrow-left" size={24} color={color} />
      </Pressable>
    ),
  };
}

/**
 * The far end of the top bar, opposite the back arrow: whatever the screen has there, then a cross
 * that closes what is open and goes Home. Every header with a back arrow ends with it, so a screen
 * that puts its own button on the right wraps it in this.
 */
export function HeaderEnd({ navigation, children, tint }: {
  navigation: any; children?: React.ReactNode; tint?: string;
}) {
  const close = () => {
    if (navigation.getState().index > 0) navigation.popToTop();
    // A screen that asks before it is left holds this back; stay with its question.
    if (navigation.getState().index === 0) navigation.navigate("App", { screen: "Home" });
  };

  return (
    <View style={{ flexDirection: "row", alignItems: "center", gap: 16 }}>
      {children}
      <Pressable onPress={close} hitSlop={10} accessibilityRole="button" accessibilityLabel="Close">
        <AppIcon name="close" size={24} color={tint ?? colors.onDark} />
      </Pressable>
    </View>
  );
}
