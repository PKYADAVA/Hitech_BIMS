import { onShortcut } from "./tabs";

describe("the Layer bar's shortcut", () => {
  it("is lit on its own register and records", () => {
    expect(onShortcut({ name: "List", key: "daily_record" }, "daily_record")).toBe(true);
    expect(onShortcut({ name: "Detail", key: "daily_record" }, "daily_record")).toBe(true);
  });

  it("stays unlit on another register or record", () => {
    expect(onShortcut({ name: "List", key: "egg_sale" }, "daily_record")).toBe(false);
    expect(onShortcut({ name: "Detail", key: "egg_collection" }, "daily_record")).toBe(false);
  });

  it("stays unlit on the hub, on other screens and without a shortcut", () => {
    expect(onShortcut({ name: "Hub" }, "daily_record")).toBe(false);
    expect(onShortcut({ name: "Form", key: "daily_record" }, "daily_record")).toBe(false);
    expect(onShortcut({ name: "List" }, undefined)).toBe(false);
  });
});
