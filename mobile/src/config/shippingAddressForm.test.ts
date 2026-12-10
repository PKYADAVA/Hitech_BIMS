import { FORMS } from "./forms";

describe.each(["sales-shipping-addresses", "purchase-shipping-addresses"])("%s form", (key) => {
  const form = FORMS[key];
  const field = (name: string) => form.fields.find((f) => f.name === name)!;

  it("asks for the boxes the web modal has, in its order", () => {
    expect(form.fields.filter((f) => !f.hidden).map((f) => f.label)).toEqual([
      "Street Address", "State", "Pincode", "City", "Contact Person", "Mobile",
      "Set as default shipping address"]);
  });

  it("sends the one address line, never the helper boxes", () => {
    for (const name of ["address_street", "address_state", "address_pincode", "address_city"]) {
      expect(field(name).transient).toBe(true);
    }
    expect(field("address").hidden).toBe(true);
    expect(field("address").transient).toBeFalsy();
    expect(form.compute!({
      address_street: "12 Mill Road", address_city: "Gorakhpur",
      address_state: "Uttar Pradesh", address_pincode: "273001",
    })).toEqual({ address: "12 Mill Road, Gorakhpur, Uttar Pradesh, 273001" });
  });

  it("requires the street, as the web does", () => {
    expect(field("address_street").required).toBe(true);
  });

  it("splits a saved address back into the boxes when it is edited", () => {
    expect(form.seed!({ address: "12 Mill Road, Gorakhpur, Uttar Pradesh, 273001" })).toEqual({
      address_street: "12 Mill Road", address_city: "Gorakhpur",
      address_state: "Uttar Pradesh", address_pincode: "273001",
    });
  });

  it("puts State and Pincode on one line", () => {
    expect(field("address_state").group).toBe(field("address_pincode").group);
  });
});
