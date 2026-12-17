import { http } from "@/api/client";

import { reportPhone } from "./phoneStatus";

let mockNet: object = { type: "cellular", details: { cellularGeneration: "4g" } };
let mockServices = true;
jest.mock("@react-native-community/netinfo", () => ({ fetch: async () => mockNet }));
jest.mock("expo-location", () => ({
  hasServicesEnabledAsync: async () => mockServices,
  getBackgroundPermissionsAsync: async () => ({ granted: false }),
}));
jest.mock("expo-application", () => ({ nativeApplicationVersion: "0.4.1" }));
jest.mock("./motion", () => ({ motionAllowed: async () => false }));
jest.mock("./native", () => ({
  batteryPercent: async () => 62,
  batteryRestricted: async () => {
    throw new Error("no module");
  },
}));

const post = http.post as jest.Mock;

beforeEach(() => post.mockReset().mockResolvedValue({}));

it("says what the phone answers, and leaves unknown what it cannot", async () => {
  await reportPhone(true);
  expect(post).toHaveBeenCalledWith("/tracking/app-status", {
    phone: {
      battery_pct: 62, network: "4g", location_on: true, location_always: false,
      motion_allowed: false, battery_restricted: null, app_version: "0.4.1",
    },
  });
});

it("reports from the background only every few minutes", async () => {
  await reportPhone(true);
  await reportPhone();
  expect(post).toHaveBeenCalledTimes(1);

  mockNet = { type: "wifi" };
  mockServices = false;
  await reportPhone(true);
  expect(post.mock.calls[1][1].phone).toMatchObject({ network: "wifi", location_on: false });
});
