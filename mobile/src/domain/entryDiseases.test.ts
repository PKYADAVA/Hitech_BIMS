import { diseaseList, hasDisease, searchDiseases, toggleDisease } from "./entryDiseases";

describe("entry diseases", () => {
  it("reads names trimmed, without blanks or repeats", () => {
    expect(diseaseList("  Coccidiosis ,Newcastle;; coccidiosis\nIBD ")).toEqual([
      "Coccidiosis", "Newcastle", "IBD",
    ]);
    expect(diseaseList(null)).toEqual([]);
    expect(diseaseList(" , ; ")).toEqual([]);
  });

  it("knows whether a master name is already in the box, whatever the case", () => {
    expect(hasDisease("Newcastle, IBD", "newcastle")).toBe(true);
    expect(hasDisease("Newcastle", "IBD")).toBe(false);
  });

  it("adds a tapped name and takes it out on the second tap", () => {
    const once = toggleDisease("", "Newcastle");
    expect(once).toBe("Newcastle");
    expect(toggleDisease(once, "IBD")).toBe("Newcastle, IBD");
    expect(toggleDisease("Newcastle, IBD", "newcastle")).toBe("IBD");
  });

  it("keeps a name that was typed rather than picked", () => {
    expect(toggleDisease("my own sickness", "IBD")).toBe("my own sickness, IBD");
    expect(toggleDisease("my own sickness, IBD", "IBD")).toBe("my own sickness");
  });
});

describe("searching the disease list", () => {
  const list = [
    { name: "Newcastle Disease (ND)", symptoms: "twisted neck", diagnosis: "vaccinate" },
    { name: "Gumboro (IBD)", symptoms: "watery droppings", diagnosis: "isolate" },
    { name: "Coccidiosis", symptoms: "bloody droppings", diagnosis: "coccidiostat" },
  ];

  it("keeps everything when nothing is typed", () => {
    expect(searchDiseases(list, "  ")).toHaveLength(3);
  });

  it("finds by name, symptoms or diagnosis, whatever the case", () => {
    expect(searchDiseases(list, "NEWCASTLE").map((d) => d.name)).toEqual(["Newcastle Disease (ND)"]);
    expect(searchDiseases(list, "droppings").map((d) => d.name)).toEqual(["Gumboro (IBD)", "Coccidiosis"]);
    expect(searchDiseases(list, "isolate").map((d) => d.name)).toEqual(["Gumboro (IBD)"]);
    expect(searchDiseases(list, "zzz")).toEqual([]);
  });
});
