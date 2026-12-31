import { Platform } from "react-native";

import { canInstallInApp, downloadAndInstall, INSTALL_FROM_BUILD } from "./installApk";

const mockExpo = { isRunningInExpoGo: jest.fn(() => false) };
jest.mock("expo", () => ({ isRunningInExpoGo: () => mockExpo.isRunningInExpoGo() }));

const mockApp = { nativeBuildVersion: "14" as string | null };
jest.mock("expo-application", () => ({
  get nativeBuildVersion() {
    return mockApp.nativeBuildVersion;
  },
}));

const mockFs = {
  cacheDirectory: "file:///cache/" as string | null,
  deleteAsync: jest.fn(async () => undefined),
  getInfoAsync: jest.fn(async () => ({ exists: true, size: 30_000_000 }) as { exists: boolean; size?: number }),
  getContentUriAsync: jest.fn(async () => "content://app.fileprovider/cache/bims-update.apk"),
  status: 200,
  progress: undefined as undefined | { totalBytesWritten: number; totalBytesExpectedToWrite: number },
  createDownloadResumable: jest.fn(),
};
mockFs.createDownloadResumable.mockImplementation(
  (_url: string, _to: string, _opts: unknown, cb: (p: object) => void) => ({
    downloadAsync: async () => {
      if (mockFs.progress) cb(mockFs.progress);
      return { status: mockFs.status };
    },
  }),
);
jest.mock("expo-file-system/legacy", () => ({
  get cacheDirectory() {
    return mockFs.cacheDirectory;
  },
  deleteAsync: (...a: unknown[]) => (mockFs.deleteAsync as jest.Mock)(...a),
  getInfoAsync: (...a: unknown[]) => (mockFs.getInfoAsync as jest.Mock)(...a),
  getContentUriAsync: (...a: unknown[]) => (mockFs.getContentUriAsync as jest.Mock)(...a),
  createDownloadResumable: (...a: unknown[]) => mockFs.createDownloadResumable(...a),
}));

const mockLauncher = { startActivityAsync: jest.fn(async () => ({ resultCode: 0 })) };
jest.mock("expo-intent-launcher", () => ({
  startActivityAsync: (...a: unknown[]) => (mockLauncher.startActivityAsync as jest.Mock)(...a),
}));

beforeEach(() => {
  jest.clearAllMocks();
  (Platform as { OS: string }).OS = "android";
  mockExpo.isRunningInExpoGo.mockReturnValue(false);
  mockApp.nativeBuildVersion = String(INSTALL_FROM_BUILD);
  mockFs.cacheDirectory = "file:///cache/";
  mockFs.status = 200;
  mockFs.progress = undefined;
  mockFs.getInfoAsync.mockResolvedValue({ exists: true, size: 30_000_000 });
});

describe("canInstallInApp", () => {
  it("is true on a real Android build that has the install permission", async () => {
    expect(await canInstallInApp()).toBe(true);
  });

  it("is false on an older build, whatever an over-the-air update brings", async () => {
    mockApp.nativeBuildVersion = "13";
    expect(await canInstallInApp()).toBe(false);
  });

  it("is false in Expo Go, on iOS and when the build number is unreadable", async () => {
    mockExpo.isRunningInExpoGo.mockReturnValue(true);
    expect(await canInstallInApp()).toBe(false);
    mockExpo.isRunningInExpoGo.mockReturnValue(false);
    (Platform as { OS: string }).OS = "ios";
    expect(await canInstallInApp()).toBe(false);
    (Platform as { OS: string }).OS = "android";
    mockApp.nativeBuildVersion = null;
    expect(await canInstallInApp()).toBe(false);
  });
});

describe("downloadAndInstall", () => {
  it("downloads to the cache, reports progress and opens the installer on the file", async () => {
    mockFs.progress = { totalBytesWritten: 15_000_000, totalBytesExpectedToWrite: 30_000_000 };
    const seen: number[] = [];
    await downloadAndInstall("https://example.test/app.apk", (f) => seen.push(f));

    expect(mockFs.createDownloadResumable.mock.calls[0][0]).toBe("https://example.test/app.apk");
    expect(mockFs.createDownloadResumable.mock.calls[0][1]).toBe("file:///cache/bims-update.apk");
    expect(seen).toEqual([0.5, 1]);
    expect(mockLauncher.startActivityAsync).toHaveBeenCalledWith("android.intent.action.VIEW", {
      data: "content://app.fileprovider/cache/bims-update.apk",
      type: "application/vnd.android.package-archive",
      flags: 1,
    });
  });

  it("does not open the installer when the server did not answer 200", async () => {
    mockFs.status = 404;
    await expect(downloadAndInstall("https://example.test/app.apk", () => {})).rejects.toThrow(
      "download_failed",
    );
    expect(mockLauncher.startActivityAsync).not.toHaveBeenCalled();
  });

  it("rejects a tiny file (an error page saved as an APK) and removes it", async () => {
    mockFs.getInfoAsync.mockResolvedValue({ exists: true, size: 2_000 });
    await expect(downloadAndInstall("https://example.test/app.apk", () => {})).rejects.toThrow(
      "not_an_apk",
    );
    expect(mockLauncher.startActivityAsync).not.toHaveBeenCalled();
    expect(mockFs.deleteAsync).toHaveBeenLastCalledWith("file:///cache/bims-update.apk", {
      idempotent: true,
    });
  });

  it("fails cleanly when the phone has no cache folder", async () => {
    mockFs.cacheDirectory = null;
    await expect(downloadAndInstall("https://example.test/app.apk", () => {})).rejects.toThrow(
      "no_cache_directory",
    );
  });
});
