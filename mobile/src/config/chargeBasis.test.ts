import { basisOptions, countFor, isWorkedOut, workedOutAmount } from "./chargeBasis";

const farms = [{ quantity: 300 }, { quantity: 200 }];

describe("transfer charge basis", () => {
  it("offers what fits the charge type", () => {
    expect(basisOptions("Toll")).toEqual(["Fixed Amount", "Per Trip"]);
    expect(basisOptions("Something new")).toEqual(["Fixed Amount", "Per Trip", "Per Quantity"]);
  });

  it("takes quantity and farm count from the trips, distance from the user", () => {
    expect(countFor("Per Quantity", {}, farms)).toBe(500);
    expect(countFor("Per Farm", {}, farms)).toBe(2);
    expect(countFor("Per KM", { manual_qty: "42" }, farms)).toBe(42);
  });

  it("works the amount out as the website does", () => {
    expect(workedOutAmount("Per Quantity", { rate: "1.5" }, farms)).toBe("750.00");
    expect(workedOutAmount("Percentage", { base_amount: "1000", percentage: "2" }, farms)).toBe("20.00");
    expect(isWorkedOut("Fixed Amount")).toBe(false);
    expect(isWorkedOut("Per Trip")).toBe(false);
  });
});
