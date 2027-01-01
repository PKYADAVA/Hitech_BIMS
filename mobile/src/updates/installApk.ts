/**
 * Downloads a new APK inside the app and hands it to Android's installer, so a
 * member of staff does not have to go through a browser and a downloads folder.
 *
 * Android always shows its own Install screen and, the first time, sends the
 * person to a settings page to allow this app to install apps. That cannot be
 * skipped and is not tried here.
 *
 * Only builds that declare the install permission can do this (build 14 up).
 * Older installs, which an over-the-air update can still reach, report false
 * from canInstallInApp and the caller opens the link in the browser as before.
 */
import { isRunningInExpoGo } from "expo";
import { Platform } from "react-native";

/** The first Android build number whose manifest has REQUEST_INSTALL_PACKAGES. */
export const INSTALL_FROM_BUILD = 14;

/** A real APK is many megabytes; anything tiny is an error page saved as a file. */
const MIN_APK_BYTES = 1_000_000;

const APK_TYPE = "application/vnd.android.package-archive";
const FLAG_GRANT_READ_URI_PERMISSION = 1;

/** Whether this installed build can hand an APK to the installer itself. */
export async function canInstallInApp(): Promise<boolean> {
  if (Platform.OS !== "android" || isRunningInExpoGo()) return false;
  try {
    // Loaded only when asked, so an older install that lacks a module just says no.
    const Application = require("expo-application") as typeof import("expo-application");
    return Number(Application.nativeBuildVersion) >= INSTALL_FROM_BUILD;
  } catch {
    return false;
  }
}

/**
 * Downloads the file at url (progress 0..1 as it goes) and opens Android's
 * installer on it. Throws if anything fails, so the caller can fall back to the
 * browser.
 */
export async function downloadAndInstall(
  url: string,
  onProgress: (fraction: number) => void,
): Promise<void> {
  const FileSystem = require("expo-file-system/legacy") as typeof import("expo-file-system/legacy");
  const IntentLauncher = require("expo-intent-launcher") as typeof import("expo-intent-launcher");

  const dir = FileSystem.cacheDirectory;
  if (!dir) throw new Error("no_cache_directory");
  const target = `${dir}bims-update.apk`;
  await FileSystem.deleteAsync(target, { idempotent: true });

  const download = FileSystem.createDownloadResumable(url, target, {}, (p) => {
    if (p.totalBytesExpectedToWrite > 0) {
      onProgress(Math.min(1, p.totalBytesWritten / p.totalBytesExpectedToWrite));
    }
  });
  const result = await download.downloadAsync();
  if (!result || result.status !== 200) throw new Error("download_failed");

  const info = await FileSystem.getInfoAsync(target);
  if (!info.exists || (info.size ?? 0) < MIN_APK_BYTES) {
    await FileSystem.deleteAsync(target, { idempotent: true });
    throw new Error("not_an_apk");
  }

  onProgress(1);
  const data = await FileSystem.getContentUriAsync(target);
  await IntentLauncher.startActivityAsync("android.intent.action.VIEW", {
    data,
    type: APK_TYPE,
    flags: FLAG_GRANT_READ_URI_PERMISSION,
  });
}
