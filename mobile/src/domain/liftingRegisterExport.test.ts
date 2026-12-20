import { ExportRow, registerCsv, registerHtml, registerTotals } from "./liftingRegisterExport";

const row = (over: Partial<ExportRow>): ExportRow => ({
  date: "2026-12-20", challanNo: "BL-2026-000001", farm: "Akbarpur Farm", batch: "B-103", buyer: "Tufail Traders",
  vehicle: "MP09 AB 1234", birds: 100, weight: "220.500", status: "posted", birdSale: "", ...over,
});

describe("the register as a document", () => {
  it("adds up birds and weight but leaves cancelled challans out", () => {
    const t = registerTotals([row({}), row({ birds: 50, weight: "100.000" }), row({ status: "cancelled", birds: 999, weight: "999.000" })]);
    expect(t).toEqual({ count: 3, birds: 150, weight: "320.500" });
  });

  it("writes the website's columns, the date as day-month-year and the quotes doubled", () => {
    const csv = registerCsv([row({ buyer: 'Ali "Bhai" Traders' })]).split("\r\n");
    expect(csv[0]).toBe('"Date","Challan No.","Farm","Batch","Buyer","Vehicle","Birds","Weight (Kg)","Avg (Kg)","Status","Bird Sale"');
    expect(csv[1]).toBe('"20-12-2026","BL-2026-000001","Akbarpur Farm","B-103","Ali ""Bhai"" Traders","MP09 AB 1234","100","220.500","2.205","Posted","Not invoiced"');
  });

  it("says Not invoiced only for a posted challan, and shows the sale number once there is one", () => {
    expect(registerCsv([row({ status: "draft" })])).toContain('"Draft",""');
    expect(registerCsv([row({ birdSale: "BS-2627-0001" })])).toContain('"BS-2627-0001"');
  });

  it("makes a printable page with a totals row, and escapes what was typed", () => {
    const html = registerHtml([row({ farm: "A & <B> Farm" })], "20-12-2026 to 20-12-2026");
    expect(html).toContain("Ready Bird Lifting Register");
    expect(html).toContain("A &amp; &lt;B&gt; Farm");
    expect(html).toContain("1 challan</td>");
  });
});
