import { advancePayload, advanceProblem, emptyAdvance } from "./employeeAdvance";

const good = () => ({
  ...emptyAdvance("2026-12-09", "Cash"), employee: "3", location: "1", amount: "500", pay_account: "7",
});

describe("employee advance", () => {
  it("asks for every field the web page requires, in its order", () => {
    expect(advanceProblem({ ...good(), date: "" })).toMatch(/Date/);
    expect(advanceProblem({ ...good(), employee: "" })).toMatch(/Employee/);
    expect(advanceProblem({ ...good(), location: "" })).toMatch(/Location/);
    expect(advanceProblem({ ...good(), amount: "0" })).toMatch(/more than zero/);
    expect(advanceProblem({ ...good(), mode: "" })).toMatch(/Mode/);
    expect(advanceProblem({ ...good(), pay_account: "" })).toMatch(/paid from/);
    expect(advanceProblem(good())).toBe("");
  });

  it("sends a new advance as one row and an edit as the record", () => {
    expect(advancePayload(good(), false)).toEqual({ rows: [good()] });
    expect(advancePayload(good(), true)).toEqual(good());
  });
});
