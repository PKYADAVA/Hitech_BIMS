import { Row } from "@/api/types";
import { formatDate, isEmpty } from "@/utils/format";
import type { CardView } from "./catalog";

const text = (value: unknown) => (isEmpty(value) ? "" : String(value));

type Filed = { url?: string; label?: string; kind?: string };
/** What is pictured on a list; identity and bank papers are left to View. */
const PICTURED = ["photo", "farmer_photo"];

/** One visit on Farm Location & Photos: the web register's columns. */
export function farmCaptureCard(r: Row): CardView {
  const files = (Array.isArray(r.files) ? r.files : []) as Filed[];
  const pinned = !isEmpty(r.latitude) && !isEmpty(r.longitude);
  const photos = files.filter((f) => f.kind === "photo").length;

  const fields: [label: string, value: string][] = [
    ["Farm", text(r.farm_label)],
    ["Farmer", text(r.farmer_label)],
    ["Branch", text(r.branch_label)],
    ["Geo Position", pinned ? `${Number(r.latitude).toFixed(6)}, ${Number(r.longitude).toFixed(6)}` : ""],
    ["Address", text(r.address)],
  ];

  return {
    title: text(r.capture_no) || `Capture #${r.id}`,
    subtitle: isEmpty(r.date) ? undefined : formatDate(r.date),
    // A capture without a pin is a visit still to redo.
    badge: pinned ? { label: "pinned", tone: "success" } : { label: "no pin", tone: "warning" },
    fields: fields
      .filter(([, value]) => value !== "")
      .map(([label, value]) => ({ label, value })),
    figures: [["Photos", String(photos)], ["Documents", String(files.length - photos)]],
    pictures: files
      .filter((f) => f.url && PICTURED.includes(f.kind ?? ""))
      .map((f) => ({ url: String(f.url), label: f.label || "Photo" })),
  };
}
