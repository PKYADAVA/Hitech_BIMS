import { InvoiceLine, invoiceTotals, lineFigures, amountInWords } from "./salesInvoice";

/**
 * The Tax Invoice the web's Preview button draws from the form, built here as one
 * page the phone can show, print or share. Everything on it is what the form holds
 * now, so a draft can be looked over before it is saved.
 */

export interface InvoicePreviewInput {
  company: { name: string; address: string; mobile: string; email: string; gstin: string; pan: string };
  bank: { name: string; account_no: string; ifsc: string; branch: string };
  printBank: boolean;
  invoiceNo: string;
  head: Record<string, string>;
  customerName: string;
  lines: InvoiceLine[];
  /** An item's code and name, by the id the line holds. */
  itemOf: (id: string) => { code: string; name: string };
  termsText: string;
}

export const esc = (value: unknown): string =>
  String(value ?? "")
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

const inr = (n: number) => n.toFixed(2);
const rupee = (n: number) => `₹ ${inr(n)}`;
const multiline = (value: unknown) => esc(value).replace(/\n/g, "<br>");

const STYLES = `
.inv { font-size: 11px; color: #111; padding: 12px; }
.inv h3 { margin: 0 0 2px; font-size: 16px; }
.inv-head { display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 2px solid #111; padding-bottom: 6px; }
.inv-title { font-size: 18px; font-weight: 800; letter-spacing: 1px; }
.inv-details, .inv-parties, .inv-bottom { display: flex; gap: 12px; margin-top: 8px; }
.inv-details > div, .inv-parties > div, .inv-bottom > div { flex: 1; }
.inv-details div div { margin: 1px 0; }
.inv-parties > div { border: 1px solid #999; padding: 6px; min-height: 60px; }
table.inv-items { width: 100%; border-collapse: collapse; margin-top: 10px; }
.inv-items th, .inv-items td { border: 1px solid #999; padding: 3px 4px; font-size: 10px; }
.inv-items th { background: #eef1f5; }
.inv-items .r { text-align: right; }
.inv-foot { display: flex; justify-content: space-between; gap: 12px; margin-top: 8px; }
.inv-words { flex: 1; }
table.inv-totals { border-collapse: collapse; min-width: 220px; }
.inv-totals td { border: 1px solid #999; padding: 3px 6px; }
.inv-totals td + td { text-align: right; }
.inv-totals .grand td { font-weight: 800; background: #eef1f5; }
.inv-sign { text-align: right; }
.sign-line { margin-top: 36px; border-top: 1px solid #111; padding-top: 2px; }
`;

/** The invoice's own markup and styles, ready for the page shell. */
export function invoiceSheet(input: InvoicePreviewInput): { styles: string; body: string } {
  const { company, bank, head, lines } = input;
  const totals = invoiceTotals(lines, head.other_charges_amount);
  const filled = lines.filter((line) => line.item);
  const rows = filled.map((line, index) => {
    const { taxable, gst, amount } = lineFigures(line);
    const item = input.itemOf(line.item);
    return `<tr><td>${index + 1}</td><td>${esc(item.code)}</td><td>${esc(item.name)}</td>`
      + `<td>${esc(line.hsn_sac)}</td><td>${esc(line.uom)}</td>`
      + `<td class="r">${esc(line.quantity)}</td><td class="r">${esc(line.free_qty)}</td>`
      + `<td class="r">${esc(line.rate)}</td><td class="r">${esc(line.discount_percent)}</td>`
      + `<td class="r">${inr(taxable)}</td><td class="r">${esc(line.gst_percent)}</td>`
      + `<td class="r">${inr(gst)}</td><td class="r">${inr(amount)}</td></tr>`;
  }).join("") || `<tr><td colspan="13" style="text-align:center">No items</td></tr>`;

  const detail = (label: string, value: unknown) => `<div><b>${label}:</b> ${esc(value)}</div>`;
  const body = `
<div class="inv">
  <div class="inv-head">
    <div>
      <h3>${esc(company.name)}</h3>
      <div>${multiline(company.address)}</div>
      <div>Mobile: ${esc(company.mobile)} | Email: ${esc(company.email)}</div>
      <div>GSTIN: ${esc(company.gstin)} | PAN: ${esc(company.pan)}</div>
    </div>
    <div class="inv-title">TAX INVOICE</div>
  </div>
  <div class="inv-details">
    <div>
      ${detail("Transaction Type", head.transaction_type)}
      ${detail("Invoice No", input.invoiceNo)}
      ${detail("Invoice Date", head.date)}
      ${detail("Reference No", head.reference_no)}
      ${detail("Reference Date", head.reference_date)}
      ${detail("Sales Person", head.sales_person)}
    </div>
    <div>
      ${detail("Place of Supply", head.place_of_supply)}
      ${detail("E-Way Bill", head.eway_bill_no)}
      ${detail("Payment Terms", head.payment_terms)}
      ${detail("Due Date", head.due_date)}
      ${detail("Transportation", head.transportation)}
      ${detail("Vehicle No", head.vehicle_no)}
      ${detail("Remarks", head.remarks)}
    </div>
  </div>
  <div class="inv-parties">
    <div><b>Bill To</b><br>${esc(input.customerName)}<br>GSTIN: ${esc(head.gstin)}<br>${multiline(head.billing_address)}</div>
    <div><b>Ship To</b><br>${multiline(head.shipping_address)}</div>
  </div>
  <table class="inv-items">
    <thead><tr><th>#</th><th>Item Code</th><th>Item Name</th><th>HSN</th><th>UOM</th><th>Qty</th><th>Free</th><th>Rate</th><th>Disc%</th><th>Taxable</th><th>GST%</th><th>GST Amt</th><th>Amount</th></tr></thead>
    <tbody>${rows}</tbody>
  </table>
  <div class="inv-foot">
    <div class="inv-words"><b>Amount in Words:</b> ${totals.grand > 0 ? esc(amountInWords(totals.grand)) : ""}</div>
    <table class="inv-totals">
      <tr><td>Total Before Tax</td><td>${rupee(totals.before)}</td></tr>
      <tr><td>Total GST</td><td>${rupee(totals.gst)}</td></tr>
      <tr><td>Other Charges</td><td>${rupee(totals.other)}</td></tr>
      <tr><td>Round Off</td><td>${rupee(totals.roundOff)}</td></tr>
      <tr class="grand"><td>Grand Total</td><td>${rupee(totals.grand)}</td></tr>
    </table>
  </div>
  <div class="inv-bottom">
    <div><b>Terms &amp; Conditions</b><br>${multiline(input.termsText)}</div>
    ${input.printBank
      ? `<div><b>Bank Details</b><br>Bank: ${esc(bank.name)}<br>A/c: ${esc(bank.account_no)}<br>IFSC: ${esc(bank.ifsc)}<br>Branch: ${esc(bank.branch)}</div>`
      : ""}
    <div class="inv-sign">For ${esc(company.name)}<div class="sign-line">Authorised Signatory</div></div>
  </div>
</div>`;
  return { styles: STYLES, body };
}

/**
 * The page the phone's print screen shows: the same shell the server wraps its
 * print pages in, which tells the app the finished sheet so it can print or share it.
 */
export function printPage(title: string, styles: string, body: string): string {
  return `<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=832">
<title>${esc(title)}</title>
<style id="sheet">
@page { size: A4; margin: 1.5cm; }
body { margin: 0; background: #fff; font-family: Arial, Helvetica, sans-serif; }
#doc { width: 800px; background: #fff; }
@media print { #doc { width: 100%; } }
${styles}
</style></head><body>
<div id="doc">${body}</div>
<script src="https://cdnjs.cloudflare.com/ajax/libs/html2canvas/1.4.1/html2canvas.min.js" async></script>
<script>
(function () {
  var doc = document.getElementById('doc');
  function tell(message) {
    if (window.ReactNativeWebView) window.ReactNativeWebView.postMessage(JSON.stringify(message));
  }
  tell({ kind: 'sheet', html: '<!DOCTYPE html><html><head><meta charset="utf-8"><style>'
    + document.getElementById('sheet').textContent + '</style></head><body>' + doc.outerHTML + '</body></html>' });
  window.sendImage = function () {
    if (!window.html2canvas) { tell({ kind: 'failed' }); return; }
    window.html2canvas(doc, { scale: 2, backgroundColor: '#ffffff', useCORS: true })
      .then(function (canvas) { tell({ kind: 'image', data: canvas.toDataURL('image/png').split(',')[1] }); })
      .catch(function () { tell({ kind: 'failed' }); });
  };
})();
</script></body></html>`;
}
