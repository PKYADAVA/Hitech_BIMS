import {
  chickReceiptCard, chickSaleCard, deliveryChallanCard, eggGradingCard, eggPurchaseCard,
  hatchEntryCard, traySettingCard,
} from "./hatcheryCards";

const CARDS = [
  eggPurchaseCard, eggGradingCard, traySettingCard, hatchEntryCard,
  deliveryChallanCard, chickSaleCard, chickReceiptCard,
];

const labels = (card: { fields?: { label: string }[] }) => (card.fields ?? []).map((f) => f.label);

describe("hatchery register cards", () => {
  it("shows nothing that was not filled in", () => {
    for (const build of CARDS) {
      const card = build({ id: 5 });
      expect(card.title).toMatch(/#5$/);
      expect(card.fields).toEqual([]);
      expect(card.trailing).toBeUndefined();
      expect(card.pictures).toEqual([]);
    }
  });

  it("carries the web's headings and the pictures", () => {
    const card = chickSaleCard({
      id: 1, bill_no: "CS-1", date: "2026-12-01", final_amount: "900.00",
      customer_label: "Metro", balance: "10.00 Dr", dc_no: "DC-1", item_names: "CHK",
      total_sale_qty: "100", total_net_qty: "98", total_free_qty: "2", avg_amount: "9.00",
      warehouse_label: "Main", remarks: "kept for View",
      files: [{ url: "/media/a.jpg" }, {}],
    });
    expect(card.trailing?.caption).toBe("Amount");
    expect(labels(card)).toEqual(["Customer", "Balance", "DC No", "Item", "Sale Qty",
      "Billed Qty", "Free Qty", "Price", "Farm/Warehouse"]);
    expect(card.pictures).toEqual([{ url: "/media/a.jpg", label: "Attachment" }]);
  });

  it("leaves the hatch entry's remarks to View", () => {
    expect(labels(hatchEntryCard({ id: 3, remarks: "kept for View" }))).toEqual([]);
  });

  it("dates a hatch entry by what the web shows", () => {
    expect(hatchEntryCard({ id: 2, hatch_date: null, shown_hatch_date: "2026-12-03" }).subtitle)
      .toBeTruthy();
  });
});
