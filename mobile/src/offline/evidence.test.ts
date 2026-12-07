import {
  EVIDENCE_HEADER, MAX_EVIDENCE_FILES, buildEvidenceHeader, isSha256, toHex,
} from "./evidence";

const H = (c: string) => c.repeat(64);

describe("toHex", () => {
  it("writes bytes as lower-case, zero-padded hex", () => {
    expect(toHex(new Uint8Array([0, 1, 15, 16, 255]))).toBe("00010f10ff");
  });

  it("accepts an ArrayBuffer, which is what the crypto module returns", () => {
    expect(toHex(new Uint8Array([171, 205]).buffer)).toBe("abcd");
  });
});

describe("isSha256", () => {
  it("accepts 64 lower-case hex characters", () => {
    expect(isSha256(H("a"))).toBe(true);
  });

  it("refuses anything else", () => {
    expect(isSha256("abc")).toBe(false);
    expect(isSha256(H("A"))).toBe(false);          // upper case is not what we emit
    expect(isSha256(H("g"))).toBe(false);
    expect(isSha256(undefined)).toBe(false);
    expect(isSha256(123)).toBe(false);
  });
});

describe("buildEvidenceHeader", () => {
  it("is named X-Evidence", () => {
    expect(EVIDENCE_HEADER).toBe("X-Evidence");
  });

  it("describes a photo that has a checksum", () => {
    const v = buildEvidenceHeader([
      { field: "mort_image", name: "a.jpg", sha256: H("1"), size: 1234, captured_at: "2026-12-06T10:00:00Z" },
    ]);
    expect(JSON.parse(v!)).toEqual([
      { f: "mort_image", n: "a.jpg", h: H("1"), s: 1234, t: "2026-12-06T10:00:00Z" },
    ]);
  });

  it("returns null when there is nothing worth sending", () => {
    expect(buildEvidenceHeader([])).toBeNull();
    // A name with no checksum adds bytes and no evidence.
    expect(buildEvidenceHeader([{ field: "x", name: "a.jpg" }])).toBeNull();
  });

  it("skips a photo whose checksum is malformed, but keeps the others", () => {
    const v = buildEvidenceHeader([
      { field: "a", sha256: "not-a-hash" },
      { field: "b", sha256: H("2") },
    ]);
    expect(JSON.parse(v!).map((x: { f: string }) => x.f)).toEqual(["b"]);
  });

  it("describes at most the first MAX_EVIDENCE_FILES photos", () => {
    const files = Array.from({ length: MAX_EVIDENCE_FILES + 5 }, (_, i) =>
      ({ field: `f${i}`, sha256: H("3") }));
    expect(JSON.parse(buildEvidenceHeader(files)!)).toHaveLength(MAX_EVIDENCE_FILES);
  });

  it("drops file names first when the header would be too long", () => {
    const longName = "n".repeat(400);
    const files = Array.from({ length: 12 }, (_, i) =>
      ({ field: `f${i}`, name: longName, sha256: H("4") }));
    const v = buildEvidenceHeader(files)!;
    expect(v.length).toBeLessThanOrEqual(3500);
    const parsed = JSON.parse(v);
    expect(parsed.length).toBeGreaterThan(0);
    expect(parsed[0].n).toBeUndefined();
    expect(parsed[0].h).toBe(H("4"));
  });

  it("stays within the header limit even without names", () => {
    const files = Array.from({ length: 12 }, (_, i) =>
      ({ field: "f".repeat(300) + i, sha256: H("5") }));
    expect(buildEvidenceHeader(files)!.length).toBeLessThanOrEqual(3500);
  });

  it("escapes non-ASCII text, which an HTTP header cannot carry", () => {
    const v = buildEvidenceHeader([{ field: "p", name: "फोटो.jpg", sha256: H("6") }])!;
    expect(/^[\x20-\x7e]*$/.test(v)).toBe(true);
    expect(JSON.parse(v)[0].n).toBe("फोटो.jpg");
  });
});
