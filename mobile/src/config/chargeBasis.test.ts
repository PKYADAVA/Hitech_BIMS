import {
  basisOptions, countFor, descriptionSuggestions, isWorkedOut, payeeSuggestions, workedOutAmount,
} from "./chargeBasis";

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

describe("transfer charge suggestions", () => {
  it("suggests wording for the types the web form does, and nothing for the rest", () => {
    expect(descriptionSuggestions("Transport")).toContain("Primary Freight");
    expect(descriptionSuggestions("Toll")).toEqual(["Toll Plaza", "Road Toll", "Entry Fee"]);
    expect(descriptionSuggestions("Parking")).toEqual([]);
  });

  it("offers ledgers that contain what was typed, capped, and not one already typed in full", () => {
    const ledgers = ["2101 - Sharma Transport", "2102 - Verma Transport", "2103 - Ali Carriers"];
    expect(payeeSuggestions(ledgers, "transport")).toEqual(["2101 - Sharma Transport", "2102 - Verma Transport"]);
    expect(payeeSuggestions(ledgers, "")).toHaveLength(3);
    expect(payeeSuggestions(ledgers, "", 2)).toHaveLength(2);
    expect(payeeSuggestions(ledgers, "2103 - ali carriers")).toEqual([]);
  });
});
