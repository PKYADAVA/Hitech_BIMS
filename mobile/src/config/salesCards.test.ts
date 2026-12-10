import { customerNoteCard, salesInvoiceCard, salesReceiptCard } from "./salesCards";

const labels = (card: { fields?: { label: string }[] }) => (card.fields ?? []).map((f) => f.label);

describe("sales register cards", () => {
  it("shows nothing that was not filled in", () => {
    for (const build of [salesInvoiceCard, salesReceiptCard, customerNoteCard]) {
      const card = build({ id: 5 });
      expect(card.title).toMatch(/#5$/);
      expect(card.fields).toEqual([]);
      expect(card.trailing).toBeUndefined();
      expect(card.pictures).toEqual([]);
      expect(card.badge).toBeUndefined();
    }
  });

  it("carries the web's headings, with remarks left to View", () => {
    const note = customerNoteCard({
      id: 1, note_no: "CDN-1", date: "2026-12-01", amount: "50.00", customer_name: "Metro",
      against_bill: "B-1", account_name: "Sales", sector_name: "Main", remarks: "kept for View",
      files: [{ url: "/media/a.jpg" }, {}],
    });
    expect(labels(note)).toEqual(["Customer", "Against Bill / DC No.", "Account", "Sector"]);
    expect(note.pictures).toEqual([{ url: "/media/a.jpg", label: "Attachment" }]);
    expect(labels(salesReceiptCard({
      id: 2, customer_name: "Metro", mode: "Cash", receipt_account_name: "1001 - Cash",
    }))).toEqual(["Customer", "Mode", "Method"]);
    expect(labels(salesInvoiceCard({
      id: 3, transaction_type: "Credit", customer_name: "Metro", reference_no: "R-1", total_items: 2,
    }))).toEqual(["Type", "Customer", "Reference No.", "Items"]);
  });

  it("marks an inactive invoice, as the web does", () => {
    expect(salesInvoiceCard({ id: 4, is_active: false }).badge?.label).toBe("Inactive");
    expect(salesInvoiceCard({ id: 4, is_active: true }).badge).toBeUndefined();
  });
});
