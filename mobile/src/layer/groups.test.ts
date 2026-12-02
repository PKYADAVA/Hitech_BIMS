import { arrange, groupOpen, relevant } from "./groups";
import { LayerField } from "./types";

const f = (name: string, extra: Partial<LayerField> = {}): LayerField =>
  ({ name, label: name, type: "text", required: false, ...extra } as LayerField);

describe("grouped boxes", () => {
  const fields = [f("customer"), f("dispatch"),
    f("qty_1", { group: "Grade S" }), f("rate_1", { group: "Grade S" }), f("back_1", { group: "Grade S", only_with: "dispatch" }),
    f("qty_2", { group: "Grade M" }), f("rate_2", { group: "Grade M" })];

  it("shows every box when the server sends no groups", () => {
    const plain = [f("a"), f("b")];
    expect(arrange(plain, {}, {}).map((i) => i.kind)).toEqual(["field", "field"]);
  });

  it("leaves out boxes whose companion is empty", () => {
    expect(relevant(fields, {}).map((x) => x.name)).not.toContain("back_1");
    expect(relevant(fields, { dispatch: "5" }).map((x) => x.name)).toContain("back_1");
  });

  it("starts each group closed, with a header, unless something is typed in it", () => {
    const items = arrange(fields, {}, {});
    expect(items.filter((i) => i.kind === "header").map((i) => (i as { group: string }).group)).toEqual(["Grade S", "Grade M"]);
    expect(items.filter((i) => i.kind === "field").map((i) => (i as { field: LayerField }).field.name)).toEqual(["customer", "dispatch"]);
    const filled = arrange(fields, { qty_2: "100" }, {});
    expect(filled.filter((i) => i.kind === "field").map((i) => (i as { field: LayerField }).field.name)).toContain("rate_2");
  });

  it("an opened or closed choice wins over what is typed", () => {
    expect(groupOpen("Grade S", fields, {}, { "Grade S": true })).toBe(true);
    expect(groupOpen("Grade M", fields, { qty_2: "1" }, { "Grade M": false })).toBe(false);
  });

  it("counts the boxes filled in each group on its header", () => {
    const head = arrange(fields, { qty_1: "5", rate_1: "3" }, {})[2] as { filled: number };
    expect(head.filled).toBe(2);
  });
});
