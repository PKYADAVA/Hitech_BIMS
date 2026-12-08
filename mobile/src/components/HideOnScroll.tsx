import React, { createContext, useContext, useEffect, useMemo, useRef, useState } from "react";
import {
  Animated, LayoutChangeEvent, NativeScrollEvent, NativeSyntheticEvent, View,
} from "react-native";

import { afterDrag, nothingToScroll } from "@/utils/scrollHide";

type DragEvent = NativeSyntheticEvent<NativeScrollEvent>;

interface HideOnScroll {
  /** True while what sits above the list should be out of the way. */
  hidden: boolean;
  /** Spread onto the screen's scroller. */
  scrollProps: {
    onScrollBeginDrag?: (e: DragEvent) => void;
    onScrollEndDrag?: (e: DragEvent) => void;
    onMomentumScrollEnd?: (e: DragEvent) => void;
    onContentSizeChange?: (width: number, height: number) => void;
    onLayout?: (e: LayoutChangeEvent) => void;
  };
}

// Outside a provider a screen simply never hides anything.
const Context = createContext<HideOnScroll>({ hidden: false, scrollProps: {} });

export const useHideOnScroll = () => useContext(Context);

/**
 * One per screen: swiping up the list hides what is above it, swiping back
 * brings it down again. Decided when the finger lifts, because resizing the
 * list under a finger that is still dragging makes it jitter.
 */
export function HideOnScrollProvider({ children }: { children: React.ReactNode }) {
  const [hidden, setHidden] = useState(false);
  const start = useRef(0);
  const size = useRef({ content: 0, viewport: 0 });

  const scrollProps = useMemo<HideOnScroll["scrollProps"]>(() => {
    const showIfItFits = () => {
      if (nothingToScroll(size.current.content, size.current.viewport)) setHidden(false);
    };
    return {
      onScrollBeginDrag: (e) => { start.current = e.nativeEvent.contentOffset.y; },
      onScrollEndDrag: (e) => {
        const { contentOffset, contentSize, layoutMeasurement } = e.nativeEvent;
        const end = { y: contentOffset.y, content: contentSize.height, viewport: layoutMeasurement.height };
        setHidden((was) => afterDrag(was, start.current, end));
      },
      // A flick that coasts all the way back to the top.
      onMomentumScrollEnd: (e) => {
        if (e.nativeEvent.contentOffset.y <= 0) setHidden(false);
      },
      onContentSizeChange: (_width, height) => {
        size.current.content = height;
        showIfItFits();
      },
      onLayout: (e) => {
        size.current.viewport = e.nativeEvent.layout.height;
        showIfItFits();
      },
    };
  }, []);

  const value = useMemo(() => ({ hidden, scrollProps }), [hidden, scrollProps]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

/** Slides its contents shut while the screen's list is being read, and open again. */
export function Collapsible({ children }: { children: React.ReactNode }) {
  const { hidden } = useHideOnScroll();
  const [height, setHeight] = useState<number>();
  const open = useRef(new Animated.Value(1)).current;

  useEffect(() => {
    Animated.timing(open, { toValue: hidden ? 0 : 1, duration: 180, useNativeDriver: false }).start();
  }, [hidden, open]);

  return (
    <Animated.View
      style={[
        { overflow: "hidden" },
        // Left to size itself until the contents have been measured once.
        height === undefined ? null
          : { height: open.interpolate({ inputRange: [0, 1], outputRange: [0, height] }) },
      ]}
      importantForAccessibility={hidden ? "no-hide-descendants" : "auto"}
      accessibilityElementsHidden={hidden}
    >
      {/* Taken out of the flow once measured: inside it, the layout engine squeezes the
          contents to the closing box and they report a height of nothing. Pinned to the
          bottom edge, so they slide up under the header as the box closes. */}
      <View
        style={height === undefined ? null : { position: "absolute", left: 0, right: 0, bottom: 0 }}
        onLayout={(e) => setHeight(e.nativeEvent.layout.height)}
      >
        {children}
      </View>
    </Animated.View>
  );
}
