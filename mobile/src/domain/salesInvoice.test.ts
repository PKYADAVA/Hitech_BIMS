import {
  amountInWords, emptyHead, emptyLine, invoicePayload, invoiceProblem, invoiceTotals, lineFigures,
} from "./salesInvoice";

const line = (over: object = {}) => ({ ...emptyLine(), item: "3", ...over });

describe("sales invoice lines", () => {
  it("taxes each line on what is left after its discount", () => {
    expect(lineFigures(line({ quantity: "10", rate: "100", discount_percent: "10", gst_percent: "5" })))
      .toEqual({ taxable: 900, gst: 45, amount: 945 });
    expect(lineFigures(line())).toEqual({ taxable: 0, gst: 0, amount: 0 });
  });

  it("rounds each figure to the paisa, as the page shows it", () => {
    expect(lineFigures(line({ quantity: "3", rate: "33.33", gst_percent: "12" })))
      .toEqual({ taxable: 99.99, gst: 12, amount: 111.99 });
  });
});

describe("sales invoice totals", () => {
  const lines = [
    line({ quantity: "10", rate: "100", gst_percent: "5", free_qty: "1" }),
    line({ quantity: "2", rate: "250.50", gst_percent: "18" }),
    emptyLine(),
  ];

  it("counts only the lines with an item and rounds the total to the rupee", () => {
    const t = invoiceTotals(lines, "10");
    expect(t.items).toBe(2);
    expect(t.quantity).toBe(12);
    expect(t.free).toBe(1);
    expect(t.before).toBe(1501);
    expect(t.gst).toBe(140.18);
    expect(t.taxable).toBe(1511);
    expect(t.grand).toBe(1651);
    expect(t.roundOff).toBe(-0.18);
  });
});

describe("sales invoice payload", () => {
  it("sends the round off and the bank switch the way the web form does", () => {
    const head = { ...emptyHead("2026-12-09"), customer: "4", other_charges_amount: "10" };
    const out = invoicePayload(head, [line({ quantity: "1", rate: "100.4" })], true);
    expect(out.round_off).toBe("-0.4");
    expect(out.print_bank_details).toBe("on");
    expect(out.items).toHaveLength(1);
    expect(out.due_date).toBeNull();
    expect(invoicePayload(head, [], false).print_bank_details).toBe("");
  });

  it("asks for the date, the customer and an item, in that order", () => {
    expect(invoiceProblem({ ...emptyHead(""), customer: "1" }, [line()])).toMatch(/Date/);
    expect(invoiceProblem(emptyHead("2026-12-09"), [line()])).toMatch(/Customer/);
    expect(invoiceProblem({ ...emptyHead("2026-12-09"), customer: "1" }, [emptyLine()])).toMatch(/item/);
    expect(invoiceProblem({ ...emptyHead("2026-12-09"), customer: "1" }, [line()])).toBe("");
  });
});

describe("amount in words", () => {
  it("writes Indian grouping", () => {
    expect(amountInWords(0)).toBe("Zero Only");
    expect(amountInWords(175000)).toBe("One Lakh Seventy Five Thousand Only");
    expect(amountInWords(12345678)).toBe("One Crore Twenty Three Lakh Forty Five Thousand Six Hundred Seventy Eight Only");
  });
});
