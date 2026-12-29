/**
 * What the Stock Transfer row fills in for itself.
 *
 * The form declared a UOM box and an Available Stock box and never filled
 * either: both sat on their "auto" placeholder however the row was completed,
 * so the one figure that decides whether a transfer can be made — what is
 * actually at the source — was never on screen. Medicine Transfer has had this
 * since it was written; Stock Transfer simply never got it.
 */
jest.mock("@/api/lookups", () => ({
  stockTransferItem: jest.fn(),
  stockTransferStock: jest.fn(),
  stockTransferFarmNeed: jest.fn(),
  farmBatches: jest.fn(),
}));

import { stockTransferFarmNeed, stockTransferItem, stockTransferStock } from "@/api/lookups";
import { DOCUMENTS } from "@/config/documents";

const doc = DOCUMENTS["inventory-stock-transfers"];
const item = stockTransferItem as jest.Mock;
const stock = stockTransferStock as jest.Mock;
const farmNeed = stockTransferFarmNeed as jest.Mock;

/**
 * A row as the screen actually holds one.
 *
 * Deliberately carries no date: this form keeps one Date in its header, and an
 * earlier version of this test put it on the row instead. That fixture passed
 * against a `derive` that read `row.date`, which on the real screen is always
 * undefined — so the stock was never fetched and the box kept its placeholder,
 * with a green test beside it.
 */
const ROW = { item: "14", from_type: "warehouse", from_id: "1" };
const HEADER = { date: "2026-08-01" };

beforeEach(() => {
  jest.clearAllMocks();
  item.mockResolvedValue({ unit: "Bag", rate: "42.00", price_missing: false, message: "" });
  stock.mockResolvedValue("1122.39");
});

describe("stock transfer row", () => {
  it("fills the unit and the stock at the source", async () => {
    const out = await doc.derive!.run(ROW, HEADER);
    expect(out.uom_label).toBe("Bag");
    expect(out.stock_label).toBe("1122.39");
  });

  it("asks the source for its own kind of location", async () => {
    // A transfer can start at a farm as well as a warehouse. Assuming a
    // warehouse would read the balance of whichever warehouse shares that id.
    await doc.derive!.run({ ...ROW, from_type: "farm", from_id: "1" }, HEADER);
    expect(stock).toHaveBeenCalledWith("farm", "1", "14", "2026-08-01");
  });

  it("re-runs when the item, the source or the date moves", () => {
    // The date earns its place: the rate is the price effective on it and the
    // stock is the balance as of it, so a row whose date moved and whose
    // figures did not is showing another day's numbers.
    expect(doc.derive!.on).toEqual(
      expect.arrayContaining(["item", "from_type", "from_id", "date"]));
  });

  it("prefers the row's own date, and still reads a header that has one", async () => {
    // This form keeps a date per row now, as the web grid does. The header
    // fallback stays for the documents that share one.
    await doc.derive!.run({ ...ROW, date: "2026-09-09" }, HEADER);
    expect(stock).toHaveBeenCalledWith("warehouse", "1", "14", "2026-09-09");
    await doc.derive!.run(ROW, HEADER);
    expect(stock).toHaveBeenCalledWith("warehouse", "1", "14", "2026-08-01");
  });

  it("waits for a date rather than asking for a balance without one", async () => {
    const out = await doc.derive!.run(ROW, {});
    expect(out.stock_label).toBeUndefined();
    expect(stock).not.toHaveBeenCalled();
  });

  it("offers the price master rate for the row's date, every time", async () => {
    // It used to withhold the rate whenever the box already held one, which
    // read as "leave a typed rate alone" but also froze the rate at whatever
    // date the row first had. Whose value is in the box is not something this
    // can see; applyDerived can, and decides. See derived.test.ts.
    expect((await doc.derive!.run(ROW, HEADER)).rate).toBe("42.00");
    expect((await doc.derive!.run({ ...ROW, rate: "50" }, HEADER)).rate).toBe("42.00");
  });

  it("offers an empty rate when the date has no price", async () => {
    item.mockResolvedValue({ unit: "Bag", rate: "", price_missing: true, message: "none" });
    expect((await doc.derive!.run(ROW, HEADER)).rate).toBe("");
  });

  it("says nothing rather than failing when a lookup is down", async () => {
    // Advisory: a missing price or an unreachable balance must not stop
    // someone recording a movement that has already happened.
    item.mockRejectedValue(new Error("offline"));
    stock.mockRejectedValue(new Error("offline"));
    await expect(doc.derive!.run(ROW, HEADER)).resolves.toEqual({});
  });

  it("does nothing at all until an item is chosen", async () => {
    expect(await doc.derive!.run({ ...ROW, item: "" }, HEADER)).toEqual({});
    expect(stock).not.toHaveBeenCalled();
  });

  it("holds off on the stock until the source is known", async () => {
    const out = await doc.derive!.run({ item: "14" }, HEADER);
    expect(out.uom_label).toBe("Bag");
    expect(out.stock_label).toBeUndefined();
    expect(stock).not.toHaveBeenCalled();
  });
});

describe("the batch box on a farm location", () => {
  it("asks for one farm's flocks, not the whole batch master", async () => {
    // It used to load the batch master, so a transfer to one farm listed every
    // other farm's batches beside its own — and picking one attached the
    // movement to a flock somewhere else entirely.
    const { farmBatches } = require("@/api/lookups");
    const fs = require("fs");
    const src = fs.readFileSync(
      require("path").join(__dirname, "..", "screens", "DocumentFormScreen.tsx"),
      "utf8");
    // One farm's, plus the saved record's batch when one is already set.
    expect(src).toContain('farmBatches(farmId, values[batchKey] ?? "")');
    expect(src).not.toContain("optionsPath: BATCH_OPTIONS_PATH");
    expect(typeof farmBatches).toBe("function");
  });
});

describe("stock transfer row — the farm-need note", () => {
  const TO_FARM = { item: "15", date: "2026-08-01", to_type: "farm", to_id: "7", to_batch: "3", quantity: "600" };
  const NEED = {
    margin_percent: "5.000",
    items: { "15": { name: "Finisher Feed", farm_to_feed: "1018.44", balance: "40", bag_kg: "50" } },
  };

  beforeEach(() => farmNeed.mockResolvedValue(NEED));

  it("follows the quantity, not just the item and the farm", () => {
    expect(doc.advise!.on).toEqual(expect.arrayContaining(["item", "date", "quantity", "to_type", "to_id", "to_batch"]));
    // And the lookups that cost a request each are not re-run by a quantity.
    expect(doc.derive!.on).not.toContain("quantity");
  });

  it("asks the farm's need for the row's batch and date, and ticks a load that fits", async () => {
    const out = await doc.advise!.run(TO_FARM, {});
    expect(farmNeed).toHaveBeenCalledWith("7", "2026-08-01", "3");
    expect(out.need_note).toBe("✔ Fits — the farm needs 978.44 kg more of Finisher Feed");
  });

  it("crosses a load past the room allowed", async () => {
    const out = await doc.advise!.run({ ...TO_FARM, quantity: "1200" }, {});
    expect(out.need_note.startsWith("✖ ")).toBe(true);
  });

  it("says nothing for a warehouse, a missing farm or a feed with no programme", async () => {
    expect((await doc.advise!.run({ ...TO_FARM, to_type: "warehouse" }, {})).need_note).toBe("");
    expect((await doc.advise!.run({ ...TO_FARM, to_id: "" }, {})).need_note).toBe("");
    expect((await doc.advise!.run({ ...TO_FARM, item: "99" }, {})).need_note).toBe("");
    expect(farmNeed).toHaveBeenCalledTimes(1);          // only the third one reached the server
  });

  it("uses the header date when the row has none, and clears the note when the lookup fails", async () => {
    await doc.advise!.run({ ...TO_FARM, date: "" }, { date: "2026-09-09" });
    expect(farmNeed).toHaveBeenCalledWith("7", "2026-09-09", "3");
    farmNeed.mockRejectedValueOnce(new Error("offline"));
    expect((await doc.advise!.run(TO_FARM, {})).need_note).toBe("");
  });

  it("has a Farm Need box in the row's item details", () => {
    const names = doc.itemSections!.flatMap((sec) => sec.fields.map((f) => f.name));
    expect(names).toContain("need_note");
  });
});
