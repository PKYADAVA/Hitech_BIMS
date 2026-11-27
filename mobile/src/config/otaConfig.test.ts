/**
 * Over-the-air updates are only as safe as their configuration.
 *
 * Three things have to stay true or an update either never arrives or reaches a build it cannot run on:
 *
 *   - the update URL names this app's own EAS project (a copy-pasted id would pull another app's code)
 *   - the runtime version is tied to the app version, so an update only reaches builds with the same
 *     native code (JavaScript that calls a native module an older APK lacks would crash on launch)
 *   - the build asks the production channel, since a local Gradle build gets no channel from eas.json
 */
import fs from "fs";
import path from "path";

const root = path.resolve(__dirname, "..", "..");
const app = JSON.parse(fs.readFileSync(path.join(root, "app.json"), "utf8")).expo;

describe("over-the-air updates", () => {
  it("point at this app's own EAS project", () => {
    expect(app.extra.eas.projectId).toMatch(/^[0-9a-f-]{36}$/);
    expect(app.updates.url).toBe(`https://u.expo.dev/${app.extra.eas.projectId}`);
  });

  it("only reach builds with the same native code", () => {
    expect(app.runtimeVersion).toEqual({ policy: "appVersion" });
  });

  it("ask the production channel", () => {
    expect(app.updates.requestHeaders["expo-channel-name"]).toBe("production");
  });

  it("are checked at launch and applied on the next start, not by blocking the splash", () => {
    expect(app.updates.enabled).toBe(true);
    expect(app.updates.checkAutomatically).toBe("ON_LOAD");
    expect(app.updates.fallbackToCacheTimeout).toBe(0);
  });

  it("have the prompt mounted at the app root", () => {
    const entry = fs.readFileSync(path.join(root, "App.tsx"), "utf8");
    expect(entry).toContain("<OtaGate />");
  });
});
