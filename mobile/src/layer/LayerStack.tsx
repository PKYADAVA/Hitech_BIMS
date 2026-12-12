import { createNativeStackNavigator } from "@react-navigation/native-stack";
import React from "react";
import { Text, View } from "react-native";

import { AlertBell } from "@/components/AlertBell";
import { AppIcon } from "@/components/AppIcon";
import { GlobalSearchButton, GlobalSearchPill } from "@/components/GlobalSearch";
import { HeaderEnd, searchBack } from "@/components/headerBack";
import { SyncStatusChip } from "@/components/SyncStatusChip";
import { useSideNav } from "@/store/sideNavStore";
import { useTheme } from "@/theme";

import { useLayerManifest } from "./hooks";
import { LayerBatchScreen } from "./LayerBatchScreen";
import { LayerHubScreen, LayerListScreen, LayerReportScreen } from "./LayerBrowseScreens";
import { LayerDetailScreen, LayerFormScreen } from "./LayerDocScreens";
import { LayerPageScreen } from "./LayerPageScreen";
import { LayerTabBar } from "./LayerTabBar";

export type LayerStackParams = {
  Hub: { only?: "report" } | undefined;
  List: { kind: "doc" | "master"; key: string };
  Detail: { key: string; id: number };
  Form: { key: string; id?: number; kind?: "doc" | "master"; initial?: Record<string, unknown> };
  Page: { path: string; title?: string };
  Report: { tab: string; title: string };
  /** Several records of one kind in one go. */
  Batch: { kind: "doc" | "master"; key: string };
};

const Stack = createNativeStackNavigator<LayerStackParams>();

/**
 * The Layer module: laid out like the others (branded header, tile hub, the module's own bottom
 * bar), and kept as its own small stack so nothing here can disturb them. Every screen in it is
 * drawn from the server's description of Layer.
 */
export function LayerStack() {
  const { colors } = useTheme();
  const manifest = useLayerManifest();
  return (
    <View style={{ flex: 1 }}>
      <Stack.Navigator
        screenOptions={({ route, navigation }) => ({
          ...searchBack(route, navigation, colors.onDark),
          headerStyle: { backgroundColor: colors.layer },
          headerTintColor: colors.onDark,
          headerTitleStyle: { fontWeight: "800" },
          headerShadowVisible: false,
          contentStyle: { backgroundColor: colors.bg },
          headerRight: () => (
            <HeaderEnd navigation={navigation}>
              <SyncStatusChip tint={colors.onDark} compact />
              {["List", "Report", "Page"].includes(route.name)
                ? <GlobalSearchButton navigation={navigation} tint={colors.onDark} /> : null}
            </HeaderEnd>
          ),
        })}
      >
        <Stack.Screen
          name="Hub"
          component={LayerHubScreen}
          listeners={{ focus: () => useSideNav.getState().setActive("layer") }}
          options={{
            title: manifest.data?.title ?? "Layer",
            headerBackVisible: false,
            headerTitle: () => (
              <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
                <AppIcon name="egg-outline" size={19} color={colors.onDark} />
                <Text style={{ color: colors.onDark, fontSize: 17, fontWeight: "800" }}>
                  {manifest.data?.title ?? "Layer"}
                </Text>
              </View>
            ),
            headerRight: () => (
              <View style={{ flexDirection: "row", alignItems: "center", gap: 10 }}>
                <GlobalSearchPill title={manifest.data?.title ?? "Layer"} />
                <SyncStatusChip tint={colors.onDark} />
                <AlertBell />
              </View>
            ),
          }}
        />
        <Stack.Screen name="List" component={LayerListScreen} />
        <Stack.Screen name="Detail" component={LayerDetailScreen} options={{ title: "" }} />
        <Stack.Screen name="Form" component={LayerFormScreen} />
        <Stack.Screen name="Batch" component={LayerBatchScreen} />
        <Stack.Screen name="Report" component={LayerReportScreen} />
        <Stack.Screen name="Page" component={LayerPageScreen} options={{ title: "" }} />
      </Stack.Navigator>
      {/* One bar for the whole module, so pushing a list or a form keeps it. */}
      <LayerTabBar />
    </View>
  );
}
