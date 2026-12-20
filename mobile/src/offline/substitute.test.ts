import { substitute } from "./engine";

describe("substitute", () => {
  const ids = new Map([["tmp:abc", "42"]]);

  it("replaces a value that is exactly a placeholder", () => {
    expect(substitute("tmp:abc", ids)).toBe("42");
    expect(substitute({ challan: "tmp:abc", n: 3 }, ids)).toEqual({ challan: "42", n: 3 });
  });

  it("replaces a placeholder inside a path", () => {
    expect(substitute("/broiler/lifting-challans/tmp:abc/sync-weighments/", ids))
      .toBe("/broiler/lifting-challans/42/sync-weighments/");
  });

  it("leaves unknown placeholders and plain text alone", () => {
    expect(substitute("/x/tmp:zzz/y/", ids)).toBe("/x/tmp:zzz/y/");
    expect(substitute("/plain/path/", ids)).toBe("/plain/path/");
  });
});
