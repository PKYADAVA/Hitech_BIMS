import type { FormField } from "./forms";
import { applyPicklists, PicklistConfig } from "./picklists";

const f = (over: Partial<FormField>): FormField => ({ name: "party_category", label: "Party Category", type: "text", ...over });

const cfg: PicklistConfig = {
  "sales.Customer.party_category": {
    mode: "PICKLIST",
    required: true,
    options: [{ value: "Retail", label: "Retail" }],
  },
  "sales.Customer.state": { mode: "FREE_TEXT", required: true, options: [] },
};

describe("applyPicklists", () => {
  it("leaves every field alone until the server has answered", () => {
    const fields = [f({ binding: "sales.Customer.party_category" })];
    expect(applyPicklists(fields, undefined)).toBe(fields);
  });

  it("turns a bound field into a drop-down of the admin's choices, required as the binding says", () => {
    const [out] = applyPicklists([f({ binding: "sales.Customer.party_category" })], cfg);
    expect(out.type).toBe("select");
    expect(out.required).toBe(true);
    expect(out.options).toEqual([{ value: "Retail", label: "Retail" }]);
  });

  it("keeps a free-text binding as text but still honours its required flag", () => {
    const [out] = applyPicklists([f({ name: "state", binding: "sales.Customer.state" })], cfg);
    expect(out.type).toBe("text");
    expect(out.required).toBe(true);
  });

  it("never un-requires a field the form already requires", () => {
    const loose: PicklistConfig = { "a.B.c": { mode: "FREE_TEXT", required: false, options: [] } };
    const [out] = applyPicklists([f({ binding: "a.B.c", required: true })], loose);
    expect(out.required).toBe(true);
  });

  it("ignores fields with no binding and bindings the server did not list", () => {
    const plain = f({ name: "mobile" });
    const unknown = f({ binding: "x.Y.z" });
    expect(applyPicklists([plain, unknown], cfg)).toEqual([plain, unknown]);
  });
});
