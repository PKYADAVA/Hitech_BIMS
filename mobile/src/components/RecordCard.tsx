import React, { useState } from "react";
import { Alert, Image, Linking, Pressable, ScrollView, Text, View } from "react-native";

import { MEDIA_BASE_URL } from "@/config";
import { CardView } from "@/config/catalog";
import { fileUrl, isImageFile } from "@/layer/files";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";
import { AppIcon, IconName } from "./AppIcon";
import { PictureViewer, ViewedPicture } from "./PictureViewer";
import { Badge, Card, IconCircle } from "./ui";

/**
 * One action offered on a card — the register's Actions column, as a row of
 * buttons under the record rather than a column beside it.
 */
export interface RecordAction {
  key: string;
  label: string;
  icon: IconName;
  /** Destructive actions read in the danger colour, as they do on the web. */
  danger?: boolean;
  /**
   * Shown but not offered. Greying an action out says the record is past the
   * point where it applies; removing it leaves the row looking as though the
   * action never existed, and the buttons shifting about between rows.
   */
  disabled?: boolean;
  onPress: () => void;
}

/**
 * Each action keeps one colour on every list, the web register's where it has
 * the button: blue Edit, grey Upload, green WhatsApp, red Delete.
 */
const ACTION_COLOURS = {
  view: "info",
  edit: "tint",
  "request-edit": "warning",
  upload: "textMuted",
  whatsapp: "success",
  send: "success",
  toggle: "info",
  print: "textMuted",
  convert: "success",
} as const;

type ActionPalette = Record<
  "info" | "tint" | "warning" | "textMuted" | "success" | "danger" | "textFaint", string>;

const actionColour = (a: RecordAction, colors: ActionPalette) => {
  if (a.disabled) return colors.textFaint;
  if (a.danger) return colors.danger;
  return colors[ACTION_COLOURS[a.key as keyof typeof ACTION_COLOURS] ?? "tint"];
};

/** With more actions than this, they are drawn smaller to stay in one row. */
const ROOMY = 5;

/** The size of the picture box; a page of the pager is exactly this wide. */
const BOX = 60;

/**
 * One box for all of a record's pictures: swipe it sideways to see the next,
 * with a dot for each. Tapping opens the picture full screen; a PDF opens in
 * whatever app on the phone reads it.
 */
function PictureBox({ pictures, accent, onOpen }: {
  pictures: NonNullable<CardView["pictures"]>;
  accent: string;
  onOpen: (picture: ViewedPicture, all: ViewedPicture[]) => void;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  const [page, setPage] = useState(0);
  const at = Math.min(page, pictures.length - 1);
  // What the full-screen view can swipe through: the pictures, not the PDFs.
  const images = pictures.filter((p) => isImageFile(p.url))
    .map((p) => ({ uri: fileUrl(MEDIA_BASE_URL, p.url), label: p.label }));
  if (!pictures.length) {
    return (
      <View style={styles.pictures}>
        <View style={styles.thumb} accessibilityLabel="No attachment" />
      </View>
    );
  }
  return (
    <View style={styles.pictures}>
      <ScrollView
        horizontal pagingEnabled nestedScrollEnabled showsHorizontalScrollIndicator={false}
        style={styles.pager} scrollEventThrottle={32}
        onScroll={(e) => setPage(Math.round(e.nativeEvent.contentOffset.x / BOX))}
      >
        {pictures.map((picture, i) => {
          const uri = fileUrl(MEDIA_BASE_URL, picture.url);
          return (
            <Pressable
              key={`${picture.url}-${i}`}
              onPress={() => (isImageFile(picture.url)
                ? onOpen({ uri, label: picture.label }, images)
                : Linking.openURL(uri).catch(() =>
                  Alert.alert("Cannot open", "No app on this phone opens that file.")))}
              accessibilityRole="button"
              accessibilityLabel={`Open ${picture.label}, ${i + 1} of ${pictures.length}`}
            >
              {isImageFile(picture.url) ? (
                <Image source={{ uri }} style={styles.thumb} resizeMode="cover" />
              ) : (
                <View style={[styles.thumb, styles.fileThumb]}>
                  <AppIcon name="file-document-outline" size={28} color={colors.danger} />
                </View>
              )}
            </Pressable>
          );
        })}
      </ScrollView>
      {pictures.length > 1 ? (
        <View style={styles.dots}>
          {pictures.map((picture, i) => (
            <View key={`${picture.url}-${i}`}
                  style={[styles.dot, i === at && { backgroundColor: accent, width: 12 }]} />
          ))}
        </View>
      ) : null}
    </View>
  );
}

/** Renders one catalog CardView: leading icon, title/subtitle, trailing value + badge. */
export function RecordCard({
  view,
  icon,
  accent,
  onPress,
  actions,
  compact,
}: {
  view: CardView;
  icon: string;
  accent: string;
  onPress?: () => void;
  actions?: RecordAction[];
  /** Tighter spacing for a long list of day-by-day rows: less padding, a
   *  picture box only when there is a picture, smaller buttons. */
  compact?: boolean;
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  const [viewing, setViewing] = useState<{ picture: ViewedPicture; all: ViewedPicture[] } | null>(null);
  // A card carrying the record's details has its own arrangement: heading and
  // amount, the headed values, the numbers, the pictures, then the actions.
  const rich = !!(view.fields?.length || view.figures?.length);

  // The record's papers, between its number and its amount.
  // A list that takes attachments keeps the box even when a record has none yet.
  const pictures = view.pictures && !(compact && !view.pictures.length) ? (
    <PictureBox pictures={view.pictures} accent={accent}
                onOpen={(picture, all) => setViewing({ picture, all })} />
  ) : null;

  const heading = compact ? (
    <View style={styles.compactHead}>
      <Text style={styles.compactTitle} numberOfLines={1}>{view.title}</Text>
      {view.subtitle ? <Text style={styles.compactDate} numberOfLines={1}>{view.subtitle}</Text> : null}
      {pictures}
      <View style={styles.compactEnd}>
        {view.trailing ? (
          <Text style={styles.compactWeight} numberOfLines={1}>
            {view.trailing.value}
            <Text style={styles.compactUnit}> {view.trailing.caption?.replace(/^Avg Wt/i, "g avg").replace(/\(g\)/i, "")}</Text>
          </Text>
        ) : null}
        {view.badge ? <Badge label={view.badge.label} tone={view.badge.tone} /> : null}
      </View>
    </View>
  ) : (
    <View style={styles.main}>
      {/* A detailed card gives the icon's room to the pictures: it is the same on every row. */}
      {rich ? null : <IconCircle icon={icon} color={accent} />}
      <View style={pictures ? styles.bodyBeside : styles.body}>
        <Text style={styles.title} numberOfLines={1}>
          {view.title}
        </Text>
        {view.subtitle ? (
          <Text style={styles.subtitle} numberOfLines={1}>
            {view.subtitle}
          </Text>
        ) : null}
        {view.badge && !rich ? (
          <View style={styles.badgeRow}>
            <Badge label={view.badge.label} tone={view.badge.tone} />
          </View>
        ) : null}
      </View>
      {pictures}
      {view.trailing || (rich && view.badge) ? (
        // A card that lists its details cuts nothing short, the amount included.
        <View style={[styles.trailing, rich && styles.trailingWhole]}>
          {view.trailing ? (
            <Text style={styles.trailingValue} numberOfLines={1}>
              {view.trailing.value}
            </Text>
          ) : null}
          {view.trailing?.caption ? (
            <Text style={styles.trailingCaption}>{view.trailing.caption}</Text>
          ) : null}
          {view.badge && rich ? <Badge label={view.badge.label} tone={view.badge.tone} /> : null}
        </View>
      ) : null}
    </View>
  );

  return (
    <Card onPress={onPress}
          style={compact ? styles.cardCompact
            : actions?.length || rich ? styles.cardStacked : styles.card}>
      {heading}
      {compact && view.fields?.length ? (
        <Text style={styles.compactFields} numberOfLines={3}>
          {view.fields.map((f, i) => (
            <Text key={f.label}>
              {i ? "   " : ""}<Text style={styles.compactLabel}>{f.label} </Text>{f.value}
            </Text>
          ))}
        </Text>
      ) : null}
      {!compact && view.fields?.length ? (
        <View style={[styles.fields, compact && styles.fieldsCompact]}>
          {view.fields.map((field) => (
            <View key={field.label} style={styles.field}>
              <Text style={styles.fieldLabel}>{field.label}</Text>
              <Text style={styles.fieldValue}>{field.value}</Text>
            </View>
          ))}
        </View>
      ) : null}
      {view.figures?.length ? (
        <View style={[styles.figures, compact && styles.figuresCompact,
                      { backgroundColor: accent + "12" }]}>
          {view.figures.map(([label, value], i) => (
            <View key={label} style={[styles.figure, i > 0 && styles.figureRule]}>
              {compact ? (
                <Text style={styles.figureInline} numberOfLines={1}>
                  <Text style={styles.figureValueCompact}>{value}</Text> {label}
                </Text>
              ) : (
                <>
                  <Text style={styles.figureValue} numberOfLines={1} adjustsFontSizeToFit>{value}</Text>
                  <Text style={styles.figureLabel} numberOfLines={1}>{label}</Text>
                </>
              )}
            </View>
          ))}
        </View>
      ) : null}
      <PictureViewer picture={viewing?.picture ?? null} pictures={viewing?.all}
                     onClose={() => setViewing(null)} />
      {actions?.length ? (
        <View style={[styles.actions, actions.length > ROOMY && styles.actionsTight,
                      compact && styles.actionsCompact]}>
          {actions.map((a) => {
            const colour = actionColour(a, colors);
            return (
              <Pressable key={a.key} onPress={a.disabled ? undefined : a.onPress}
                         hitSlop={4} disabled={a.disabled}
                         accessibilityRole="button" accessibilityLabel={a.label}
                         accessibilityState={{ disabled: !!a.disabled }}
                         style={({ pressed }) => [styles.action, a.disabled && styles.actionOff,
                                                  pressed && styles.actionPressed]}>
                {/* The module grid's icon: a wash of the action's own colour, no box round it all. */}
                <View style={[styles.actionIcon, actions.length > ROOMY && styles.actionIconTight,
                              compact && styles.actionIconCompact, { backgroundColor: colour + "1f" }]}>
                  <AppIcon name={a.icon} size={compact ? 15 : actions.length > ROOMY ? 16 : 18} color={colour} />
                </View>
                <Text
                  style={[styles.actionText, actions.length > ROOMY && styles.actionTextTight,
                          compact && styles.actionTextCompact, { color: colour }]}
                  numberOfLines={actions.length > ROOMY ? 1 : 2}
                  adjustsFontSizeToFit={actions.length > ROOMY} minimumFontScale={0.8}
                >
                  {a.label}
                </Text>
              </Pressable>
            );
          })}
        </View>
      ) : null}
    </Card>
  );
}

const useStyles = makeStyles((colors) => ({
  card: { flexDirection: "row", alignItems: "center", gap: spacing.md, padding: spacing.md },
  // With actions or details the card is stacked rows, so the record and what
  // sits under it cannot fight for the same width on a narrow phone.
  cardStacked: { padding: spacing.md },
  cardCompact: { paddingVertical: spacing.sm, paddingHorizontal: spacing.md },
  fieldsCompact: { marginTop: spacing.xs, rowGap: 2, paddingTop: spacing.xs },
  figuresCompact: { marginTop: spacing.xs, paddingVertical: 2 },
  figureValueCompact: { ...type.label, fontSize: 14, lineHeight: 18, fontWeight: "700", color: colors.text },
  actionsCompact: { marginTop: spacing.xs, paddingTop: spacing.xs },
  actionIconCompact: { width: 24, height: 24, borderRadius: 8 },
  actionTextCompact: { fontSize: 10, lineHeight: 12 },
  compactHead: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  compactTitle: { ...type.label, fontWeight: "700", color: colors.text },
  compactDate: { ...type.caption, color: colors.textMuted, flex: 1 },
  compactEnd: { alignItems: "flex-end" },
  compactWeight: { ...type.label, fontWeight: "700", color: colors.text },
  compactUnit: { ...type.caption, fontSize: 10, color: colors.textFaint },
  compactFields: { ...type.caption, color: colors.text, marginTop: 2 },
  compactLabel: { color: colors.textFaint, fontSize: 10, textTransform: "uppercase" },
  figureInline: { ...type.caption, fontSize: 12, color: colors.textMuted },
  fields: {
    flexDirection: "row", flexWrap: "wrap", justifyContent: "space-between",
    rowGap: spacing.sm, marginTop: spacing.md,
    borderTopWidth: 1, borderTopColor: colors.border, paddingTop: spacing.sm,
  },
  field: { width: "48%" },
  fieldLabel: {
    ...type.caption, fontSize: 10, lineHeight: 13, letterSpacing: 0.4,
    textTransform: "uppercase", color: colors.textFaint,
  },
  fieldValue: { ...type.label, color: colors.text },
  figures: {
    flexDirection: "row", marginTop: spacing.md,
    borderRadius: radius.md, paddingVertical: spacing.sm,
  },
  figure: { flex: 1, alignItems: "center", paddingHorizontal: 2 },
  figureRule: { borderLeftWidth: 1, borderLeftColor: colors.border },
  figureValue: { ...type.title, color: colors.text },
  figureLabel: { ...type.caption, fontSize: 10, lineHeight: 13, color: colors.textMuted },
  // Takes the room between the number and the amount, and sits in the middle of it.
  pictures: { flex: 1, alignItems: "center", gap: 4 },
  pager: { width: BOX, height: BOX, flexGrow: 0 },
  dots: { flexDirection: "row", gap: 4 },
  dot: { width: 5, height: 5, borderRadius: 3, backgroundColor: colors.borderStrong },
  fileThumb: { alignItems: "center", justifyContent: "center" },
  thumb: {
    width: BOX, height: BOX, borderRadius: radius.md,
    borderWidth: 1, borderColor: colors.border, backgroundColor: colors.surfaceAlt,
  },
  main: { flexDirection: "row", alignItems: "center", gap: spacing.md },
  // One bar under the record, shared evenly, icon over name.
  actions: {
    flexDirection: "row", gap: spacing.xs, marginTop: spacing.sm,
    borderTopWidth: 1, borderTopColor: colors.border, paddingTop: spacing.sm,
  },
  action: { flex: 1, alignItems: "center", gap: 3 },
  actionsTight: { gap: 0 },
  actionIconTight: { width: 30, height: 30, borderRadius: 10 },
  actionTextTight: { fontSize: 9, lineHeight: 12, letterSpacing: -0.3 },
  actionIcon: { width: 34, height: 34, borderRadius: 34 / 3, alignItems: "center", justifyContent: "center" },
  actionPressed: { opacity: 0.6 },
  // Five share the width, so the name is set small to keep "WhatsApp" whole.
  actionText: { ...type.caption, fontSize: 11, lineHeight: 14, fontWeight: "700", textAlign: "center" },
  actionOff: { opacity: 0.55 },
  body: { flex: 1, gap: 3 },
  // With pictures beside it, the number takes only what it needs. No `flex` here: any flex
  // above zero starts the column at no width, and the number vanishes.
  bodyBeside: { flexShrink: 1, gap: 3 },
  title: { ...type.title, color: colors.text },
  subtitle: { ...type.caption, color: colors.textMuted },
  badgeRow: { flexDirection: "row", marginTop: 2 },
  trailing: { alignItems: "flex-end", maxWidth: 120 },
  trailingWhole: { maxWidth: "50%" },
  trailingValue: { ...type.h3, color: colors.text },
  trailingCaption: { ...type.caption, color: colors.textFaint, textTransform: "uppercase" },
}));
