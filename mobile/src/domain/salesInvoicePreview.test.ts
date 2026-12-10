import { emptyLine } from "./salesInvoice";
import { esc, invoiceSheet, printPage } from "./salesInvoicePreview";

const company = { name: "Hi Tech Farms", address: "Plot 1\nGorakhpur", mobile: "9000000000",
  email: "a@b.co", gstin: "09ABCDE1234F1Z5", pan: "ABCDE1234F" };
const bank = { name: "SBI", account_no: "123", ifsc: "SBIN0001", branch: "Main" };
const line = { ...emptyLine(), item: "7", quantity: "10", rate: "100", discount_percent: "10", gst_percent: "5",
  hsn_sac: "2309", uom: "Bag" };

const build = (over: Record<string, unknown> = {}) => invoiceSheet({
  company, bank, printBank: true, invoiceNo: "INV-0001",
  head: { transaction_type: "Sales Invoice", date: "2026-12-10", other_charges_amount: "", gstin: "09X",
    billing_address: "12 Mill Road", shipping_address: "Depot, Basti" },
  customerName: "Sample Customer", lines: [line],
  itemOf: () => ({ code: "ITM-7", name: "Starter Feed" }), termsText: "Pay in 7 days", ...over,
} as Parameters<typeof invoiceSheet>[0]);

describe("invoiceSheet", () => {
  it("draws the form's figures the way the web preview does", () => {
    const { body } = build();
    expect(body).toContain("TAX INVOICE");
    expect(body).toContain("INV-0001");
    expect(body).toContain("Starter Feed");
    // 10 x 100 less 10% = 900.00 taxable, 5% GST = 45.00, amount 945.00.
    expect(body).toContain("<td class=\"r\">900.00</td>");
    expect(body).toContain("<td class=\"r\">45.00</td>");
    expect(body).toContain("<td class=\"r\">945.00</td>");
    expect(body).toContain("₹ 945.00");
    expect(body).toContain("Nine Hundred Forty Five Only");
  });

  it("shows the bank box only when the invoice prints it", () => {
    expect(build().body).toContain("Bank Details");
    expect(build({ printBank: false }).body).not.toContain("Bank Details");
  });

  it("says so when there are no items", () => {
    expect(build({ lines: [emptyLine()] }).body).toContain("No items");
  });

  it("escapes what a person typed, so a name cannot break the page", () => {
    const { body } = build({ customerName: "<b>Bad</b> & Co" });
    expect(body).toContain("&lt;b&gt;Bad&lt;/b&gt; &amp; Co");
    expect(esc('a"b')).toBe("a&quot;b");
  });

  it("keeps the company's address line breaks", () => {
    expect(build().body).toContain("Plot 1<br>Gorakhpur");
  });
});

describe("printPage", () => {
  it("wraps the sheet so the print screen can read it back", () => {
    const page = printPage("Invoice INV-0001", ".x{}", "<p>hi</p>");
    expect(page).toContain("<title>Invoice INV-0001</title>");
    expect(page).toContain("kind: 'sheet'");
    expect(page).toContain("<p>hi</p>");
  });
});
