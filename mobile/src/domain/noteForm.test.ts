import { emptyNote, noteProblem, noteRows, noteTotal } from "./noteForm";

describe("customer note rows", () => {
  const row = (over: object = {}) => ({ ...emptyNote("2026-12-09"), party: "4", amount: "150.50", ...over });

  it("adds the amounts up to the paisa", () => {
    expect(noteTotal([row(), row({ amount: "49.5" }), row({ amount: "" })])).toBe(200);
  });

  it("says supplier on a purchase note, and sends the party under the page's own key", () => {
    expect(noteProblem([row({ party: "" })], "supplier")).toBe("Select a supplier on row 1.");
    expect(noteRows([row()], "supplier")[0]).toMatchObject({ supplier: "4", amount: "150.50" });
    expect(noteRows([row()], "supplier")[0]).not.toHaveProperty("party");
    expect(noteRows([row({ amount: "" })], "customer")[0]).toMatchObject({ customer: "4", amount: "0" });
  });

  it("names the row that is missing its date, customer or amount", () => {
    expect(noteProblem([row()])).toBe("");
    expect(noteProblem([row(), row({ date: "" })])).toBe("Enter the date on row 2.");
    expect(noteProblem([row({ party: "" })])).toBe("Select a customer on row 1.");
    expect(noteProblem([row(), row(), row({ amount: "0" })])).toBe("Enter an amount greater than zero on row 3.");
  });
});
