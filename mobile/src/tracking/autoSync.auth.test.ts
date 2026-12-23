/**
 * Automatic sync with an expired sign-in: the app's usual renewal carries it
 * through. The real HTTP client, against a pretend server.
 */
import AsyncStorage from "@react-native-async-storage/async-storage";
import axios, { AxiosError, InternalAxiosRequestConfig } from "axios";

import { tokenStore } from "@/api/tokenStore";

import { runAutoSync } from "./autoSync";
import { addToQueue, waitingFor } from "./queue";
import { sendRoute } from "./routeRecording";

jest.unmock("@/api/client");
jest.mock("@/monitoring", () => ({ reportApiFailure: jest.fn(), reportSlowRequest: jest.fn() }));
jest.mock("./native", () => ({
  ROUTE_TASK: "route", TRACKING_SUPPORTED: true, taskManager: () => ({ defineTask: () => {} }),
}));
jest.mock("@/ui/confirm", () => ({ confirm: jest.fn(), notify: jest.fn() }));

const { http } = jest.requireActual<typeof import("@/api/client")>("@/api/client");

const SINCE = new Date(Date.now() - 60 * 60 * 1000);
const asked: string[] = [];

const answered = (status: number, data: unknown, config: InternalAxiosRequestConfig) =>
  new AxiosError("failed", "ERR_BAD_RESPONSE", config, {}, { status, data, statusText: "", headers: {}, config });

beforeEach(async () => {
  jest.clearAllMocks();
  await AsyncStorage.clear();
  asked.length = 0;
  let access = "expired";
  jest.spyOn(tokenStore, "getAccess").mockImplementation(() => access);
  jest.spyOn(tokenStore, "getRefresh").mockReturnValue("refresh");
  jest.spyOn(tokenStore, "set").mockImplementation(async (next) => { access = next; });
  jest.spyOn(tokenStore, "clear").mockResolvedValue();
  http.defaults.adapter = async (config) => {
    if (config.headers.Authorization !== "Bearer new") {
      throw answered(401, { error: { code: "not_authenticated", message: "expired", fields: {} } }, config);
    }
    asked.push(`${config.method} ${config.url}`);
    const data = config.url === "/tracking/app-status"
      ? { track: true, since: SINCE.toISOString(), auto_sync: true, user: "7" }
      : { accepted: 1, duplicates: 0, rejected: { mock: 0, accuracy: 0, invalid: 0, outside_shift: 0 }, track: true };
    return { data: { success: true, data, error: null, meta: {} }, status: 200, statusText: "OK", headers: {}, config };
  };
  await AsyncStorage.setItem("bims.route.session",
    JSON.stringify({ user: "7", since: SINCE.getTime(), autoSync: true }));
  await addToQueue([{
    user: "7", recorded_at: new Date().toISOString(), latitude: 26.4, longitude: 82.5,
    accuracy_m: 9, speed_kmh: 0, battery_pct: 60, is_mock: false,
  }]);
});

it("renews the sign-in and then sends", async () => {
  const renew = jest.spyOn(axios, "post")
    .mockResolvedValue({ data: { data: { access: "new", refresh: "next" } } });
  await runAutoSync();
  expect(renew).toHaveBeenCalledTimes(1);
  expect(asked).toEqual(["get /tracking/app-status", "post /tracking/app-points"]);
  expect(await waitingFor("7")).toHaveLength(0);
});

it("keeps the points and the sign-in when the renewal gets no answer", async () => {
  jest.spyOn(axios, "post").mockRejectedValue(new AxiosError("Network Error", "ERR_NETWORK"));
  await runAutoSync();
  expect(asked).toEqual([]);
  expect(tokenStore.clear).not.toHaveBeenCalled();
  expect(await waitingFor("7")).toHaveLength(1);
});

it("renews the sign-in for the app's own send too", async () => {
  const renew = jest.spyOn(axios, "post")
    .mockResolvedValue({ data: { data: { access: "new", refresh: "next" } } });
  await sendRoute("7");
  expect(renew).toHaveBeenCalledTimes(1);
  expect(asked).toEqual(["post /tracking/app-points"]);
  expect(await waitingFor("7")).toHaveLength(0);
});

it("keeps the points of the app's own send when the renewal gets no answer", async () => {
  jest.spyOn(axios, "post").mockRejectedValue(new AxiosError("Network Error", "ERR_NETWORK"));
  await sendRoute("7");
  expect(tokenStore.clear).not.toHaveBeenCalled();
  expect(await waitingFor("7")).toHaveLength(1);
});

it("keeps the points when a sign-in page answers after the renewal", async () => {
  jest.spyOn(axios, "post").mockResolvedValue({ data: { data: { access: "new", refresh: "next" } } });
  const server = http.defaults.adapter as (config: InternalAxiosRequestConfig) => Promise<unknown>;
  http.defaults.adapter = async (config) => {
    await server(config); // refuses the expired sign-in first, as before
    return { data: "<html>Wi-Fi login</html>", status: 200, statusText: "OK", headers: {}, config };
  };
  await sendRoute("7");
  expect(await waitingFor("7")).toHaveLength(1);
});
