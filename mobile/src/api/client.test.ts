/**
 * The token refresh: a refresh that gets no answer must not end the session.
 */
import axios, { AxiosError, InternalAxiosRequestConfig } from "axios";

import { tokenStore } from "./tokenStore";

jest.unmock("@/api/client");
jest.mock("@/monitoring", () => ({ reportApiFailure: jest.fn(), reportSlowRequest: jest.fn() }));

const { http, setSessionExpiredHandler } = jest.requireActual<typeof import("./client")>("./client");

const expired = jest.fn();
const answered = (status: number, data: unknown, config = {} as InternalAxiosRequestConfig) =>
  new AxiosError("failed", "ERR_BAD_RESPONSE", config, {}, { status, data, statusText: "", headers: {}, config });

beforeEach(() => {
  jest.restoreAllMocks();
  expired.mockReset();
  setSessionExpiredHandler(expired);
  jest.spyOn(tokenStore, "getAccess").mockReturnValue("old");
  jest.spyOn(tokenStore, "getRefresh").mockReturnValue("refresh");
  jest.spyOn(tokenStore, "clear").mockResolvedValue();
  // Every request with the old token is turned away.
  http.defaults.adapter = async (config) => {
    throw answered(401, { error: { code: "not_authenticated", message: "expired", fields: {} } }, config);
  };
});

it.each([
  ["no signal", new AxiosError("Network Error", "ERR_NETWORK")],
  ["a timeout", new AxiosError("timeout", "ECONNABORTED")],
  ["a restarting server", answered(502, "<html>")],
  ["a server fault", answered(500, { error: { code: "server_error" } })],
  ["a bad request", answered(400, { error: { code: "validation_error" } })],
  ["a proxy's refusal", answered(403, "<html>")],
])("stays signed in through %s", async (_name, failure) => {
  jest.spyOn(axios, "post").mockRejectedValue(failure);
  await expect(http.get("/thing")).rejects.toMatchObject({ code: "network_error", status: undefined });
  expect(tokenStore.clear).not.toHaveBeenCalled();
  expect(expired).not.toHaveBeenCalled();
});

it.each([401, 403])("signs out when the server rejects the refresh with %i", async (status) => {
  jest.spyOn(axios, "post").mockRejectedValue(answered(status, { error: { code: "token_not_valid" } }));
  await expect(http.get("/thing")).rejects.toMatchObject({ status: 401 });
  expect(tokenStore.clear).toHaveBeenCalled();
  expect(expired).toHaveBeenCalled();
});

/** A server that accepts only the token a renewal hands out. */
function renewable() {
  let access = "old";
  jest.spyOn(tokenStore, "getAccess").mockImplementation(() => access);
  jest.spyOn(tokenStore, "set").mockImplementation(async (next) => { access = next; });
  http.defaults.adapter = async (config) => {
    if (config.headers.Authorization !== "Bearer new") throw answered(401, {}, config);
    return { data: "ok", status: 200, statusText: "OK", headers: {}, config };
  };
}
const renewal = { data: { data: { access: "new", refresh: "next" } } };

it("renews once for many requests that are refused together", async () => {
  renewable();
  const post = jest.spyOn(axios, "post").mockResolvedValue(renewal);
  const answers = await Promise.all([http.get("/a"), http.get("/b"), http.get("/c")]);
  expect(answers.map((a) => a.data)).toEqual(["ok", "ok", "ok"]);
  expect(post).toHaveBeenCalledTimes(1);
});

it("signs out once for many requests", async () => {
  jest.spyOn(axios, "post").mockRejectedValue(answered(401, { error: { code: "token_not_valid" } }));
  await Promise.allSettled([http.get("/a"), http.get("/b")]);
  expect(expired).toHaveBeenCalledTimes(1);
});

it("renews again after a try that got no answer", async () => {
  renewable();
  const post = jest.spyOn(axios, "post")
    .mockRejectedValueOnce(new AxiosError("Network Error", "ERR_NETWORK"))
    .mockResolvedValue(renewal);
  await expect(http.get("/a")).rejects.toMatchObject({ code: "network_error" });
  await expect(http.get("/a")).resolves.toMatchObject({ data: "ok" });
  expect(post).toHaveBeenCalledTimes(2);
});

it("does not keep tokens that arrive after sign-out", async () => {
  renewable();
  jest.spyOn(axios, "post").mockImplementation(async () => {
    jest.spyOn(tokenStore, "getRefresh").mockReturnValue(null);
    return renewal;
  });
  await expect(http.get("/a")).rejects.toBeDefined();
  expect(tokenStore.set).not.toHaveBeenCalled();
});
