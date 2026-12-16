/**
 * An over-the-air update also reaches apps installed before the camera, battery
 * and background-task parts were built in. Loading one of those parts there
 * stops the app as it starts, so the whole app must load without them.
 */
jest.mock("expo", () => ({
  ...jest.requireActual("expo"),
  requireOptionalNativeModule: () => null,
}));
jest.mock("expo-camera", () => {
  throw new Error("Cannot find native module 'ExpoCamera'");
});
jest.mock("expo-battery", () => {
  throw new Error("Cannot find native module 'ExpoBattery'");
});
jest.mock("expo-task-manager", () => {
  throw new Error("Cannot find native module 'ExpoTaskManager'");
});

// In every install; the test runner simply has no native side for it.
jest.mock("react-native-webview", () => ({ WebView: () => null }));

describe("on an older install", () => {
  it("loads the whole app", () => {
    expect(() => require("../../App")).not.toThrow();
  });
});
