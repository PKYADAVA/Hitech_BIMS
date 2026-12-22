import AsyncStorage from "@react-native-async-storage/async-storage";
import { defaultShouldDehydrateQuery } from "@tanstack/react-query";
import { createAsyncStoragePersister } from "@tanstack/query-async-storage-persister";
import { PersistQueryClientProvider } from "@tanstack/react-query-persist-client";
import { StatusBar } from "expo-status-bar";
import React, { useEffect, useRef } from "react";
import { SafeAreaProvider } from "react-native-safe-area-context";

import { LocationGate } from "@/components/LocationGate";
import { SelfieCamera } from "@/components/SelfieCamera";
import { LockGate } from "@/components/LockGate";
import { OfflineBar } from "@/components/OfflineBar";
import { OtaGate } from "@/components/OtaGate";
import { UpdateGate } from "@/components/UpdateGate";
import { initMonitoring, markStartupComplete } from "@/monitoring";
import { startOnlineWatch } from "@/net/online";
import { requestOnboardingPermissions } from "@/permissions/onboarding";
import { runSync } from "@/offline/engine";
import { saveOffline } from "@/offline/save";
import { insertEntry, listEntries, summarise } from "@/offline/queue";
import { writeThrough } from "@/net/writeThrough";
import { RootNavigator } from "@/navigation/RootNavigator";
import { startAutoSync } from "@/tracking/autoSync";
import { RouteRecorder } from "@/tracking/RouteRecorder";
import { registerForPush } from "@/push";
import { queryClient } from "@/query/queryClient";
import { useAuthStore } from "@/store/authStore";
import { usePermissionsStore } from "@/store/permissionsStore";
import { useSettingsStore } from "@/store/settingsStore";
import { ThemeProvider } from "@/theme";

// Persist the React Query cache to disk so lists/details show last-known data
// offline (read cache). Cursor/page feeds restore instantly on next launch.
const persister = createAsyncStoragePersister({ storage: AsyncStorage });

// Here, not in a screen: it must also be listening once the screens are gone,
// and when Android starts the app only to deliver a location.
startAutoSync();

/**
 * App root: hydrate persisted tokens + local settings once on mount, then render
 * the navigator inside the (persisted) Query + SafeArea providers, gated by the
 * optional biometric App Lock.
 */
export default function App() {
  const bootstrap = useAuthStore((s) => s.bootstrap);
  const hydrateSettings = useSettingsStore((s) => s.hydrate);
  const status = useAuthStore((s) => s.status);
  const loadPermissions = usePermissionsStore((s) => s.load);
  const resetPermissions = usePermissionsStore((s) => s.reset);

  useEffect(() => {
    initMonitoring();
    bootstrap();
    hydrateSettings();
  }, [bootstrap, hydrateSettings]);

  // How long the app took to get to a usable screen (signed in or at the
  // sign-in page), reported once per launch.
  const startupReported = useRef(false);
  useEffect(() => {
    if (!startupReported.current && (status === "signedIn" || status === "signedOut")) {
      startupReported.current = true;
      markStartupComplete();
    }
  }, [status]);

  // Tell React Query when the connection comes and goes. Without this it
  // assumes it is always online, so a request on a farm with no signal spins
  // and fails instead of falling back to the cache already on disk.
  useEffect(() => { startOnlineWatch(); }, []);

  // A handle on the write path for the browser test that pulls the network and
  // checks the save is neither lost nor made twice. Development builds only —
  // there is nothing here a release should hand to the page.
  useEffect(() => {
    if (!__DEV__) return;
    (globalThis as Record<string, unknown>).__bimsOffline = {
      writeThrough, runSync, listEntries, summarise, insertEntry, saveOffline,
    };
  }, []);

  // Once signed in: ask for the OS permissions the app uses anywhere (so
  // they're granted together up front rather than one at a time across a
  // supervisor's first week), register for push, and load this user's
  // module permissions. On sign-out: clear permissions so the next user
  // starts fresh.
  useEffect(() => {
    if (status === "signedIn") {
      requestOnboardingPermissions();
      registerForPush();
      loadPermissions();
    } else if (status === "signedOut") {
      resetPermissions();
    }
  }, [status, loadPermissions, resetPermissions]);

  return (
    <SafeAreaProvider>
      <ThemeProvider>
        <PersistQueryClientProvider
          client={queryClient}
          persistOptions={{
            persister,
            maxAge: 1000 * 60 * 60 * 24,
            dehydrateOptions: {
              shouldDehydrateQuery: (query) =>
                // Only what actually arrived. Supplying this option replaces
                // React Query's own rule, which keeps successes alone — so
                // every failed and half-finished query was being written to
                // disk as well, and rehydrated on the next launch as a
                // failure. A picker that had once failed came back failed,
                // in front of the good copy that a later fetch would have
                // put there.
                defaultShouldDehydrateQuery(query)
                // The version check is the one success that must not persist:
                // installing an update *over* an existing app (not
                // uninstall-first) keeps local storage, so a persisted
                // "force_update: true" answer would outlive the very
                // update that was supposed to clear it — and the blocking
                // modal it drives has no dismiss button, so a stale replay
                // of it is a lockout, not a stale screen.
                && query.queryKey[0] !== "app-version",
            },
          }}
        >
          <StatusBar style="light" />
          <LockGate>
            {/* Above the navigator, so it is on every screen: cached data
                looks exactly like live data, and that is worth saying. */}
            <OfflineBar />
            <UpdateGate />
            <OtaGate />
            <LocationGate />
            <RouteRecorder />
            <SelfieCamera />
            <RootNavigator />
          </LockGate>
        </PersistQueryClientProvider>
      </ThemeProvider>
    </SafeAreaProvider>
  );
}
