import {
  challanPayload, challanProblem, challanTotals, changeLine, composeAddress, emptyHead,
  emptyLine, lineAmount, lineFigures, parseAddress,
} from "./deliveryChallan";

const line = (over: object = {}) => ({ ...emptyLine(), item: "3", ...over });

describe("delivery challan lines", () => {
  it("works the quantity from packing size and units until it is typed over", () => {
    let row = changeLine(emptyLine(), "packing_size", "100");
    row = changeLine(row, "units", "20");
    expect(row.quantity).toBe("2000");
    row = changeLine(row, "quantity", "1990");
    row = changeLine(row, "units", "25");
    expect(row.quantity).toBe("1990");
  });

  it("takes both discounts off before tax", () => {
    expect(lineAmount(line({ quantity: "2000", price: "50" }))).toBe(100000);
    expect(lineAmount(line({
      quantity: "100", price: "50", discount_percent: "10", discount_amount: "100",
      tax_percent: "5",
    }))).toBe(4620);
    expect(lineAmount(line({
      quantity: "100", price: "50", discount_amount: "2", discount_basis: "unit",
    }))).toBe(4800);
    expect(lineAmount(line({ quantity: "1", price: "10", discount_amount: "50" }))).toBe(0);
  });

  it("says what the discounts and tax come to", () => {
    expect(lineFigures(line({
      quantity: "100", price: "50", discount_percent: "10", discount_amount: "2",
      discount_basis: "unit", tax_percent: "5",
    }))).toMatchObject({ discount: 500, flat: 200, tax: 215, amount: 4515, overDiscount: false });
    expect(lineFigures(line({ quantity: "1", price: "10", discount_amount: "50" })).overDiscount)
      .toBe(true);
  });

  it("totals the challan less the overall discount", () => {
    const lines = [line({ units: "20", quantity: "2000", price: "50" }),
      line({ units: "5", quantity: "5", price: "10" })];
    expect(challanTotals(lines, "50")).toEqual(
      { units: 25, quantity: 2005, amount: 100050, grand: 100000 });
  });
});

describe("delivery challan save", () => {
  const head = {
    ...emptyHead("2026-12-08"), warehouse: "1", customer: "2", shipping_address: "Bazar",
  };

  it("names the first thing still missing", () => {
    expect(challanProblem(head, [line()])).toBe("");
    expect(challanProblem({ ...head, warehouse: "", shipping_address: "" }, [line()])).toBe("");
    expect(challanProblem({ ...head, customer: "" }, [line()])).toMatch(/Customer/);
    expect(challanProblem(head, [])).toMatch(/at least one item/);
    expect(challanProblem(head, [line(), line({ item: "" })])).toMatch(/line 2/);
    expect(challanProblem(head, [line({ quantity: "0" })])).toMatch(/quantity on line 1/);
  });

  it("sends the stock point and fills the numbers left blank", () => {
    const payload = challanPayload(head, [line({ quantityTyped: true })], false);
    expect(payload.warehouse).toBe("1");
    expect(payload.overall_discount).toBe("0");
    expect(payload.print_price_details).toBe(false);
    expect(payload.items[0]).toMatchObject({ item: "3", price: "0", tax_percent: "0" });
    expect(payload.items[0]).not.toHaveProperty("quantityTyped");
  });

  it("writes a shipping address the way the web does", () => {
    const text = composeAddress("12 Mill Road", "Gorakhpur", "Uttar Pradesh", "273001");
    expect(text).toBe("12 Mill Road, Gorakhpur, Uttar Pradesh, 273001");
    expect(parseAddress(text).city).toBe("Gorakhpur");
    expect(parseAddress("Near the temple")).toMatchObject({ street: "Near the temple", city: "" });
  });
});
