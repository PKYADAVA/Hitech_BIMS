import { acceptable, fileUrl, isImageFile } from "./files";

describe("Layer attachments", () => {
  it("takes pictures and PDFs, and nothing that a browser would run", () => {
    for (const ok of ["a.jpg", "a.JPEG", "a.png", "a.gif", "a.webp", "bill.PDF"]) expect(acceptable(ok)).toBe(true);
    for (const no of ["a.html", "a.svg", "a.exe", "a.heic", "a", "a.pdf.exe", "sheet.xlsx"]) expect(acceptable(no)).toBe(false);
  });

  it("takes Word and Excel only for a farm's papers", () => {
    expect(acceptable("lease.docx", true)).toBe(true);
    expect(acceptable("rates.xls", true)).toBe(true);
    expect(acceptable("run.exe", true)).toBe(false);
  });

  it("knows a picture from a document, even with a signed address", () => {
    expect(isImageFile("/media/x/photo.jpg?X-Amz-Signature=abc")).toBe(true);
    expect(isImageFile("report.pdf")).toBe(false);
  });

  it("finds a stored file on the server or in cloud storage", () => {
    expect(fileUrl("http://server:8000", "/media/layer/a.jpg")).toBe("http://server:8000/media/layer/a.jpg");
    expect(fileUrl("http://server:8000", "media/a.jpg")).toBe("http://server:8000/media/a.jpg");
    expect(fileUrl("http://server:8000", "https://cdn.example.com/a.jpg")).toBe("https://cdn.example.com/a.jpg");
  });
});
