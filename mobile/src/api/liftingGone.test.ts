import { onlineManager } from "@tanstack/react-query";

import { http } from "@/api/client";
import { getResource } from "@/api/resources";
import { ApiError } from "@/api/types";
import { deleteOnServer, isGoneOnServer, stillOnServer } from "./lifting";

jest.mock("@/api/resources", () => ({
  ...jest.requireActual("@/api/resources"), getResource: jest.fn(),
}));
jest.mock("@/api/client", () => ({ http: { delete: jest.fn() } }));

const notFound = () => new ApiError({ message: "Not found.", code: "not_found" } as never, 404);
const refused = () => new ApiError({ message: "Only draft or cancelled.", code: "invalid" } as never, 400);

beforeEach(() => {
  jest.clearAllMocks();
  jest.spyOn(onlineManager, "isOnline").mockReturnValue(true);
});

describe("a lifting deleted on the website", () => {
  it("recognises the server's not-found answers and nothing else", () => {
    expect(isGoneOnServer(notFound())).toBe(true);
    expect(isGoneOnServer(new ApiError({ message: "x", code: "x" } as never, 410))).toBe(true);
    expect(isGoneOnServer(refused())).toBe(false);
    expect(isGoneOnServer(new Error("Network Error"))).toBe(false);
  });

  it("deleting it from the phone succeeds, so the phone copy can then be removed", async () => {
    (http.delete as jest.Mock).mockRejectedValue(notFound());
    await expect(deleteOnServer(5)).resolves.toBeUndefined();
  });

  it("a real refusal is still reported", async () => {
    (http.delete as jest.Mock).mockRejectedValue(refused());
    await expect(deleteOnServer(5)).rejects.toThrow("Only draft or cancelled.");
  });

  it("with no signal, deleting says so and does not touch the server", async () => {
    jest.spyOn(onlineManager, "isOnline").mockReturnValue(false);
    await expect(deleteOnServer(5)).rejects.toThrow(/needs a signal/);
    expect(http.delete).not.toHaveBeenCalled();
  });
});

describe("stillOnServer", () => {
  it("is false only when the server says it is not there", async () => {
    (getResource as jest.Mock).mockRejectedValue(notFound());
    expect(await stillOnServer(5)).toBe(false);
  });

  it("is true when the server has it", async () => {
    (getResource as jest.Mock).mockResolvedValue({ id: 5 });
    expect(await stillOnServer(5)).toBe(true);
  });

  it("is true on any other trouble, so a bad connection never costs a phone copy", async () => {
    (getResource as jest.Mock).mockRejectedValue(new Error("Network Error"));
    expect(await stillOnServer(5)).toBe(true);
    (getResource as jest.Mock).mockRejectedValue(new ApiError({ message: "x", code: "x" } as never, 500));
    expect(await stillOnServer(5)).toBe(true);
  });

  it("is true with no signal, without asking", async () => {
    jest.spyOn(onlineManager, "isOnline").mockReturnValue(false);
    expect(await stillOnServer(5)).toBe(true);
    expect(getResource).not.toHaveBeenCalled();
  });
});
