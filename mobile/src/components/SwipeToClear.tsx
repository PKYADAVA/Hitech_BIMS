import React, { useRef } from "react";
import { Animated, PanResponder, StyleSheet, Text, View } from "react-native";

import { isSwipe, swipedAway } from "@/domain/swipe";
import { radius, spacing, type, useTheme } from "@/theme";

/**
 * A row that can be swiped left or right to clear it. React Native's own
 * PanResponder and Animated, so it reaches phones as an ordinary app update —
 * no native gesture library.
 */
export function SwipeToClear({
  onClear,
  children,
}: {
  /** Resolves once cleared; a rejection brings the row back. */
  onClear: () => Promise<unknown>;
  children: React.ReactNode;
}) {
  const { colors } = useTheme();
  const x = useRef(new Animated.Value(0)).current;
  const width = useRef(0);
  const clear = useRef(onClear);
  clear.current = onClear;

  const pan = useRef(
    (() => {
      const back = () =>
        Animated.spring(x, { toValue: 0, useNativeDriver: false, bounciness: 0 }).start();
      return PanResponder.create({
        // Captured, so a drag that starts on the card's own buttons still swipes.
        onMoveShouldSetPanResponderCapture: (_, g) => isSwipe(g.dx, g.dy),
        onPanResponderMove: (_, g) => x.setValue(g.dx),
        // Once swiping, the list must not take the finger back to scroll.
        onPanResponderTerminationRequest: () => false,
        onPanResponderTerminate: back,
        onPanResponderRelease: (_, g) => {
          if (!swipedAway(g.dx, g.vx, width.current)) {
            back();
            return;
          }
          Animated.timing(x, {
            toValue: Math.sign(g.dx) * width.current,
            duration: 160,
            useNativeDriver: false,
          }).start(() => {
            clear.current().catch(back);
          });
        },
      });
    })(),
  ).current;

  return (
    <View
      onLayout={(e) => {
        width.current = e.nativeEvent.layout.width;
      }}
    >
      {/* Seen only while the row is being dragged off it. */}
      <Animated.View
        style={[
          styles.under,
          {
            backgroundColor: colors.dangerLight,
            opacity: x.interpolate({
              inputRange: [-24, 0, 24], outputRange: [1, 0, 1], extrapolate: "clamp",
            }),
          },
        ]}
      >
        <Text style={[styles.word, { color: colors.danger }]}>Clear</Text>
        <Text style={[styles.word, { color: colors.danger }]}>Clear</Text>
      </Animated.View>
      <Animated.View style={{ transform: [{ translateX: x }] }} {...pan.panHandlers}>
        {children}
      </Animated.View>
    </View>
  );
}

const styles = StyleSheet.create({
  under: {
    ...StyleSheet.absoluteFillObject,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingHorizontal: spacing.lg,
    borderRadius: radius.lg,
  },
  word: { ...type.label },
});
