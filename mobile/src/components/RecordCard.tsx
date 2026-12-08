import React, { useState } from "react";
import { Alert, Image, Linking, Pressable, Text, View } from "react-native";

import { MEDIA_BASE_URL } from "@/config";
import { CardView } from "@/config/catalog";
import { fileUrl, isImageFile } from "@/layer/files";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";
import { AppIcon, IconName } from "./AppIcon";
import { PictureViewer } from "./PictureViewer";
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
} as const;

type ActionPalette = Record<
  "info" | "tint" | "warning" | "textMuted" | "success" | "danger" | "textFaint", string>;

const actionColour = (a: RecordAction, colors: ActionPalette) => {
  if (a.disabled) return colors.textFaint;
  if (a.danger) return colors.danger;
  return colors[ACTION_COLOURS[a.key as keyof typeof ACTION_COLOURS] ?? "tint"];
};

/** Renders one catalog CardView: leading icon, title/subtitle, trailing value + badge. */
export function RecordCard({
  view,
  icon,
  accent,
  onPress,
  actions,
}: {
  view: CardView;
  icon: string;
  accent: string;
  onPress?: () => void;
  actions?: RecordAction[];
}) {
  const styles = useStyles();
  const { colors } = useTheme();
  const [viewing, setViewing] = useState<{ uri: string; label: string } | null>(null);
  // A card carrying the record's details has its own arrangement: heading and
  // amount, the headed values, the numbers, the pictures, then the actions.
  const rich = !!(view.fields?.length || view.figures?.length);

  const heading = (
    <View style={styles.main}>
      <IconCircle icon={icon} color={accent} />
      <View style={styles.body}>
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
    <Card onPress={onPress} style={actions?.length || rich ? styles.cardStacked : styles.card}>
      {heading}
      {view.fields?.length ? (
        <View style={styles.fields}>
          {view.fields.map((field) => (
            <View key={field.label} style={styles.field}>
              <Text style={styles.fieldLabel}>{field.label}</Text>
              <Text style={styles.fieldValue}>{field.value}</Text>
            </View>
          ))}
        </View>
      ) : null}
      {view.figures?.length ? (
        <View style={[styles.figures, { backgroundColor: accent + "12" }]}>
          {view.figures.map(([label, value], i) => (
            <View key={label} style={[styles.figure, i > 0 && styles.figureRule]}>
              <Text style={styles.figureValue} numberOfLines={1} adjustsFontSizeToFit>{value}</Text>
              <Text style={styles.figureLabel} numberOfLines={1}>{label}</Text>
            </View>
          ))}
        </View>
      ) : null}
      {view.pictures?.length ? (
        <View style={styles.pictures}>
          {view.pictures.map((picture, i) => {
            const uri = fileUrl(MEDIA_BASE_URL, picture.url);
            return (
              <Pressable
                key={`${picture.url}-${i}`}
                style={styles.picture}
                onPress={() => (isImageFile(picture.url)
                  ? setViewing({ uri, label: picture.label })
                  : Linking.openURL(uri).catch(() =>
                    Alert.alert("Cannot open", "No app on this phone opens that file.")))}
                accessibilityRole="button"
                accessibilityLabel={`Open ${picture.label}`}
              >
                {isImageFile(picture.url) ? (
                  <Image source={{ uri }} style={styles.thumb} resizeMode="cover" />
                ) : (
                  <View style={[styles.thumb, styles.fileThumb]}>
                    <AppIcon name="file-document-outline" size={28} color={colors.danger} />
                  </View>
                )}
                <Text style={styles.pictureLabel} numberOfLines={2}>{picture.label}</Text>
              </Pressable>
            );
          })}
        </View>
      ) : null}
      <PictureViewer picture={viewing} onClose={() => setViewing(null)} />
      {actions?.length ? (
        <View style={[styles.actions, rich && styles.actionsSpread]}>
          {actions.map((a) => (
            <Pressable key={a.key} onPress={a.disabled ? undefined : a.onPress}
                       hitSlop={6} disabled={a.disabled}
                       accessibilityLabel={a.label}
                       accessibilityState={{ disabled: !!a.disabled }}
                       style={[styles.action, rich && styles.actionWide, a.disabled && styles.actionOff,
                               // A wash and an edge of the action's own colour.
                               { backgroundColor: actionColour(a, colors) + "14",
                                 borderColor: actionColour(a, colors) + "55" }]}>
              <AppIcon name={a.icon} size={rich ? 18 : 16}
                       color={actionColour(a, colors)} />
              <Text style={[styles.actionText, rich && styles.actionTextWide, { color: actionColour(a, colors) }]}
                    numberOfLines={1}>
                {a.label}
              </Text>
            </Pressable>
          ))}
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
  pictures: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm, marginTop: spacing.sm },
  picture: { width: 72, gap: 2 },
  fileThumb: { alignItems: "center", justifyContent: "center" },
  thumb: {
    width: 72, height: 72, borderRadius: radius.md,
    borderWidth: 1, borderColor: colors.border, backgroundColor: colors.surfaceAlt,
  },
  pictureLabel: { ...type.caption, fontSize: 10, lineHeight: 13, color: colors.textMuted },
  main: { flexDirection: "row", alignItems: "center", gap: spacing.md },
  actions: {
    flexDirection: "row", justifyContent: "flex-end", flexWrap: "wrap",
    gap: spacing.xs, marginTop: spacing.sm,
    borderTopWidth: 1, borderTopColor: colors.border, paddingTop: spacing.sm,
  },
  action: {
    flexDirection: "row", alignItems: "center", gap: spacing.xs,
    borderWidth: 1, borderColor: colors.border, borderRadius: radius.sm,
    paddingHorizontal: spacing.sm, paddingVertical: spacing.xs,
  },
  actionText: { ...type.caption, fontWeight: "700" },
  // The rich card's actions share its width as one bar, icon over name.
  actionsSpread: { justifyContent: "space-between", flexWrap: "nowrap", gap: spacing.xs },
  actionWide: {
    flex: 1, flexDirection: "column", justifyContent: "center",
    gap: 2, paddingHorizontal: 0,
  },
  // Five share the width, so "WhatsApp" is set a size down to stay whole.
  actionTextWide: { fontSize: 11, lineHeight: 14 },
  actionOff: { opacity: 0.55 },
  body: { flex: 1, gap: 3 },
  title: { ...type.title, color: colors.text },
  subtitle: { ...type.caption, color: colors.textMuted },
  badgeRow: { flexDirection: "row", marginTop: 2 },
  trailing: { alignItems: "flex-end", maxWidth: 120 },
  trailingWhole: { maxWidth: "50%" },
  trailingValue: { ...type.h3, color: colors.text },
  trailingCaption: { ...type.caption, color: colors.textFaint, textTransform: "uppercase" },
}));
