import { composeAddress, parseComposedAddress, shownAddress, withDefault } from "./shippingAddress";

const STATES = ["Uttar Pradesh", "Bihar"];

describe("shipping address boxes", () => {
  it("round-trips street, city, state and pincode", () => {
    const text = composeAddress("12 Mill Road", "Gorakhpur", "Uttar Pradesh", "273001");
    expect(text).toBe("12 Mill Road, Gorakhpur, Uttar Pradesh, 273001");
    expect(parseComposedAddress(text, STATES)).toEqual(
      { street: "12 Mill Road", city: "Gorakhpur", state: "Uttar Pradesh", pincode: "273001" });
  });

  it("keeps commas inside the street", () => {
    const text = composeAddress("Plot 4, Sector 9", "Patna", "Bihar", "800001");
    expect(parseComposedAddress(text, STATES).street).toBe("Plot 4, Sector 9");
  });

  it("leaves a blank part out and still reads the rest", () => {
    const text = composeAddress("Main Bazar", "Basti", "", "272002");
    expect(text).toBe("Main Bazar, Basti, 272002");
    expect(parseComposedAddress(text, STATES)).toEqual(
      { street: "Main Bazar", city: "Basti", state: "", pincode: "272002" });
  });

  it("treats a plain one-line address as all street", () => {
    expect(parseComposedAddress("Near the old mill", STATES)).toEqual(
      { street: "Near the old mill", city: "", state: "", pincode: "" });
    expect(parseComposedAddress("", STATES).street).toBe("");
  });
});

describe("the delivery address shown", () => {
  const list = [
    { id: 1, label: "a", address: "a", contact_person: "", mobile: "", is_default: false },
    { id: "local-2", label: "b", address: "b", contact_person: "", mobile: "", is_default: true },
  ];

  it("is the default, else the first, else nothing", () => {
    expect(shownAddress(list)?.address).toBe("b");
    expect(shownAddress([list[0]])?.address).toBe("a");
    expect(shownAddress([])).toBeUndefined();
  });

  it("can be moved, leaving only one default", () => {
    expect(withDefault(list, 1).map((a) => a.is_default)).toEqual([true, false]);
  });
});
