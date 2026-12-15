/**
 * Starting the app: only the server turning the session down signs you out.
 */
import AsyncStorage from "@react-native-async-storage/async-storage";

import { fetchMe } from "@/api/auth";
import { saveUser, savedUser } from "@/api/session";
import { tokenStore } from "@/api/tokenStore";
import { ApiError } from "@/api/types";
import { clearCachedData } from "@/query/cache";
import { stopRouteRecording } from "@/tracking/routeRecording";

import { useAuthStore } from "./authStore";

let mockExpire: () => void = () => {};
jest.mock("@/api/client", () => ({
  http: { get: jest.fn(), post: jest.fn() },
  requestLogin: jest.fn(),
  setSessionExpiredHandler: (fn: () => void) => { mockExpire = fn; },
}));
jest.mock("@/api/auth", () => ({ fetchMe: jest.fn(), logout: jest.fn(async () => {}) }));
jest.mock("@/push", () => ({
  registerForPush: jest.fn(async () => null),
  savedPushToken: jest.fn(async () => null),
}));
jest.mock("@/offline/queue", () => ({ setQueueUser: jest.fn() }));
jest.mock("@/query/cache", () => ({ clearCachedData: jest.fn(async () => {}) }));
jest.mock("@/tracking/routeRecording", () => ({ stopRouteRecording: jest.fn(async () => {}) }));

const me = fetchMe as jest.Mock;
const user = { id: 5, username: "worker" } as never;
const error = (code: string, status?: number) => new ApiError({ code, message: code, fields: {} }, status);
const state = () => useAuthStore.getState();

beforeEach(async () => {
  await AsyncStorage.clear();
  jest.clearAllMocks();
  useAuthStore.setState({ status: "loading", user: null, error: null });
  jest.spyOn(tokenStore, "hydrate").mockResolvedValue();
  jest.spyOn(tokenStore, "getAccess").mockReturnValue("token");
  jest.spyOn(tokenStore, "clear").mockResolvedValue();
});

it("saves who is signed in", async () => {
  me.mockResolvedValue(user);
  await state().bootstrap();
  expect(state().status).toBe("signedIn");
  expect(await savedUser()).toEqual(user);
});

it.each([
  ["no signal", error("network_error")],
  ["a restarting server", error("network_error", 502)],
  ["a proxy's refusal", error("network_error", 403)],
  ["a server fault", error("server_error", 500)],
])("opens signed in through %s", async (_name, failure) => {
  await saveUser(user);
  me.mockRejectedValue(failure);
  await state().bootstrap();
  expect(state()).toMatchObject({ status: "signedIn", user });
  expect(tokenStore.clear).not.toHaveBeenCalled();
});

it("signs out when the server rejects the session", async () => {
  await saveUser(user);
  me.mockRejectedValue(error("not_authenticated", 401));
  await state().bootstrap();
  expect(state().status).toBe("signedOut");
  expect(stopRouteRecording).toHaveBeenCalled();
  expect(tokenStore.clear).toHaveBeenCalled();
  expect(await savedUser()).toBeNull();
});

it("keeps the tokens when there is no signal and nothing saved yet", async () => {
  me.mockRejectedValue(error("network_error"));
  await state().bootstrap();
  expect(state().status).toBe("signedOut");
  expect(tokenStore.clear).not.toHaveBeenCalled();
});

it("forgets the person on sign-out and on expiry", async () => {
  me.mockResolvedValue(user);
  await state().bootstrap();
  await state().logout();
  expect(await savedUser()).toBeNull();

  await state().bootstrap();
  (stopRouteRecording as jest.Mock).mockClear();
  (clearCachedData as jest.Mock).mockClear();
  mockExpire();
  expect(stopRouteRecording).toHaveBeenCalled();
  expect(clearCachedData).toHaveBeenCalled();
  expect(state().status).toBe("signedOut");
  expect(await savedUser()).toBeNull();
});
