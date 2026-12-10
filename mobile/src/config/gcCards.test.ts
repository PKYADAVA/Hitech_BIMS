import { gcPaymentCard, gcSettlementCard } from "./gcCards";

const labels = (card: { fields?: { label: string }[] }) => (card.fields ?? []).map((f) => f.label);

describe("Farmer Rearing Charges card", () => {
  const row = {
    id: 3, settlement_code: "GCS-2627-0001", gc_date: "2026-11-20", farmer_payable: "18250.00",
    farm_label: "Green Valley", batch_label: "B1", start_date: "2026-10-01",
    liquidation_date: "2026-11-18", closed_date: "2026-11-21", grade: "A",
    remarks: "kept for View",
    files: [{ url: "/media/scan.jpg", label: "Register" }, { label: "no file" }],
  };

  it("shows the web register's columns and the GC amount", () => {
    const card = gcSettlementCard(row);
    expect(card.title).toBe("GCS-2627-0001");
    expect(card.trailing?.caption).toBe("GC Amount");
    expect(labels(card)).toEqual(
      ["Farm", "Batch", "Start Date", "Liquidation Date", "GC Closed Date", "Grade"]);
    expect(card.pictures).toEqual([{ url: "/media/scan.jpg", label: "Register" }]);
  });

  it("leaves out what was not filled in", () => {
    const card = gcSettlementCard({ id: 4, farm_label: "Green Valley", grade: "" });
    expect(labels(card)).toEqual(["Farm"]);
    expect(card.title).toBe("Settlement #4");
    expect(card.trailing).toBeUndefined();
    expect(card.pictures).toEqual([]);
  });
});

describe("GC Payment card", () => {
  it("shows the summary columns", () => {
    const card = gcPaymentCard({
      id: 9, payment_no: "FGP-2627-0001", date: "2026-11-25", total_amount: "5000.00",
      farm_summary: "Multiple", pay_type_summary: "GC Pay", mode_summary: "Cash",
      method_summary: "Cash in Hand", reference_summary: "", narration: "kept for View",
    });
    expect(card.title).toBe("FGP-2627-0001");
    expect(card.trailing?.caption).toBe("Amount");
    expect(labels(card)).toEqual(["Farm", "Pay Type", "Mode", "Method"]);
  });
});
