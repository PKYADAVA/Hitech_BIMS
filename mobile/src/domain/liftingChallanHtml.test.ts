import { challanHtml, ChallanDoc, esc, ROWS_PER_SHEET, signatureSvg } from "./liftingChallanHtml";

const doc = (over: Partial<ChallanDoc> = {}): ChallanDoc => ({
  challanNo: "BL-2026-000123", status: "Posted", date: "2026-12-20", farm: "Yadav Farm", batch: "B-1", shed: "Shed 2",
  farmer: "S. Yadav", buyer: "Metro Poultry", vehicle: "UP45 AT 0563", driver: "Ramu", supervisor: "R. Verma",
  weighments: [
    { serial: 1, birds: 15, weight: "35.250", source: "manual", capturedAt: "2026-12-20T05:00:00Z" },
    { serial: 2, birds: 15, weight: "34.150", source: "scale", capturedAt: "2026-12-20T05:01:00Z" },
  ],
  liftStart: null, liftEnd: null, vehicleOut: null,
  supervisorSignature: [[[0.1, 0.2], [0.5, 0.6]]], buyerSignature: null, remarks: "", birdsBefore: 1000, birdsAfter: 970,
  ...over,
});

const rows = (n: number): ChallanDoc["weighments"] =>
  Array.from({ length: n }, (_, i) => ({ serial: i + 1, birds: 20, weight: "40.000", source: "manual" as const, capturedAt: "2026-12-20T05:00:00Z" }));

describe("the printed challan — the website's pink form", () => {
  it("has the same title, headings and boxes as the website's sheet", () => {
    const html = challanHtml(doc());
    for (const text of ["Ready Bird Delivery Challan", "Challan No.", "Weighment Supervisor", "Total Entries", "Total Birds",
      "Total Weight (Kg)", "Average Weight (Kg)", "Rate per Kg", "Balance Birds", "Balance Feed Stock",
      "Lifting Start", "Lifting End", "Vehicle Out", "Farmer's Signature", "Buyer's Signature", "Supervisor's Signature"]) {
      expect(html).toContain(text);
    }
  });

  it("carries the totals and the balance the screens show", () => {
    const html = challanHtml(doc());
    expect(html).toContain("BL-2026-000123");
    expect(html).toContain("<strong>69.400</strong>");
    expect(html).toContain("<strong>2.313</strong>");       // 69.4 / 30
    expect(html).toContain("<b>Balance Birds</b> 970");
    expect(html).toContain("20-12-2026");                    // dates as the website prints them
  });

  it("always shows sixty lines a sheet, filled or not, in two halves", () => {
    const html = challanHtml(doc());
    expect((html.match(/<tr><td class="sl">/g) ?? []).length).toBe(ROWS_PER_SHEET);
    expect((html.match(/<table>/g) ?? []).length).toBe(2);
  });

  it("continues on a second sheet after sixty weighments, totals on the last", () => {
    const html = challanHtml(doc({ weighments: rows(65) }));
    expect((html.match(/<div class="sheet">/g) ?? []).length).toBe(2);
    expect(html).toContain("Sheet 1 of 2");
    expect(html).toContain("Continued on the next sheet.");
    expect((html.match(/<div class="totals">/g) ?? []).length).toBe(1);
    expect(html).toContain("<strong>1300</strong>");
  });

  it("marks anything not yet posted as a preview, as the website does", () => {
    expect(challanHtml(doc({ status: "Draft" }))).toContain("PREVIEW");
    expect(challanHtml(doc())).not.toContain("PREVIEW");
  });

  it("escapes what people typed", () => {
    const html = challanHtml(doc({ driver: `<script>alert("x")</script>`, remarks: "a & b" }));
    expect(html).not.toContain("<script>");
    expect(html).toContain("&lt;script&gt;");
    expect(html).toContain("a &amp; b");
  });

  it("draws a signature, or says it was signed on paper, or leaves the box empty", () => {
    expect(challanHtml(doc())).toContain("<polyline");
    expect(challanHtml(doc({ paperSignatures: ["buyer"] }))).toContain("Signed on paper");
    expect(challanHtml(doc({ buyerSignature: null, paperSignatures: [] }))).not.toContain("Signed on paper");
  });

  it("scales a signature into the 170 x 54 box", () => {
    const svg = signatureSvg([[[0.1, 0.2], [0.5, 0.6]]]);
    expect(svg).toContain('viewBox="0 0 170 54"');
    expect(svg).toContain("17.0,10.8 85.0,32.4");
    expect(signatureSvg(null)).toBe("");
    expect(signatureSvg([])).toBe("");
  });

  it("escapes quotes", () => {
    expect(esc(`"'`)).toBe("&quot;&#39;");
  });
});
