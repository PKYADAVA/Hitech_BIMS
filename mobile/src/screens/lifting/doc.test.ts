import { onlineManager } from "@tanstack/react-query";

import { fetchChallanSheet } from "@/api/lifting";
import { newDraft, patchDraft } from "@/domain/liftingDraft";
import { ApiError } from "@/api/types";
import { challanSheet } from "./doc";

jest.mock("@/api/client", () => ({ http: {} }));
jest.mock("@/api/lifting", () => ({
  ...jest.requireActual("@/api/lifting"), fetchChallanSheet: jest.fn(),
}));

const SERVER_PAGE = "<html>the server's own sheet</html>";
const now = "2026-12-20T10:00:00Z";
const synced = (over = {}) => {
  const d = patchDraft(newDraft("u-1", "2026-12-20", now), { serverId: 7, status: "posted", ...over }, now);
  return d;
};

beforeEach(() => {
  jest.clearAllMocks();
  jest.spyOn(onlineManager, "isOnline").mockReturnValue(true);
  (fetchChallanSheet as jest.Mock).mockResolvedValue(SERVER_PAGE);
});

describe("the sheet printed from the phone", () => {
  it("is the server's own page when the server holds the challan and the phone is online", async () => {
    expect(await challanSheet(synced(), null, 7)).toBe(SERVER_PAGE);
    expect(fetchChallanSheet).toHaveBeenCalledWith(7);
  });

  it("needs no phone copy for a challan only the server holds", async () => {
    expect(await challanSheet(null, { id: 9 } as never)).toBe(SERVER_PAGE);
    expect(fetchChallanSheet).toHaveBeenCalledWith(9);
  });

  it("is drawn on the phone when there is no signal", async () => {
    jest.spyOn(onlineManager, "isOnline").mockReturnValue(false);
    const html = await challanSheet(synced(), null, 7);
    expect(html).toContain("Ready Bird Delivery Challan");
    expect(fetchChallanSheet).not.toHaveBeenCalled();
  });

  it("is drawn on the phone when the server cannot be reached", async () => {
    (fetchChallanSheet as jest.Mock).mockRejectedValue(new Error("Network Error"));
    expect(await challanSheet(synced(), null, 7)).toContain("Ready Bird Delivery Challan");
  });

  it("is drawn on the phone when it holds work the server has not been given", async () => {
    const ahead = synced({ queued: true });
    const html = await challanSheet(ahead, null, 7);
    expect(html).toContain("Ready Bird Delivery Challan");
    expect(fetchChallanSheet).not.toHaveBeenCalled();
  });

  it("is drawn on the phone for a lifting the server has never heard of", async () => {
    const local = patchDraft(newDraft("u-2", "2026-12-20", now), {}, now);
    expect(await challanSheet(local, null)).toContain("Ready Bird Delivery Challan");
    expect(fetchChallanSheet).not.toHaveBeenCalled();
  });

  it("reports a challan the website deleted instead of printing the phone's leftover", async () => {
    (fetchChallanSheet as jest.Mock).mockRejectedValue(new ApiError({ message: "Not found.", code: "not_found" } as never, 404));
    await expect(challanSheet(synced(), null, 7)).rejects.toBeInstanceOf(ApiError);
  });

  it("says so when there is nothing to print from", async () => {
    jest.spyOn(onlineManager, "isOnline").mockReturnValue(false);
    await expect(challanSheet(null, { id: 9 } as never)).rejects.toThrow(/no longer on this phone/);
  });
});
