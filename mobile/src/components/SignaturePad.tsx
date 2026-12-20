import React, { useCallback, useMemo, useRef, useState } from "react";
import { LayoutChangeEvent, PanResponder, Pressable, Text, View } from "react-native";

import { Stroke } from "@/domain/lifting";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";

/**
 * A signature, drawn with a finger.
 *
 * Plain Views and a PanResponder — no drawing library — so it ships to a phone as an ordinary
 * app update. Each stroke is a run of points kept as fractions of the pad (0..1), which is what
 * the server stores and what the printed challan redraws, so the same signature comes out at any
 * size. A line is drawn as many short, rotated bars; a signature is a few hundred points, which
 * is nothing.
 *
 * Drawing steals the gesture from the page around it (`onDrawing`), otherwise a downward flick
 * of the pen scrolls the screen instead of inking a line.
 */

const INK = "#0f172a";
const WIDTH = 2.4;

/** A short bar from one point to the next. */
function Segment({ a, b }: { a: [number, number]; b: [number, number] }) {
  const dx = b[0] - a[0];
  const dy = b[1] - a[1];
  const length = Math.hypot(dx, dy);
  if (length < 0.2) return null;
  const angle = Math.atan2(dy, dx);
  return (
    <View
      pointerEvents="none"
      style={{
        position: "absolute",
        left: (a[0] + b[0]) / 2 - length / 2,
        top: (a[1] + b[1]) / 2 - WIDTH / 2,
        width: length + 0.6,
        height: WIDTH,
        borderRadius: WIDTH / 2,
        backgroundColor: INK,
        transform: [{ rotate: `${angle}rad` }],
      }}
    />
  );
}

function Ink({ strokes, w, h }: { strokes: Stroke[]; w: number; h: number }) {
  return (
    <>
      {strokes.map((stroke, i) =>
        stroke.slice(1).map((p, j) => (
          <Segment key={`${i}-${j}`}
            a={[stroke[j][0] * w, stroke[j][1] * h]} b={[p[0] * w, p[1] * h]} />
        )))}
    </>
  );
}

export function SignaturePad({
  label, value, onChange, onDrawing, height = 120, readOnly,
}: {
  label: string;
  value: Stroke[] | null;
  onChange: (next: Stroke[] | null) => void;
  /** Tell the page to stop scrolling while a stroke is being drawn. */
  onDrawing?: (drawing: boolean) => void;
  height?: number;
  readOnly?: boolean;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  const [size, setSize] = useState({ w: 0, h: height });
  const [live, setLive] = useState<Stroke | null>(null);
  const strokes = value ?? [];

  // The responder is built once; what it reads changes every stroke, so it reads through refs.
  const current = useRef<Stroke>([]);
  const settled = useRef<Stroke[]>(strokes);
  settled.current = strokes;
  const box = useRef(size);
  box.current = size;
  const emit = useRef(onChange);
  emit.current = onChange;
  const drawing = useRef(onDrawing);
  drawing.current = onDrawing;

  const point = (x: number, y: number): [number, number] => {
    const { w, h } = box.current;
    return [Math.min(1, Math.max(0, x / (w || 1))), Math.min(1, Math.max(0, y / (h || 1)))];
  };

  const responder = useMemo(() => PanResponder.create({
    onStartShouldSetPanResponder: () => !readOnly,
    onMoveShouldSetPanResponder: () => !readOnly,
    onPanResponderTerminationRequest: () => false,
    onPanResponderGrant: (e) => {
      drawing.current?.(true);
      current.current = [point(e.nativeEvent.locationX, e.nativeEvent.locationY)];
      setLive([...current.current]);
    },
    onPanResponderMove: (e) => {
      current.current.push(point(e.nativeEvent.locationX, e.nativeEvent.locationY));
      setLive([...current.current]);
    },
    onPanResponderRelease: () => finish(),
    onPanResponderTerminate: () => finish(),
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }), [readOnly]);

  function finish() {
    drawing.current?.(false);
    const done = current.current;
    current.current = [];
    setLive(null);
    // A tap leaves a single point: that is not a stroke.
    if (done.length >= 2) emit.current([...settled.current, done]);
  }

  const onLayout = useCallback((e: LayoutChangeEvent) => {
    setSize({ w: e.nativeEvent.layout.width, h: e.nativeEvent.layout.height });
  }, []);

  const empty = !strokes.length && !live;
  return (
    <View style={styles.wrap}>
      <View style={styles.head}>
        <Text style={styles.label}>{label}</Text>
        {!readOnly && strokes.length > 0 ? (
          <View style={styles.actions}>
            <Pressable onPress={() => onChange(strokes.length > 1 ? strokes.slice(0, -1) : null)} hitSlop={8}>
              <Text style={styles.action}>Undo</Text>
            </Pressable>
            <Pressable onPress={() => onChange(null)} hitSlop={8}>
              <Text style={[styles.action, { color: colors.danger }]}>Clear</Text>
            </Pressable>
          </View>
        ) : null}
      </View>
      <View style={[styles.pad, { height }]} onLayout={onLayout} {...responder.panHandlers}>
        {empty ? <Text style={styles.hint}>{readOnly ? "No signature" : "Sign here"}</Text> : null}
        <View style={styles.baseline} pointerEvents="none" />
        <Ink strokes={live ? [...strokes, live] : strokes} w={size.w} h={size.h} />
      </View>
    </View>
  );
}

/** What the pad holds, drawn small — for a summary or the success screen. */
export function SignatureThumb({ value, height = 56 }: { value: Stroke[] | null; height?: number }) {
  const styles = useStyles();
  const [w, setW] = useState(0);
  if (!value?.length) return null;
  return (
    <View style={[styles.thumb, { height }]} onLayout={(e) => setW(e.nativeEvent.layout.width)}>
      <Ink strokes={value} w={w} h={height} />
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  wrap: { gap: spacing.xs },
  head: { flexDirection: "row", justifyContent: "space-between", alignItems: "center" },
  label: { ...type.caption, color: colors.textMuted, fontWeight: "600" },
  actions: { flexDirection: "row", gap: spacing.lg },
  action: { ...type.caption, color: colors.tint, fontWeight: "700" },
  pad: {
    borderWidth: 1, borderColor: colors.borderStrong, borderStyle: "dashed", borderRadius: radius.md,
    backgroundColor: "#ffffff", overflow: "hidden", justifyContent: "center", alignItems: "center",
  },
  hint: { ...type.body, color: "#94a3b8" },
  baseline: {
    position: "absolute", left: spacing.lg, right: spacing.lg, bottom: 26, height: 1,
    backgroundColor: "#cbd5e1",
  },
  thumb: {
    borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm, backgroundColor: "#ffffff",
    overflow: "hidden",
  },
}));
