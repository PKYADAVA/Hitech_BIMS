import { dailyEntryGroupSubtitle, dailyEntryGroupTitle } from "./dailyEntryCard";

const day = (date: string, extra: Record<string, unknown> = {}) => ({
  id: 1, date, farm_label: "Shailesh Yadav S/O Jokhan Ram Farm", batch_label: "SYB-1101-2",
  mortality: 0, feed_1_qty: 0, feed_2_qty: 0, ...extra,
});

describe("Daily Entries list heading", () => {
  it("titles the group with the whole farm name", () => {
    expect(dailyEntryGroupTitle(day("2026-12-21"))).toBe("Shailesh Yadav S/O Jokhan Ram Farm");
  });

  it("falls back to the batch, then the entry, when a row has no farm", () => {
    expect(dailyEntryGroupTitle({ id: 7, batch_label: "B-1" })).toBe("B-1");
    expect(dailyEntryGroupTitle({ id: 7 })).toBe("Entry #7");
  });

  it("leads the line under it with the batch, then days, last date, mortality and feed", () => {
    const rows = [
      day("2026-12-21", { id: 1, mortality: 20, feed_1_qty: "40.5", feed_2_qty: 0 }),
      day("2026-12-23", { id: 2, mortality: 15, feed_1_qty: 30, feed_2_qty: "10.2" }),
    ];
    const line = dailyEntryGroupSubtitle(rows);
    expect(line.startsWith("SYB-1101-2 · 2 days · to ")).toBe(true);
    expect(line).toContain("35 mort");
    expect(line).toContain("81 kg feed");
  });

  it("does not repeat the farm that the batch label carries in brackets", () => {
    const row = day("2026-12-09", { farm_label: "Green Valley Farm (FARMDE2)",
      batch_label: "B-DASHBOARD-CHECK (Green Valley Farm)" });
    expect(dailyEntryGroupSubtitle([row]).startsWith("B-DASHBOARD-CHECK · 1 day")).toBe(true);
    // A bracket that is not the farm stays.
    const other = day("2026-12-09", { batch_label: "SYB-1101-2 (second round)" });
    expect(dailyEntryGroupSubtitle([other]).startsWith("SYB-1101-2 (second round) · ")).toBe(true);
  });

  it("omits what is zero and says so when there is no batch", () => {
    const line = dailyEntryGroupSubtitle([day("2026-12-21", { batch_label: "" })]);
    expect(line.startsWith("No Active Batch · 1 day · to ")).toBe(true);
    expect(line).not.toContain("mort");
    expect(line).not.toContain("feed");
  });
});
