import { FORMS } from "./forms";

/** The models default to active, so a new record must not start switched off. */
describe("new-record defaults", () => {
  it("every Active switch starts on for a new record", () => {
    const toggles = Object.entries(FORMS).flatMap(([key, schema]) =>
      schema.fields.filter((f) => f.name === "is_active").map((f) => [key, f] as const),
    );
    expect(toggles.length).toBeGreaterThan(5);
    for (const [key, f] of toggles) {
      expect([key, f.defaultValue]).toEqual([key, "true"]);
    }
  });

  it("Salary Component starts as a Fixed Earning, like the model", () => {
    const f = FORMS["hr-salary-components"].fields;
    expect(f.find((x) => x.name === "component_type")?.defaultValue).toBe("Earning");
    expect(f.find((x) => x.name === "calculation")?.defaultValue).toBe("Fixed");
  });
});
