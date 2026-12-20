import { esc } from "./liftingChallanHtml";
import { statusLabel } from "./lifting";

/**
 * The lifting register as a document — the website's Print, PDF and CSV buttons. The columns are the
 * website's table: Date, Challan No., Farm, Batch, Buyer, Vehicle, Birds, Weight, Avg, Status, Bird Sale.
 */
export interface ExportRow {
  date: string;
  challanNo: string;
  farm: string;
  batch: string;
  buyer: string;
  vehicle: string;
  birds: number;
  weight: string;
  status: string;
  birdSale: string;
}

const HEAD = ["Date", "Challan No.", "Farm", "Batch", "Buyer", "Vehicle", "Birds", "Weight (Kg)", "Avg (Kg)", "Status", "Bird Sale"];

const dmy = (iso: string) => (/^\d{4}-\d{2}-\d{2}/.test(iso) ? iso.slice(0, 10).split("-").reverse().join("-") : iso);
const avg = (r: ExportRow) => (r.birds ? (Number(r.weight) / r.birds).toFixed(3) : "0.000");
const sale = (r: ExportRow) => r.birdSale || (r.status === "posted" ? "Not invoiced" : "");

/** Cancelled challans took no birds, so they are listed but not added up. */
export function registerTotals(rows: ExportRow[]) {
  const live = rows.filter((r) => r.status !== "cancelled");
  return {
    count: rows.length,
    birds: live.reduce((n, r) => n + r.birds, 0),
    weight: live.reduce((n, r) => n + Number(r.weight || 0), 0).toFixed(3),
  };
}

const cell = (v: string | number) => `"${String(v).replace(/"/g, '""')}"`;

export function registerCsv(rows: ExportRow[]): string {
  const body = rows.map((r) => [
    dmy(r.date), r.challanNo, r.farm, r.batch, r.buyer, r.vehicle, r.birds, r.weight, avg(r), statusLabel(r.status), sale(r),
  ].map(cell).join(","));
  return [HEAD.map(cell).join(","), ...body].join("\r\n") + "\r\n";
}

export function registerHtml(rows: ExportRow[], subtitle: string): string {
  const t = registerTotals(rows);
  const tr = rows.map((r) => `<tr><td>${esc(dmy(r.date))}</td><td>${esc(r.challanNo)}</td><td>${esc(r.farm)}</td>
    <td>${esc(r.batch)}</td><td>${esc(r.buyer)}</td><td>${esc(r.vehicle)}</td><td class="n">${r.birds}</td>
    <td class="n">${esc(r.weight)}</td><td class="n">${avg(r)}</td><td>${esc(statusLabel(r.status))}</td><td>${esc(sale(r))}</td></tr>`).join("");
  return `<!doctype html><html><head><meta charset="utf-8"><style>
    body { font-family: Arial, sans-serif; font-size: 9px; color: #111; margin: 14px; }
    h1 { font-size: 15px; margin: 0 0 2px; } .sub { color: #555; margin-bottom: 8px; }
    table { border-collapse: collapse; width: 100%; } th, td { border: 1px solid #999; padding: 3px 4px; text-align: left; }
    th { background: #15803d; color: #fff; } td.n, th.n { text-align: right; }
    tfoot td { font-weight: bold; background: #f1f5f9; }
  </style></head><body>
    <h1>Ready Bird Lifting Register</h1><div class="sub">${esc(subtitle)}</div>
    <table><thead><tr>${HEAD.map((h, i) => `<th${[6, 7, 8].includes(i) ? ' class="n"' : ""}>${esc(h)}</th>`).join("")}</tr></thead>
    <tbody>${tr}</tbody>
    <tfoot><tr><td colspan="6">${t.count} challan${t.count === 1 ? "" : "s"}</td><td class="n">${t.birds}</td>
      <td class="n">${esc(t.weight)}</td><td class="n">${t.birds ? (Number(t.weight) / t.birds).toFixed(3) : "0.000"}</td><td colspan="2"></td></tr></tfoot>
    </table></body></html>`;
}
