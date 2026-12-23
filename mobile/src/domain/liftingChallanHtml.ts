/**
 * The printed Ready Bird Delivery Challan, as the HTML the phone's own print and PDF tools take.
 *
 * This is the phone's copy of the website's pink form (broiler/templates/lifting_print.html) and is
 * used only when the server's own sheet cannot be fetched — a lifting that has never left the phone,
 * unsynced changes, or no signal. With a signal and a challan the server holds, the phone prints the
 * server's page itself (see challanSheet in screens/lifting/doc.ts), so the two cannot differ. Keep
 * this layout in step with that template: same sixty lines a sheet in two halves, same totals,
 * balances and signature boxes.
 *
 * Built from plain values so it can come from a draft on the phone or a challan read off the
 * server. Everything typed by a person is escaped; signatures are the stored strokes redrawn as
 * lines.
 */
import { Stroke, totals, Weighment } from "./lifting";

export const ROWS_PER_SHEET = 60;

export interface ChallanDoc {
  challanNo: string;
  status: string;
  date: string;
  /** The company's name for the head of the form; the website's own default when none is known. */
  company?: string;
  branch?: string;
  farm: string;
  batch: string;
  shed: string;
  farmer: string;
  buyer: string;
  vehicle: string;
  driver: string;
  supervisor: string;
  weighments: Pick<Weighment, "serial" | "birds" | "weight" | "source" | "capturedAt">[];
  liftStart: string | null;
  liftEnd: string | null;
  vehicleOut: string | null;
  supervisorSignature: Stroke[] | null;
  buyerSignature: Stroke[] | null;
  farmerSignature?: Stroke[] | null;
  /** Who signed the paper form instead: any of "farmer", "buyer", "supervisor". */
  paperSignatures?: string[];
  remarks: string;
  birdsBefore: number | null;
  birdsAfter: number | null;
  /** When it was printed; now when left out. */
  printedAt?: Date;
}

export const esc = (v: unknown): string =>
  String(v ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c] as string));

const pad = (n: number) => String(n).padStart(2, "0");

/** 2026-12-20 -> 20-12-2026, as the website prints dates. */
const dmy = (iso: string) => {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso ?? "");
  return m ? `${m[3]}-${m[2]}-${m[1]}` : String(iso ?? "");
};

/** A moment as the website prints it: 20-12-2026 14:05 (empty when not set). */
const stamp = (when: string | Date | null) => {
  if (!when) return "";
  const d = new Date(when);
  return Number.isNaN(d.getTime()) ? ""
    : `${pad(d.getDate())}-${pad(d.getMonth() + 1)}-${d.getFullYear()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
};

/** A signature as the form draws it: a 170 x 54 box with one polyline per stroke. Empty when unsigned. */
export function signatureSvg(strokes: Stroke[] | null, width = 170, height = 54): string {
  const lines = (strokes ?? [])
    .filter((s) => s.length >= 2)
    .map((s) => `<polyline points="${s.map(([x, y]) => `${(+x * width).toFixed(1)},${(+y * height).toFixed(1)}`).join(" ")}"`
      + ` fill="none" stroke="#1e3a8a" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>`)
    .join("");
  return lines ? `<svg width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">${lines}</svg>` : "";
}

export function challanHtml(doc: ChallanDoc): string {
  const t = totals(doc.weighments);
  const byNo = new Map(doc.weighments.map((w) => [w.serial, w]));
  const lastSerial = doc.weighments.reduce((n, w) => Math.max(n, w.serial), 0);
  const sheets = Math.max(1, Math.ceil(lastSerial / ROWS_PER_SHEET));
  const preview = doc.status.toLowerCase() !== "posted";
  const paper = new Set(doc.paperSignatures ?? []);
  const printedAt = stamp(doc.printedAt ?? new Date());
  const half = ROWS_PER_SHEET / 2;

  const line = (no: number) => {
    const w = byNo.get(no);
    return `<tr><td class="sl">${no}</td><td class="n">${w ? w.birds : ""}</td><td class="n">${w ? esc(w.weight) : ""}</td></tr>`;
  };
  const table = (from: number) => `<table>
      <thead><tr><th>Sl.</th><th>No. of Birds</th><th>Weight (Kg)</th></tr></thead>
      <tbody>${Array.from({ length: half }, (_, i) => line(from + i)).join("")}</tbody>
    </table>`;
  const sig = (strokes: Stroke[] | null | undefined, who: string, label: string) => {
    const drawn = signatureSvg(strokes ?? null);
    const body = drawn || (paper.has(who) ? `<span class="paper">Signed on paper</span>` : "");
    return `<div class="sig">${body}${label}</div>`;
  };
  const meta = (label: string, value: string) => `<div><b>${label}</b> ${esc(value)}</div>`;
  const farmBatch = doc.batch ? `${doc.farm} / ${doc.batch}` : doc.farm;

  const pages = Array.from({ length: sheets }, (_, p) => {
    const start = p * ROWS_PER_SHEET + 1;
    const last = p === sheets - 1;
    return `
<div class="sheet">
  ${preview ? `<div class="mark">PREVIEW</div>` : ""}
  <div class="head">
    <div class="co">${esc(doc.company || "Hi Tech Farms")}</div>
    <h1>Ready Bird Delivery Challan</h1>
  </div>
  ${sheets > 1 ? `<div class="cont">Sheet ${p + 1} of ${sheets}${p ? " — continued" : ""}</div>` : ""}
  <div class="meta">
    ${meta("Challan No.", doc.challanNo)}${meta("Date", dmy(doc.date))}${meta("Branch", doc.branch ?? "")}
    ${meta("Farm", farmBatch)}${meta("Farmer", doc.farmer)}${meta("Buyer", doc.buyer)}
    ${meta("Vehicle No.", doc.vehicle)}${meta("Driver", doc.driver)}${meta("Weighment Supervisor", doc.supervisor)}
  </div>
  <div class="grid">${table(start)}${table(start + half)}</div>
  ${last ? `
  <div class="totals">
    <div><small>Total Entries</small><strong>${t.rows}</strong></div>
    <div><small>Total Birds</small><strong>${t.birds}</strong></div>
    <div><small>Total Weight (Kg)</small><strong>${esc(t.weight)}</strong></div>
    <div><small>Average Weight (Kg)</small><strong>${esc(t.average)}</strong></div>
  </div>
  <div class="foot">
    <div><b>Rate per Kg</b></div>
    <div><b>Balance Birds</b> ${doc.birdsAfter == null ? "" : doc.birdsAfter}</div>
    <div><b>Balance Feed Stock</b></div>
    <div><b>Lifting Start</b> ${stamp(doc.liftStart)}</div>
    <div><b>Lifting End</b> ${stamp(doc.liftEnd)}</div>
    <div><b>Vehicle Out</b> ${stamp(doc.vehicleOut)}</div>
  </div>
  ${doc.remarks ? `<div class="foot"><div style="grid-column: span 3"><b>Remarks</b> ${esc(doc.remarks)}</div></div>` : ""}
  <div class="sigs">
    ${sig(doc.farmerSignature, "farmer", "Farmer's Signature")}
    ${sig(doc.buyerSignature, "buyer", "Buyer's Signature")}
    ${sig(doc.supervisorSignature, "supervisor", "Supervisor's Signature")}
  </div>` : `<div class="note">Continued on the next sheet.</div>`}
  <div class="note">Printed ${printedAt}</div>
</div>`;
  }).join("");

  return `<!doctype html><html><head><meta charset="utf-8"/>
<title>Ready Bird Delivery Challan — ${esc(doc.challanNo)}</title>
<style>
  @page { size: A4 portrait; margin: 8mm; }
  * { box-sizing: border-box; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  body { font-family: Arial, Helvetica, sans-serif; margin: 0; color: #3b1020; font-size: 11px; background: #fff; }
  .sheet { position: relative; padding: 14px 16px; background: #fbd5e0; page-break-after: always; break-after: page; }
  .sheet:last-child { page-break-after: auto; break-after: auto; }
  .mark { position: absolute; top: 46%; left: 0; right: 0; text-align: center; font-size: 74px; font-weight: 800;
    color: rgba(190, 18, 60, .13); transform: rotate(-24deg); letter-spacing: 6px; }
  .head { text-align: center; border-bottom: 2px solid #9f1239; padding-bottom: 6px; }
  .head .co { font-size: 22px; font-weight: 800; color: #9f1239; letter-spacing: .02em; }
  .head h1 { font-size: 14px; margin: 5px 0 0; letter-spacing: .08em; text-transform: uppercase; }
  .meta { display: grid; grid-template-columns: 1.1fr 1fr 1fr; gap: 5px 14px; margin: 8px 0 6px; }
  .meta div { border-bottom: 1px dotted #9f1239; padding: 2px 0; min-height: 18px; }
  .meta b { font-size: 9px; text-transform: uppercase; color: #7a1633; margin-right: 4px; }
  .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
  table { border-collapse: collapse; width: 100%; }
  th, td { border: 1px solid #9f1239; padding: 0 4px; height: 19px; font-size: 11px; }
  th { background: #f6a9bf; font-size: 10px; text-transform: uppercase; }
  td.n { text-align: right; }
  td.sl { text-align: center; width: 32px; color: #7a1633; }
  .totals { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin: 8px 0; }
  .totals div { border: 1.5px solid #9f1239; background: #fde8ef; text-align: center; padding: 4px 2px; }
  .totals small { display: block; font-size: 9px; text-transform: uppercase; color: #7a1633; }
  .totals strong { font-size: 15px; }
  .foot { display: grid; grid-template-columns: repeat(3, 1fr); gap: 5px 14px; margin: 6px 0; }
  .foot div { border-bottom: 1px dotted #9f1239; padding: 2px 0; min-height: 19px; }
  .foot b { font-size: 9px; text-transform: uppercase; color: #7a1633; margin-right: 4px; }
  .sigs { display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; margin-top: 70px; }
  .sig { border-top: 1.5px solid #3b1020; text-align: center; padding-top: 2px; font-size: 10px; height: 76px; position: relative; }
  .sig svg { position: absolute; left: 50%; top: -58px; margin-left: -85px; }
  .sig .paper { position: absolute; left: 0; right: 0; top: -30px; font-style: italic; color: #7a1633; }
  .cont { text-align: right; font-size: 10px; color: #7a1633; }
  .note { font-size: 9px; color: #7a1633; margin-top: 6px; text-align: center; }
  @media print { .sheet { height: 281mm; } }
</style></head><body>${pages}
</body></html>`;
}
