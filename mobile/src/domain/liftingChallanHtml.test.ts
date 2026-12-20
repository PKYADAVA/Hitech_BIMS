import { challanHtml, ChallanDoc, esc, signatureSvg } from "./liftingChallanHtml";

const doc = (over: Partial<ChallanDoc> = {}): ChallanDoc => ({
  challanNo: "BL-2026-000123", status: "Posted", date: "2026-12-20", farm: "Yadav Farm", batch: "B-1", shed: "Shed 2",
  farmer: "S. Yadav", buyer: "Metro Poultry", vehicle: "UP45 AT 0563", driver: "Ramu", supervisor: "R. Verma",
  weighments: [
    { serial: 1, birds: 15, weight: "35.250", source: "manual", capturedAt: "2026-12-20T05:00:00Z" },
    { serial: 2, birds: 15, weight: "34.150", source: "scale", capturedAt: "2026-12-20T05:01:00Z" },
  ],
  liftStart: "2026-12-20T05:00:00Z", liftEnd: "2026-12-20T06:00:00Z", vehicleOut: null,
  supervisorSignature: [[[0.1, 0.2], [0.5, 0.6]]], buyerSignature: null, remarks: "", birdsBefore: 1000, birdsAfter: 970,
  ...over,
});

describe("the printed challan", () => {
  it("carries the totals the screens show", () => {
    const html = challanHtml(doc());
    expect(html).toContain("BL-2026-000123");
    expect(html).toContain("69.400");                       // total weight
    expect(html).toContain("Average 2.313 kg");             // 69.4 / 30
    expect(html).toContain("970");                          // balance birds
  });
  it("escapes what people typed", () => {
    const html = challanHtml(doc({ driver: `<script>alert("x")</script>`, remarks: "a & b" }));
    expect(html).not.toContain("<script>");
    expect(html).toContain("&lt;script&gt;");
    expect(html).toContain("a &amp; b");
  });
  it("prints an unsigned box when nobody signed", () => {
    expect(signatureSvg(null)).toContain("Not signed");
    expect(signatureSvg([])).toContain("Not signed");
  });
  it("redraws a signature as lines in the unit box", () => {
    const svg = signatureSvg([[[0.1, 0.2], [0.5, 0.6]]]);
    expect(svg).toContain('viewBox="0 0 1 1"');
    expect(svg).toContain("0.100,0.200 0.500,0.600");
  });
  it("leaves the stock panel off when the figures were never known", () => {
    expect(challanHtml(doc({ birdsBefore: null }))).not.toContain("Batch stock impact");
  });
  it("escapes quotes", () => {
    expect(esc(`"'`)).toBe("&quot;&#39;");
  });
});
