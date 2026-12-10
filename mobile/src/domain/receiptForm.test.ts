import {
  codesForMode, emptyEntry, receiptProblem, receiptRows, suggestedRemarks,
} from "./receiptForm";

describe("receipt rows", () => {
  it("suggests the remark the web page does", () => {
    expect(suggestedRemarks("Metro Traders", "25000", "Cash")).toBe("Receipt from Metro Traders 25,000 via Cash");
    expect(suggestedRemarks("", "", "Cash")).toBe("");
    expect(suggestedRemarks("Metro", "", "UPI")).toBe("Receipt from Metro via UPI");
  });

  it("offers the codes a mode is mapped to, or every code when it has no mapping", () => {
    const accounts = [{ id: 1 }, { id: 2 }, { id: 3 }];
    expect(codesForMode(accounts, { Cash: [2] }, "Cash")).toEqual([{ id: 2 }]);
    expect(codesForMode(accounts, { Cash: [2] }, "UPI")).toEqual(accounts);
  });

  it("asks for the date, the location where it is required, then each row's customer and code", () => {
    const row = { ...emptyEntry("Cash"), customer: "4", receipt_account: "9" };
    expect(receiptProblem("", "", false, [row])).toMatch(/Date/);
    expect(receiptProblem("2026-12-09", "", true, [row])).toMatch(/Location/);
    expect(receiptProblem("2026-12-09", "", false, [emptyEntry("Cash")])).toMatch(/Customer for row 1/);
    expect(receiptProblem("2026-12-09", "", false, [{ ...row, receipt_account: "" }])).toMatch(/Code .* row 1/);
    expect(receiptProblem("2026-12-09", "", false, [row])).toBe("");
  });

  it("sends the date and location on every row, as the web page does", () => {
    const [out] = receiptRows("2026-12-09", "3", [{ ...emptyEntry("Cash"), customer: "4", remarksTyped: true }]);
    expect(out).toMatchObject({ date: "2026-12-09", location: "3", customer: "4", amount: "0" });
    expect(out).not.toHaveProperty("remarksTyped");
  });
});
