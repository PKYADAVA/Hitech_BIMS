import { emptyLine, paymentPayload, paymentProblem, paymentTotals } from "./supplierPayment";

const line = (over: object = {}) => ({ ...emptyLine("Cash"), supplier: "2", pay_account: "5", amount: "100", ...over });

describe("supplier payment lines", () => {
  it("adds the amounts and the bank charges", () => {
    expect(paymentTotals([line(), line({ amount: "50.5", bank_charges: "2.25" }), emptyLine()]))
      .toEqual({ amount: 150.5, bankCharges: 2.25 });
  });

  it("wants a date, a location and one line with supplier, code and amount", () => {
    expect(paymentProblem("", "1", [line()])).toMatch(/Date/);
    expect(paymentProblem("2026-12-09", "", [line()])).toMatch(/Location/);
    expect(paymentProblem("2026-12-09", "1", [line({ pay_account: "" })])).toMatch(/at least one payment line/);
    expect(paymentProblem("2026-12-09", "1", [line()])).toBe("");
  });

  it("sends only the finished lines", () => {
    const out = paymentPayload("2026-12-09", "1", [line(), emptyLine("Cash")]);
    expect(out.lines).toHaveLength(1);
    expect(out.lines[0].bank_charges).toBe("0");
    expect(paymentPayload("2026-12-09", "", [line()]).location).toBeNull();
  });

  it("names the payee for an employee payment and carries the narration", () => {
    expect(paymentProblem("2026-12-09", "1", [line({ amount: "" })], "Employee")).toMatch(/Employee, Code/);
    const out = paymentPayload("2026-12-09", "1", [line()], "employee", "Salary");
    expect(out.narration).toBe("Salary");
    expect(out.lines[0].employee).toBe("2");
    expect(out.lines[0]).not.toHaveProperty("supplier");
  });
});
