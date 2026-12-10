import { NativeStackScreenProps } from "@react-navigation/native-stack";
import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Pressable, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { WebView, WebViewMessageEvent } from "react-native-webview";

import { http } from "@/api/client";
import { Envelope } from "@/api/types";
import { AppIcon, IconName } from "@/components/AppIcon";
import { MEDIA_BASE_URL } from "@/config";
import { ModuleStackParams } from "@/navigation/types";
import { makeStyles, radius, spacing, type, useTheme } from "@/theme";
import { notify } from "@/ui/confirm";
import { printSheet, shareImage, sharePdf } from "@/utils/printing";

type Props = NativeStackScreenProps<ModuleStackParams, "DocumentPrint">;

/**
 * A document as the ERP prints it, with the web register's Print and Share
 * (as PDF or image). The sheet is built by the web's own renderer.
 */
export function DocumentPrintScreen({ navigation, route }: Props) {
  const { path, html, title, action } = route.params;
  const styles = useStyles();
  const { colors } = useTheme();
  const insets = useSafeAreaInsets();
  const web = useRef<WebView>(null);
  const [page, setPage] = useState<{ name: string; html: string } | null>(null);
  /** The finished sheet, once the page has drawn it. */
  const [sheet, setSheet] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const printed = useRef(false);

  useLayoutEffect(() => navigation.setOptions({ title }), [navigation, title]);

  useEffect(() => {
    // A page the phone built itself needs no fetching.
    if (html) { setPage({ name: title, html }); return; }
    if (!path) return;
    http.get<Envelope<{ name: string; html: string }>>(path)
      .then((r) => setPage(r.data.data))
      .catch((e) => setError(e?.message || "Could not open the document."));
  }, [path, html, title]);

  const attempt = async (work: () => Promise<void>) => {
    setBusy(true);
    try {
      await work();
    } catch (e) {
      await notify("Could not do that", (e as { message?: string })?.message ?? "Please try again.");
    } finally {
      setBusy(false);
    }
  };

  const onMessage = (event: WebViewMessageEvent) => {
    const message = JSON.parse(event.nativeEvent.data) as { kind: string; html?: string; data?: string };
    if (message.kind === "sheet" && message.html) {
      setSheet(message.html);
      // Opened from the card's Print button: go straight to the printer.
      if (action === "print" && !printed.current) {
        printed.current = true;
        attempt(() => printSheet(message.html!));
      }
    } else if (message.kind === "image" && message.data) {
      attempt(() => shareImage(message.data!, page!.name));
    } else if (message.kind === "failed") {
      setBusy(false);
      notify("Could not make the picture", "Check the connection, or share it as a PDF.");
    }
  };

  const button = (label: string, icon: IconName, onPress: () => void) => (
    <Pressable
      style={[styles.button, (!sheet || busy) && styles.off]} disabled={!sheet || busy}
      onPress={onPress} accessibilityRole="button" accessibilityLabel={label}
    >
      <AppIcon name={icon} size={20} color="#fff" />
      <Text style={styles.buttonText} numberOfLines={1}>{label}</Text>
    </Pressable>
  );

  return (
    <View style={styles.screen}>
      {page ? (
        <WebView
          ref={web} originWhitelist={["*"]} onMessage={onMessage}
          source={{ html: page.html, baseUrl: `${MEDIA_BASE_URL}/` }}
        />
      ) : (
        <Text style={error ? styles.error : styles.empty}>{error || "Loading…"}</Text>
      )}
      <View style={[styles.bar, { paddingBottom: Math.max(insets.bottom, spacing.sm) }]}>
        {button("Print", "printer-outline", () => attempt(() => printSheet(sheet)))}
        {button("Share PDF", "file-pdf-box", () => attempt(() => sharePdf(sheet, page!.name)))}
        {button("Share Image", "image-outline", () => {
          setBusy(true);
          web.current?.injectJavaScript("window.sendImage(); true;");
        })}
      </View>
      {action === "share" && sheet ? (
        <Text style={[styles.hint, { color: colors.textMuted }]}>Choose PDF or Image to share.</Text>
      ) : null}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  empty: { ...type.body, flex: 1, color: colors.textMuted, textAlign: "center", padding: spacing.lg },
  error: { ...type.body, flex: 1, color: colors.danger, textAlign: "center", padding: spacing.lg },
  bar: {
    flexDirection: "row", gap: spacing.xs, padding: spacing.sm,
    borderTopWidth: 1, borderTopColor: colors.border, backgroundColor: colors.surface,
  },
  button: {
    flex: 1, minHeight: 46, flexDirection: "row", alignItems: "center", justifyContent: "center",
    gap: 4, borderRadius: radius.md, backgroundColor: colors.tint,
  },
  buttonText: { ...type.caption, color: "#fff", fontWeight: "800" },
  off: { opacity: 0.5 },
  hint: { ...type.caption, textAlign: "center", paddingBottom: spacing.xs, backgroundColor: colors.surface },
}));
