import { accountsForMode, columnTotal, previewNo } from "./gcPayment";

test("new rows preview the numbers after the next one", () => {
  expect(previewNo("FGP-2627-0007", 0)).toBe("FGP-2627-0007");
  expect(previewNo("FGP-2627-0009", 1)).toBe("FGP-2627-0010");
  expect(previewNo("", 0)).toBe("");
});

test("a mode offers its own accounts, and all of them when it has none", () => {
  const choices = {
    modes: ["Cash", "UPI"], mode_map: { Cash: [1], UPI: [] },
    accounts: [{ id: 1, label: "C1 - Cash" }, { id: 2, label: "B1 - Bank" }],
  };
  expect(accountsForMode(choices, "Cash")).toEqual([{ value: "1", label: "C1 - Cash" }]);
  expect(accountsForMode(choices, "UPI").map((a) => a.value)).toEqual(["1", "2"]);
});

test("a column is totalled, blanks counting as nothing", () => {
  expect(columnTotal([{ amount: "100" }, { amount: "" }, { amount: "50.5" }], "amount")).toBe("150.50");
});
