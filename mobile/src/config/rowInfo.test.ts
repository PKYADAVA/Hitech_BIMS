import { computeRowInfo, RowInfoSpec } from "./rowInfo";

const header = { date: "2026-12-10", loc_type: "warehouse", loc_id: "3" };
const lookups = { unit: async (item: string) => (item === "1" ? "Kg" : "Nos") };

const spec = (calls: string[]): RowInfoSpec => ({
  unit: true,
  stock: {
    at: (h) => (h.loc_id ? { type: h.loc_type, id: h.loc_id } : null),
    opening: async (_t, _i, item) => { calls.push(item); return item === "1" ? "100" : "50"; },
    effect: (r) => (r.kind === "Less" ? -1 : 1) * (Number(r.quantity) || 0),
  },
});

describe("computeRowInfo", () => {
  it("shows the item's unit", async () => {
    const out = await computeRowInfo(spec([]), header, [{ item: "1" }, { item: "2" }], lookups, new Map());
    expect(out.map((o) => o.uom_label)).toEqual(["Kg", "Nos"]);
  });

  it("carries the running stock down lines of the same item", async () => {
    const rows = [
      { item: "1", kind: "Less", quantity: "10" },
      { item: "1", kind: "Add", quantity: "5" },
      { item: "2", kind: "Less", quantity: "20" },
    ];
    const out = await computeRowInfo(spec([]), header, rows, lookups, new Map());
    expect(out.map((o) => o.stock_label)).toEqual(["90.00", "95.00", "30.00"]);
  });

  it("asks the server once per item, then not at all for a changed quantity", async () => {
    const calls: string[] = [];
    const cache = new Map<string, string>();
    const rows = [{ item: "1", kind: "Less", quantity: "10" }, { item: "1", kind: "Less", quantity: "1" }];
    await computeRowInfo(spec(calls), header, rows, lookups, cache);
    await computeRowInfo(spec(calls), header, [{ ...rows[0], quantity: "20" }, rows[1]], lookups, cache);
    expect(calls).toEqual(["1"]);
  });

  it("leaves Stock empty with no item, no location or no date", async () => {
    const s = spec([]);
    expect((await computeRowInfo(s, header, [{ item: "" }], lookups, new Map()))[0].stock_label).toBe("");
    expect((await computeRowInfo(s, { ...header, loc_id: "" }, [{ item: "1" }], lookups, new Map()))[0].stock_label).toBe("");
    expect((await computeRowInfo(s, { ...header, date: "" }, [{ item: "1" }], lookups, new Map()))[0].stock_label).toBe("");
  });

  it("shows nothing rather than a wrong figure when a lookup fails, and tries again later", async () => {
    let fail = true;
    const s: RowInfoSpec = { stock: {
      at: () => ({ type: "warehouse", id: "3" }),
      opening: async () => { if (fail) throw new Error("offline"); return "40"; },
      effect: () => 0,
    } };
    const cache = new Map<string, string>();
    expect((await computeRowInfo(s, header, [{ item: "1" }], lookups, cache))[0].stock_label).toBe("");
    fail = false;
    expect((await computeRowInfo(s, header, [{ item: "1" }], lookups, cache))[0].stock_label).toBe("40.00");
  });
});

import { DOCUMENTS } from "./documents";

describe("the inventory grids' Unit and Stock boxes", () => {
  const names = (key: string) => DOCUMENTS[key].itemFields.map((f) => f.name);

  it("follow the web grid: Unit after Item on adjustments, issues and receives", () => {
    for (const key of ["inventory-adjustments", "inventory-stock-issues", "inventory-stock-receives"]) {
      expect(names(key).slice(0, 2)).toEqual(["item", "uom_label"]);
      expect(DOCUMENTS[key].rowInfo?.unit).toBe(true);
    }
  });

  it("put Stock last on adjustments and medicine transfers", () => {
    for (const key of ["inventory-adjustments", "inventory-medicine-transfers"]) {
      expect(names(key).slice(-1)).toEqual(["stock_label"]);
      expect(DOCUMENTS[key].rowInfo?.stock).toBeDefined();
    }
  });

  it("never send the read-only boxes to the server", () => {
    const body = JSON.stringify(DOCUMENTS["inventory-adjustments"].build(
      { date: "2026-12-10", loc_type: "warehouse", loc_id: "3" },
      [{ item: "1", adjustment_type: "Deduct", quantity: "2", rate: "5", uom_label: "Kg", stock_label: "9.00" }],
    ));
    expect(body).not.toContain("uom_label");
    expect(body).not.toContain("stock_label");
  });

  it("send Deduct, the value the server stores, and count it as stock going out", () => {
    const doc = DOCUMENTS["inventory-adjustments"];
    const body = doc.build(
      { date: "2026-12-10", loc_type: "warehouse", loc_id: "3" },
      [{ item: "1", adjustment_type: "Deduct", quantity: "2", rate: "5" }],
    ) as { items: { adjustment_type: string }[] };
    expect(body.items[0].adjustment_type).toBe("Deduct");
    const toggle = doc.itemFields.find((f) => f.name === "adjustment_type");
    expect(toggle?.options?.map((o) => o.value)).toEqual(["Add", "Deduct"]);
    expect(doc.rowInfo?.stock?.effect({ adjustment_type: "Deduct", quantity: "2" })).toBe(-2);
    expect(doc.rowInfo?.stock?.effect({ adjustment_type: "Add", quantity: "2" })).toBe(2);
  });
});
