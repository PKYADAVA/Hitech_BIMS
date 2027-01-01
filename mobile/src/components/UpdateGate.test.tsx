/**
 * The update box. A build that can install by itself downloads inside the app and opens
 * Android's installer; every other case, and any failure, opens the download link in the
 * browser exactly as before.
 */
import { createElement } from "react";
import { Linking } from "react-native";

import { UpdateGate } from "./UpdateGate";

const mockVersion = {
  data: {
    latest_version_code: 14,
    latest_version: "0.4.2",
    download_url: "https://example.test/hitech-bims.apk",
    force_update: false,
    notes: "",
  },
};
jest.mock("@/api/appVersion", () => ({ useAppVersion: () => mockVersion }));
jest.mock("@/config", () => ({ APP_VERSION_CODE: 13 }));

const mockInstall = { can: jest.fn(), run: jest.fn() };
jest.mock("@/updates/installApk", () => ({
  canInstallInApp: () => mockInstall.can(),
  downloadAndInstall: (...a: unknown[]) => mockInstall.run(...a),
}));

const { act, create } = require("react-test-renderer") as {
  act: (fn: () => Promise<void> | void) => Promise<void>;
  create: (el: unknown) => {
    root: { findAll: (p: (n: { props: Record<string, unknown> }) => boolean) => { props: Record<string, unknown> }[] };
    toJSON: () => unknown;
  };
};

async function tapUpdateNow() {
  let tree!: ReturnType<typeof create>;
  await act(async () => {
    tree = create(createElement(UpdateGate));
  });
  const button = tree.root.findAll(
    (n) => n.props.accessibilityRole === "button" && typeof n.props.onPress === "function",
  )[0];
  await act(async () => {
    await (button.props.onPress as () => Promise<void>)();
  });
  return tree;
}

// The first render compiles the theme and icons, which can pass the 5 s default on a cold start.
jest.setTimeout(30000);

let openURL: jest.SpyInstance;
beforeEach(() => {
  jest.clearAllMocks();
  openURL = jest.spyOn(Linking, "openURL").mockResolvedValue(true);
});

describe("Update Now", () => {
  it("downloads and installs inside the app on a build that can, and does not open the browser", async () => {
    mockInstall.can.mockResolvedValue(true);
    mockInstall.run.mockResolvedValue(undefined);
    await tapUpdateNow();
    expect(mockInstall.run).toHaveBeenCalledWith(
      "https://example.test/hitech-bims.apk",
      expect.any(Function),
    );
    expect(openURL).not.toHaveBeenCalled();
  });

  it("shows a percentage once the size is known, and plain Downloading before that", async () => {
    mockInstall.can.mockResolvedValue(true);
    let report!: (f: number) => void;
    let finish!: () => void;
    mockInstall.run.mockImplementation(
      (_url: string, cb: (f: number) => void) =>
        new Promise<void>((resolve) => {
          report = cb;
          finish = resolve;
        }),
    );
    let tree!: ReturnType<typeof create>;
    await act(async () => {
      tree = create(createElement(UpdateGate));
    });
    const press = () =>
      tree.root.findAll(
        (n) => n.props.accessibilityRole === "button" && typeof n.props.onPress === "function",
      )[0].props.onPress as () => Promise<void>;
    let pending!: Promise<void>;
    await act(async () => {
      pending = press()();
    });
    const text = () => JSON.stringify(tree.toJSON());
    expect(text()).toContain("Downloading…");
    expect(text()).not.toMatch(/Downloading… \d+%/);
    expect(text()).not.toContain("Later");
    await act(async () => report(0.45));
    expect(text()).toContain("45%");
    await act(async () => {
      finish();
      await pending;
    });
    expect(text()).toContain("Update Now");
  });

  it("opens the browser link on a build that cannot install by itself", async () => {
    mockInstall.can.mockResolvedValue(false);
    await tapUpdateNow();
    expect(mockInstall.run).not.toHaveBeenCalled();
    expect(openURL).toHaveBeenCalledWith("https://example.test/hitech-bims.apk");
  });

  it("falls back to the browser link when the download or install fails", async () => {
    mockInstall.can.mockResolvedValue(true);
    mockInstall.run.mockRejectedValue(new Error("download_failed"));
    await tapUpdateNow();
    expect(openURL).toHaveBeenCalledWith("https://example.test/hitech-bims.apk");
  });
});
