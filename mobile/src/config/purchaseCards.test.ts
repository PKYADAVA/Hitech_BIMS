import {
  chicksPurchaseCard, generalPurchaseCard, supplierNoteCard, supplierPaymentCard,
} from "./purchaseCards";

const labels = (card: { fields?: { label: string }[] }) => (card.fields ?? []).map((f) => f.label);

describe("purchase register cards", () => {
  it("shows nothing that was not filled in", () => {
    for (const build of [generalPurchaseCard, chicksPurchaseCard, supplierPaymentCard,
      supplierNoteCard]) {
      const card = build({ id: 7, quantity: "0", no_of_bags: "0" });
      expect(card.title).toMatch(/#7$/);
      expect(card.fields).toEqual([]);
      expect(card.trailing).toBeUndefined();
    }
  });

  it("carries the web's headings, with remarks left to View", () => {
    expect(labels(supplierNoteCard({
      id: 1, note_no: "DN-1", supplier_name: "Agro", against_bill: "B-1",
      account_name: "Purchases", sector_name: "Main", remarks: "kept for View", amount: "10",
    }))).toEqual(["Supplier", "Against Bill / DC No.", "Account", "Sector"]);
  });
});
