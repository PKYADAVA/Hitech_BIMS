import { NativeStackScreenProps } from "@react-navigation/native-stack";
import { useQuery } from "@tanstack/react-query";
import * as ScreenOrientation from "expo-screen-orientation";
import React, { useEffect, useRef, useState } from "react";
import { Pressable, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { WebView } from "react-native-webview";

import { fetchReportWebLink } from "@/api/reportLink";
import { AppIcon } from "@/components/AppIcon";
import { EmptyOrError, Loading } from "@/components/ui";
import { ModuleStackParams } from "@/navigation/types";
import { makeStyles, spacing } from "@/theme";

import { INJECT_REPORT_COMPACT_CSS } from "./reportCompactCss";

type Props = NativeStackScreenProps<ModuleStackParams, "ReportWebView">;

/**
 * The full web report, inside the app rather than a tab switch away.
 *
 * ReportScreen's native card view covers what fits a phone screen; this is
 * for the report as the ERP actually renders it — every column, the filters,
 * CSV/print — for whoever needs that instead. Logging in is bridged, not
 * asked twice: see api/reportLink.ts.
 *
 * Full-screen, deliberately: the header and the module's bottom tab bar (see
 * ModuleTabBar) both hide themselves on this screen, since a wide desktop
 * table is already fighting for phone width and both cost it real height for
 * no reason a report needs — the floating Close button below is what a
 * header's back arrow would have been.
 *
 * The app is portrait-locked everywhere else, but these reports are wide
 * tables built for a desktop, not a phone held upright — so this one screen
 * opens in landscape (either way up) for the extra width, has a button to
 * turn it upright and back, and switches the rest of the app straight back
 * to portrait the moment it's left.
 */
export function ReportWebViewScreen({ route, navigation }: Props) {
  const { webReportName } = route.params;
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const [webViewError, setWebViewError] = useState(false);

  const [upright, setUpright] = useState(false);
  const openingTurn = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  useEffect(() => {
    // Turned only once this screen has slid in. A screen still showing when the phone turns
    // (alerts, search) keeps the sideways size after the report is closed.
    openingTurn.current = setTimeout(
      () => void ScreenOrientation.lockAsync(ScreenOrientation.OrientationLock.LANDSCAPE), 600);
    return () => {
      clearTimeout(openingTurn.current);
      ScreenOrientation.lockAsync(ScreenOrientation.OrientationLock.PORTRAIT_UP);
    };
  }, []);

  // A lock rather than "follow the phone": auto-rotate is often off on Android.
  const turnPage = () => {
    clearTimeout(openingTurn.current);
    setUpright(!upright);
    void ScreenOrientation.lockAsync(upright
      ? ScreenOrientation.OrientationLock.LANDSCAPE
      : ScreenOrientation.OrientationLock.PORTRAIT_UP);
  };

  const q = useQuery({
    queryKey: ["report-web-link", webReportName],
    queryFn: () => fetchReportWebLink(webReportName),
    staleTime: 0,
    retry: false,
  });

  // Close on the left, turn on the right: side by side they covered the report's Filters.
  const top = insets.top + spacing.sm;
  const floatingButtons = (
    <>
      <Pressable
        style={[styles.round, { top, left: insets.left + spacing.sm }]}
        onPress={() => navigation.goBack()}
        hitSlop={10}
        accessibilityRole="button"
        accessibilityLabel="Close report"
      >
        <AppIcon name="close" size={22} color="#fff" />
      </Pressable>
      <Pressable
        style={[styles.round, { top, right: insets.right + spacing.sm }]}
        onPress={turnPage}
        hitSlop={10}
        accessibilityRole="button"
        accessibilityLabel={upright ? "Turn report sideways" : "Turn report upright"}
      >
        <AppIcon name="screen-rotation" size={20} color="#fff" />
      </Pressable>
    </>
  );

  let body: React.ReactNode;
  if (q.isLoading) {
    body = <Loading label="Opening report…" />;
  } else if (q.isError || !q.data) {
    body = (
      <EmptyOrError
        icon="⚠️"
        message={(q.error as Error)?.message ?? "Could not open this report."}
        onRetry={q.refetch}
      />
    );
  } else if (webViewError) {
    body = (
      <EmptyOrError
        icon="⚠️"
        message="Could not load the report page. Check your connection and try again."
        onRetry={() => setWebViewError(false)}
      />
    );
  } else {
    body = (
      <WebView
        source={{ uri: q.data }}
        style={styles.web}
        startInLoadingState
        renderLoading={() => <Loading label="Loading…" />}
        onError={() => setWebViewError(true)}
        onHttpError={() => setWebViewError(true)}
        // The report page already ships a correct responsive viewport meta
        // tag (see templates/base.html) — Android's own legacy "scale the
        // whole page to fit" (the default) fights that instead of trusting
        // it, landing on a zoomed-out, blurry render. Off, the page sizes
        // itself the same way it would in a phone's own browser.
        scalesPageToFit={false}
        injectedJavaScript={INJECT_REPORT_COMPACT_CSS}
      />
    );
  }

  return (
    <View style={styles.screen}>
      {/* Upright, the phone's white status icons would sit on top of the report's title. */}
      {upright && <View style={[styles.statusStrip, { height: insets.top }]} />}
      {body}
      {floatingButtons}
    </View>
  );
}

const useStyles = makeStyles((colors) => ({
  screen: { flex: 1, backgroundColor: colors.bg },
  web: { flex: 1 },
  statusStrip: { backgroundColor: colors.primary },
  round: {
    position: "absolute",
    width: 36, height: 36, borderRadius: 18,
    backgroundColor: "rgba(0,0,0,0.55)",
    alignItems: "center", justifyContent: "center",
  },
}));
