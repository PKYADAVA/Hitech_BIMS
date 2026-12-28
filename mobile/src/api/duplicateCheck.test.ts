import { http } from "./client";
import { CHECK_TIMEOUT_MS, findDuplicates } from "./duplicateCheck";

jest.mock("./client", () => ({ http: { get: jest.fn() } }));
const get = http.get as jest.Mock;

beforeEach(() => get.mockReset());

describe("findDuplicates", () => {
  it("asks the phone address for the website's key and leaves blank fields out", async () => {
    get.mockResolvedValue({ data: { data: { matches: [{ id: 3, date: "28-12-2026", text: "SALE-3", number: false }] } } });
    const found = await findDuplicates({
      key: "bird_sale", exclude: 9,
      params: { date: "2026-12-28", farm: 4, batch: "", customer: null, net_weight: undefined, doc_no: "  " },
    });
    expect(found).toHaveLength(1);
    expect(get).toHaveBeenCalledWith("/duplicate-check/bird_sale", {
      params: { date: "2026-12-28", farm: "4", exclude: "9" }, timeout: CHECK_TIMEOUT_MS,
    });
  });

  it("reads any failure as nothing found, so a phone with no signal can still save", async () => {
    get.mockRejectedValue(new Error("Network Error"));
    expect(await findDuplicates({ key: "bird_sale", params: { farm: "4" } })).toEqual([]);
  });

  it("reads an answer of the wrong shape as nothing found", async () => {
    get.mockResolvedValue({ data: { data: {} } });
    expect(await findDuplicates({ key: "bird_sale", params: {} })).toEqual([]);
    get.mockResolvedValue({ data: null });
    expect(await findDuplicates({ key: "bird_sale", params: {} })).toEqual([]);
  });

  it("does not wait long for an answer", () => {
    expect(CHECK_TIMEOUT_MS).toBeLessThanOrEqual(5000);
  });
});
