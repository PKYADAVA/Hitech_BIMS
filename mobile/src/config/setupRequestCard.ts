import { Row } from "@/api/types";
import { formatDate, isEmpty } from "@/utils/format";
import type { BadgeTone } from "@/components/ui";
import type { CardView } from "./catalog";
import { entryPictures } from "./dailyEntryCard";

const text = (value: unknown) => (isEmpty(value) ? "" : String(value));

const TONES: Record<string, BadgeTone> = { approved: "success", rejected: "danger", pending: "warning" };

/** One New Farm Setup Request: the web register's columns, less who submitted it. */
export function setupRequestCard(r: Row): CardView {
  const status = text(r.status) || "draft";
  const fields: [label: string, value: string][] = [
    ["Farmer", text(r.farmer_name)],
    ["Farm", text(r.farm_name)],
    ["Branch", text(r.branch_label)],
    ["Address", text(r.farmer_address)],
  ];

  return {
    title: text(r.request_no) || `Request #${r.id}`,
    subtitle: isEmpty(r.created_at) ? undefined : formatDate(r.created_at),
    badge: { label: status.charAt(0).toUpperCase() + status.slice(1), tone: TONES[status] ?? "neutral" },
    fields: fields
      .filter(([, value]) => value !== "")
      .map(([label, value]) => ({ label, value })),
    pictures: entryPictures(r),
  };
}
