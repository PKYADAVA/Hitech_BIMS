import {
  changeChickLine, chickLineFigures, chickPayload, chickProblem, chickTotals,
  emptyChickHead, emptyChickLine, savedChickLine,
} from "./chickSale";

const line = (over = {}) => ({
  ...emptyChickLine(), item: "7", total_qty: "1000", mortality: "10", culls: "5",
  sale_rate: "30", ...over,
});

describe("a chick sale line", () => {
  it("sells what is left after mortality and culls", () => {
    expect(chickLineFigures(line({ free_qty: "20" }))).toMatchObject(
      { sale: 985, free: 20, billed: 965, amount: 28950 });
  });

  it("gives a discount % as free chicks, and shows how many", () => {
    const next = changeChickLine(line(), "discount_percent", "2");
    expect(next.free_qty).toBe("19");
    expect(chickLineFigures(next)).toMatchObject({ sale: 985, free: 19, billed: 966 });
  });

  it("takes the rupee discount for the line or for each chick, then GST", () => {
    expect(chickLineFigures(line({ discount_amount: "85", tax_percent: "5" })).amount)
      .toBe(30938.25);
    expect(chickLineFigures(line({ discount_amount: "1", discount_basis: "unit" })).amount)
      .toBe(28565);
  });

  it("says what the rupee discount and the GST come to", () => {
    expect(chickLineFigures(line({ discount_amount: "1", discount_basis: "unit", tax_percent: "5" })))
      .toMatchObject({ flat: 985, tax: 1428.25 });
  });

  it("flags a discount bigger than the line without hiding it", () => {
    const figures = chickLineFigures(line({ discount_amount: "40000" }));
    expect(figures.overDiscount).toBe(true);
    expect(figures.amount).toBe(-10450);
  });

  it("reads saved figures back as they were typed", () => {
    expect(savedChickLine({
      item: "7", farm: "Rampur", total_qty: "1000.00", mortality: "0.00",
      sale_rate: "30.50", discount_basis: "unit",
    })).toMatchObject({
      total_qty: "1000", mortality: "", sale_rate: "30.5", discount_basis: "unit",
    });
  });
});

describe("the whole sale", () => {
  const head = {
    ...emptyChickHead("2026-12-08"), warehouse: "1", customer: "2", freight_amount: "500",
  };

  it("adds freight only when it is included in the bill", () => {
    expect(chickTotals([line()], head)).toMatchObject({ birds: 1000, final: 29550 });
    const billed = chickTotals([line()], { ...head, freight_type: "Include in Bill" });
    expect(billed.final).toBe(30050);
    expect(billed.average).toBe(30.51);
  });

  it("names what is missing", () => {
    expect(chickProblem({ ...head, warehouse: "" }, [line()])).toBe("Stock Point is required.");
    expect(chickProblem(head, [])).toBe("Add at least one item.");
    expect(chickProblem(head, [line({ item: "" })])).toBe("Choose the item on line 1.");
    expect(chickProblem(head, [line({ total_qty: "" })])).toBe("Enter the Total Qty on line 1.");
    expect(chickProblem(head, [line()])).toBe("");
  });

  it("sends the web form's fields", () => {
    const payload = chickPayload(head, [line({ farm: " Rampur " })]);
    expect(payload.items[0]).toEqual({
      item: "7", farm: "Rampur", total_qty: "1000", mortality: "10", culls: "5",
      sale_qty: "985", discount_percent: "0", discount_amount: "0", discount_basis: "line",
      free_qty: "0", net_qty: "985", sale_rate: "30", tax_percent: "0",
    });
    expect(payload.freight_amount).toBe("500");
    expect(payload.payment_mode).toBe("pay_later");
  });
});
