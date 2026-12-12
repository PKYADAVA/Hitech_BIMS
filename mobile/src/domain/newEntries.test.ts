import { RESOURCES } from "@/config/catalog";
import { HOME_NEW, HOME_NEW_LIMIT, MODULE_NEW, moduleChoices, newEntries, openNew, pickNew, Rights } from "./newEntries";

const all: Rights = { canModule: () => true, canTab: () => true, canResource: () => true };

describe("the New button", () => {
  it("lists only real resources that have a form to open", () => {
    for (const [module, keys] of Object.entries(MODULE_NEW)) {
      expect(newEntries(keys!, all).map((e) => e.key)).toEqual(keys);
      for (const key of keys!) expect(RESOURCES[key].module).toBe(module);
    }
    expect(newEntries(HOME_NEW, all).map((e) => e.key)).toEqual(HOME_NEW);
  });

  it("opens a screen for every one of them", () => {
    for (const key of [...Object.values(MODULE_NEW).flat(), ...HOME_NEW] as string[]) {
      const opened: string[] = [];
      openNew(key, (screen) => opened.push(screen));
      expect(opened).toHaveLength(1);
    }
  });

  it("opens the daily entry screen, not the generic form", () => {
    const opened: string[] = [];
    openNew("broiler-daily-entries", (screen) => opened.push(screen));
    openNew("account-vouchers", (screen) => opened.push(screen));
    expect(opened).toEqual(["DailyEntryGrid", "VoucherForm"]);
  });

  it("leaves out what the user may not add, open or reach", () => {
    const keys = MODULE_NEW.broiler!;
    const noAdd: Rights = { ...all, canResource: (k) => k !== "broiler-bird-sales" };
    expect(newEntries(keys, noAdd).map((e) => e.key)).not.toContain("broiler-bird-sales");
    expect(newEntries(keys, { ...all, canTab: () => false })).toEqual([]);
    expect(newEntries(keys, { ...all, canModule: () => false })).toEqual([]);
  });

  it("fills Home from other modules when the first ones are not allowed", () => {
    const noBroiler: Rights = { ...all, canModule: (m) => m !== "broiler" };
    const got = newEntries(HOME_NEW, noBroiler, HOME_NEW_LIMIT);
    expect(got).toHaveLength(HOME_NEW_LIMIT);
    expect(got.every((e) => e.module !== "broiler")).toBe(true);
  });

  it("can be set to anything in the module the user may add, each once", () => {
    const keys = moduleChoices("broiler", all).map((e) => e.key);
    expect(keys).toEqual(expect.arrayContaining(MODULE_NEW.broiler!));
    expect(keys.length).toBeGreaterThan(MODULE_NEW.broiler!.length);
    expect(new Set(keys).size).toBe(keys.length);
    const noSale: Rights = { ...all, canResource: (k) => k !== "broiler-bird-sales" };
    expect(moduleChoices("broiler", noSale).map((e) => e.key)).not.toContain("broiler-bird-sales");
  });

  it("shows the user's picks in their order, and the everyday ones otherwise", () => {
    const choices = [{ key: "a" }, { key: "b" }, { key: "c" }];
    const shown = (picked?: string[]) => pickNew(choices, ["a", "b"], picked).map((c) => c.key);
    expect(shown()).toEqual(["a", "b"]);
    expect(shown(["c", "a"])).toEqual(["c", "a"]);
    // A pick the user may no longer add drops out; with none left, the everyday ones return.
    expect(shown(["gone", "c"])).toEqual(["c"]);
    expect(shown(["gone"])).toEqual(["a", "b"]);
  });
});
