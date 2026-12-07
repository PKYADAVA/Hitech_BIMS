import { pickFilter, ReportFilter, reportFiles, reportParams, reportRow } from "./report";

describe("reportParams", () => {
  it("sends only the filters that are set", () => {
    expect(reportParams({ q: "ravi", group: "", gst: "  " })).toEqual({ q: "ravi" });
  });
});

describe("reportRow", () => {
  it("heads the card with the first value and leaves blanks out", () => {
    const row = reportRow({ name: "Ravi Traders", mobile: "", code: "C-1" }, {});
    expect(row.title).toBe("Ravi Traders");
    expect(row.pairs.map((p) => p.key)).toEqual(["code"]);
  });

  it("uses the server's heading where it gives one", () => {
    const row = reportRow({ name: "A", gstin: "36ABC" }, { labels: { gstin: "GSTIN" } });
    expect(row.pairs[0].label).toBe("GSTIN");
  });

  it("shows preformatted cells exactly as sent", () => {
    const row = reportRow({ name: "A", as_on_date: "01-02-2026" }, { formatted: true });
    expect(row.pairs[0].value).toBe("01-02-2026");
  });
});

describe("pickFilter", () => {
  const filters: ReportFilter[] = [
    { name: "from_date", label: "From", type: "date", value: "2026-12-01" },
    { name: "to_date", label: "To", type: "date", value: "2026-12-07" },
    { name: "mode", label: "Mode", type: "select", value: "" },
  ];

  it("keeps the date on screen when the other one changes", () => {
    expect(pickFilter(filters, {}, "from_date", "2026-11-01")).toEqual({
      from_date: "2026-11-01",
      to_date: "2026-12-07",
    });
  });

  it("keeps what was already chosen", () => {
    expect(pickFilter(filters, { to_date: "2026-12-03" }, "mode", "Cash")).toEqual({
      from_date: "2026-12-01",
      to_date: "2026-12-03",
      mode: "Cash",
    });
  });
});

describe("row files", () => {
  const row = { customer: "A", amount: "10.00", _files: [{ name: "slip.jpg", url: "/media/slip.jpg" }] };

  it("are not read out as a column", () => {
    expect(reportRow(row, { formatted: true }).pairs.map((p) => p.key)).toEqual(["amount"]);
  });

  it("are handed to the screen", () => {
    expect(reportFiles(row)).toHaveLength(1);
    expect(reportFiles({ customer: "A" })).toEqual([]);
  });
});
