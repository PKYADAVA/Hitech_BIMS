import { findDuplicates, Probe } from "@/api/duplicateCheck";
import { confirm } from "@/ui/confirm";
import { describeMatches, goAheadDespiteTwins, MAX_PROBES, mergeMatches, uniqueProbes } from "./askAboutDuplicates";

jest.mock("@/api/duplicateCheck", () => ({ findDuplicates: jest.fn() }));
jest.mock("@/ui/confirm", () => ({ confirm: jest.fn() }));

const find = findDuplicates as jest.Mock;
const ask = confirm as jest.Mock;
const probe = (n: number): Probe => ({ key: "bird_sale", params: { farm: String(n) } });
const match = (id: number, text = `SALE-${id}`) => ({ id, date: "28-12-2026", text, number: false });

beforeEach(() => {
  find.mockReset();
  ask.mockReset();
});

describe("what is asked", () => {
  it("asks an identical question once, and never more than the cap", () => {
    expect(uniqueProbes([probe(1), probe(1), probe(2)])).toHaveLength(2);
    expect(uniqueProbes(Array.from({ length: 40 }, (_, i) => probe(i)))).toHaveLength(MAX_PROBES);
  });

  it("treats the record being edited as part of the question", () => {
    expect(uniqueProbes([{ ...probe(1), exclude: 5 }, { ...probe(1), exclude: 6 }])).toHaveLength(2);
  });
});

describe("what the person is told", () => {
  it("lists each look-alike with its date and says it is only advice", () => {
    const text = describeMatches([match(1), match(2)], "bird sale");
    expect(text).toContain("This bird sale looks like one already on the books");
    expect(text).toContain("• SALE-1 (28-12-2026)");
    expect(text).toContain("Save it anyway only if it really is a second one.");
  });

  it("counts the ones it does not list", () => {
    const text = describeMatches(Array.from({ length: 8 }, (_, i) => match(i + 1)), "receipt");
    expect(text).toContain("…and 3 more.");
    expect(text).not.toContain("SALE-6");
  });

  it("shows a record once when two questions found it", () => {
    expect(mergeMatches([[match(1)], [match(1), match(2)]], [probe(1), probe(2)])).toHaveLength(2);
  });
});

describe("goAheadDespiteTwins", () => {
  it("goes ahead without a word when nothing was found", async () => {
    find.mockResolvedValue([]);
    expect(await goAheadDespiteTwins([probe(1)], "bird sale")).toBe(true);
    expect(ask).not.toHaveBeenCalled();
  });

  it("goes ahead when there was nothing to ask", async () => {
    expect(await goAheadDespiteTwins([], "bird sale")).toBe(true);
    expect(find).not.toHaveBeenCalled();
  });

  it("asks when a twin is found, and carries on only if the person says save anyway", async () => {
    find.mockResolvedValue([match(7)]);
    ask.mockResolvedValueOnce(false);
    expect(await goAheadDespiteTwins([probe(1)], "bird sale")).toBe(false);
    expect(ask).toHaveBeenCalledWith(expect.objectContaining({
      title: "Possible duplicate", confirmLabel: "Save anyway", cancelLabel: "Go back" }));
    ask.mockResolvedValueOnce(true);
    expect(await goAheadDespiteTwins([probe(1)], "bird sale")).toBe(true);
  });

  it("asks every row's question together and one dialog covers them all", async () => {
    find.mockResolvedValueOnce([match(1)]).mockResolvedValueOnce([match(2)]);
    ask.mockResolvedValue(true);
    await goAheadDespiteTwins([probe(1), probe(2)], "stock transfer");
    expect(find).toHaveBeenCalledTimes(2);
    expect(ask).toHaveBeenCalledTimes(1);
    expect(ask.mock.calls[0][0].message).toContain("SALE-1");
    expect(ask.mock.calls[0][0].message).toContain("SALE-2");
  });
});
