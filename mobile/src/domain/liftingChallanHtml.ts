/**
 * The printed Lifting Challan, as the HTML the phone's own print and PDF tools take.
 *
 * Built from plain values so it can come from a draft on the phone or a posted challan read off
 * the server. Everything typed by a person is escaped; signatures are the stored strokes redrawn
 * as lines, so they print at the size of the box rather than the size of the screen they were
 * made on.
 */
import { kg, Stroke, totals, Weighment } from "./lifting";

export interface ChallanDoc {
  challanNo: string;
  status: string;
  date: string;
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
  remarks: string;
  birdsBefore: number | null;
  birdsAfter: number | null;
}

export const esc = (v: unknown): string =>
  String(v ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c] as string));

const when = (iso: string | null) => {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—"
    : d.toLocaleString("en-IN", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: true });
};

const clock = (iso: string) => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: true });
};

/** A signature as an inline SVG: one polyline per stroke, in the unit box. */
export function signatureSvg(strokes: Stroke[] | null): string {
  if (!strokes?.length) return `<div class="nosig">Not signed</div>`;
  const lines = strokes
    .filter((s) => s.length >= 2)
    .map((s) => `<polyline points="${s.map(([x, y]) => `${(+x).toFixed(3)},${(+y).toFixed(3)}`).join(" ")}"`
      + ` fill="none" stroke="#0f172a" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"`
      + ` vector-effect="non-scaling-stroke"/>`)
    .join("");
  return `<svg viewBox="0 0 1 1" preserveAspectRatio="none" class="sig">${lines}</svg>`;
}

export function challanHtml(doc: ChallanDoc): string {
  const t = totals(doc.weighments);
  const rows = doc.weighments.map((w) => `
    <tr><td>${w.serial}</td><td class="n">${w.birds}</td><td class="n">${esc(w.weight)}</td>
    <td>${w.source === "scale" ? "Scale" : "Manual"}</td><td>${esc(clock(w.capturedAt))}</td></tr>`).join("");
  const fact = (label: string, value: string) =>
    `<div class="f"><span>${esc(label)}</span><b>${esc(value) || "—"}</b></div>`;
  const stock = doc.birdsBefore == null ? "" : `
    <div class="box"><h3>Batch stock impact</h3>
      <div class="f"><span>Birds available before</span><b>${doc.birdsBefore.toLocaleString("en-IN")}</b></div>
      <div class="f"><span>This lifting</span><b>− ${t.birds.toLocaleString("en-IN")}</b></div>
      <div class="f"><span>Balance birds</span><b>${(doc.birdsAfter ?? 0).toLocaleString("en-IN")}</b></div>
    </div>`;
  return `<!doctype html><html><head><meta charset="utf-8"/>
<style>
  *{box-sizing:border-box} body{font-family:Arial,Helvetica,sans-serif;color:#0f172a;font-size:11px;margin:18px}
  h1{font-size:18px;margin:0} h2{font-size:12px;margin:2px 0 10px;color:#475569;font-weight:600}
  h3{font-size:11px;margin:0 0 6px;text-transform:uppercase;letter-spacing:.4px;color:#14532d}
  .head{display:flex;justify-content:space-between;border-bottom:2px solid #15803d;padding-bottom:8px;margin-bottom:10px}
  .tag{font-size:10px;background:#dcfce7;color:#14532d;padding:3px 8px;border-radius:10px;font-weight:700;align-self:flex-start}
  .grid{display:flex;flex-wrap:wrap;gap:8px} .box{border:1px solid #cbd5e1;border-radius:6px;padding:8px;flex:1 1 45%;min-width:200px}
  .f{display:flex;justify-content:space-between;gap:8px;padding:2px 0} .f span{color:#64748b} .f b{text-align:right}
  table{width:100%;border-collapse:collapse;margin-top:10px} th,td{border:1px solid #cbd5e1;padding:4px 6px;text-align:left}
  th{background:#f1f5f9;font-size:10px} .n{text-align:right} tfoot td{font-weight:700;background:#ecfdf5}
  .sigs{display:flex;gap:16px;margin-top:18px} .sigbox{flex:1} .sigbox .cap{color:#64748b;font-size:10px;margin-top:2px}
  .sig{width:100%;height:60px;border-bottom:1px solid #94a3b8;display:block} .nosig{height:60px;border-bottom:1px solid #94a3b8;color:#94a3b8;display:flex;align-items:flex-end}
  .remarks{margin-top:10px;color:#334155}
</style></head><body>
  <div class="head">
    <div><h1>Lifting Challan</h1><h2>Ready Bird Lifting · ${esc(doc.challanNo)}</h2></div>
    <span class="tag">${esc(doc.status)}</span>
  </div>
  <div class="grid">
    <div class="box"><h3>Challan</h3>${fact("Challan No.", doc.challanNo)}${fact("Date", doc.date)}
      ${fact("Farm", doc.farm)}${fact("Batch", doc.batch)}</div>
    <div class="box"><h3>Parties &amp; vehicle</h3>${fact("Farmer", doc.farmer)}${fact("Buyer", doc.buyer)}
      ${fact("Vehicle", doc.vehicle)}${fact("Driver", doc.driver)}${fact("Supervisor", doc.supervisor)}</div>
    <div class="box"><h3>Timings</h3>${fact("Lifting start", when(doc.liftStart))}${fact("Lifting end", when(doc.liftEnd))}
      ${fact("Vehicle out", when(doc.vehicleOut))}</div>
    ${stock}
  </div>
  <table>
    <thead><tr><th>Sl.</th><th class="n">Birds</th><th class="n">Weight (kg)</th><th>Source</th><th>Time</th></tr></thead>
    <tbody>${rows || `<tr><td colspan="5">No weighments</td></tr>`}</tbody>
    <tfoot><tr><td>Total</td><td class="n">${t.birds.toLocaleString("en-IN")}</td><td class="n">${esc(kg(t.weight))}</td>
      <td colspan="2">Average ${esc(t.average)} kg</td></tr></tfoot>
  </table>
  ${doc.remarks ? `<p class="remarks"><b>Remarks:</b> ${esc(doc.remarks)}</p>` : ""}
  <div class="sigs">
    <div class="sigbox">${signatureSvg(doc.supervisorSignature)}<div class="cap">Supervisor — ${esc(doc.supervisor)}</div></div>
    <div class="sigbox">${signatureSvg(doc.buyerSignature)}<div class="cap">Buyer / driver</div></div>
  </div>
</body></html>`;
}
