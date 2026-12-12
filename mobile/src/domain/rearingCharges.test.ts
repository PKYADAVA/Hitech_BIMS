import { EDIT_FIELDS, badEdit, bags, editsFrom, savePayload, totals } from "./rearingCharges";

const figures = {
  actual_growing_charges: "10000.00", sales_incentives: "500.00", shortage: "4.00",
  sold_birds: "1000.00", kg_per_bag: "50", feed_in: "2500.00", birds_shortage_rate: "25.00",
  other_incentives: "0.00",
};

describe("Farmer Rearing Charges", () => {
  it("works the totals out as the web form does", () => {
    const edits = {
      ...editsFrom(figures), mortality_incentives: "200", birds_shortage_rate: "50",
      fcr_deduction: "100", farmer_sales_deduction: "300", transportation_charges: "150",
      equipment_charges: "40", advance_deductions: "60",
    };
    // 10000 + (500 + 200) - (4 x 50 + 100) = 10400; -300 +150 = 10250; 1% TDS; -40 -60.
    expect(totals(figures, edits)).toEqual({
      birds_shortage_amount: "200.00", total_incentives: "700.00", total_deduction: "300.00",
      amount_payable: "10400.00", total_amount_payable: "10250.00", tds: "102.50",
      farmer_payable: "10047.50", per_bird_cost: "10.05",
    });
  });

  it("starts the typed boxes from what the server suggests", () => {
    const edits = editsFrom(figures);
    expect(Object.keys(edits)).toEqual([...EDIT_FIELDS]);
    expect(edits.birds_shortage_rate).toBe("25.00");
    expect(edits.ifft_charges).toBe("0");
  });

  it("sends the shortage amount that goes with the rate on screen", () => {
    const edits = { ...editsFrom(figures), birds_shortage_rate: "50", ifft_charges: "" };
    const sent = savePayload(
      { batch: "7", scheme: "3", gcDate: "2026-12-12", remarks: "ok" }, figures, edits);
    expect(sent.birds_shortage_amount).toBe(200);
    expect(sent.birds_shortage_rate).toBe(50);
    expect(sent.ifft_charges).toBe(0);
    expect(sent).toMatchObject({ batch: "7", scheme: "3", gc_date: "2026-12-12", remarks: "ok" });
  });

  it("refuses a box that is not a number", () => {
    expect(badEdit({ ...editsFrom(figures), fcr_deduction: "1.2.3" })).toBe("fcr_deduction");
    expect(badEdit(editsFrom(figures))).toBe("");
  });

  it("shows feed in bags", () => {
    expect(bags(figures, "feed_in")).toBe("50.00");
  });
});
