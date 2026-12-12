/**
 * How the app's Home is put together and how its charts are scaled, kept apart from the screen so
 * the rules can be tested.
 */

export type HomeSection = "quick_actions" | "action_required" | "alerts_widget" | "widgets" | "field_team";

export interface DashboardPanels {
  /** Block key → position, only for the blocks this user has. */
  panels: Record<string, number>;
  widgets_order: number;
}

/** Shown while the answer is still coming, in the website's default order. Field Team waits for
 *  it, because it is only ever shown to somebody the server says has it. */
const DEFAULT_SECTIONS: HomeSection[] = ["quick_actions", "action_required", "alerts_widget", "widgets"];

/**
 * The blocks of Home in the website's order. Action Required and Alerts share one row there, so
 * they travel together, placed where the first of them sits. Equal positions keep the order the
 * web page writes them in.
 */
export function homeSections(data?: DashboardPanels): HomeSection[] {
  if (!data) return DEFAULT_SECTIONS;
  const { panels, widgets_order } = data;
  const rows: { keys: HomeSection[]; at: number }[] = [];
  if ("quick_actions" in panels) rows.push({ keys: ["quick_actions"], at: panels.quick_actions });
  const alerts = (["action_required", "alerts_widget"] as const).filter((k) => k in panels);
  if (alerts.length) rows.push({ keys: [...alerts], at: panels[alerts[0]] });
  rows.push({ keys: ["widgets"], at: widgets_order });
  if ("field_team" in panels) rows.push({ keys: ["field_team"], at: panels.field_team });
  // Array sort is stable, so ties stay as pushed.
  return rows.sort((a, b) => a.at - b.at).flatMap((r) => r.keys);
}

/** The top of a chart's axis: the next 1, 2 or 5 step at or above the tallest figure. */
export function axisTop(max: number): number {
  if (!(max > 0)) return 1;
  const unit = 10 ** Math.floor(Math.log10(max));
  const step = [1, 2, 5, 10].find((s) => s * unit >= max) ?? 10;
  return step * unit;
}

/** Figures on an axis in the units they are spoken in here: 4L, 1.5Cr, 20K. */
export function axisLabel(v: number): string {
  const short = (n: number, suffix: string) => `${Number(n.toFixed(1))}${suffix}`;
  if (v >= 1e7) return short(v / 1e7, "Cr");
  if (v >= 1e5) return short(v / 1e5, "L");
  if (v >= 1e3) return short(v / 1e3, "K");
  return String(Math.round(v * 10) / 10);
}

export interface Segment { left: number; top: number; width: number; angle: number }

/** The straight piece joining two points, as a box turned about its middle — a line drawn
 *  without a drawing library. */
export function segment(x1: number, y1: number, x2: number, y2: number, thickness: number): Segment {
  const width = Math.hypot(x2 - x1, y2 - y1);
  return {
    left: (x1 + x2) / 2 - width / 2,
    top: (y1 + y2) / 2 - thickness / 2,
    width,
    angle: (Math.atan2(y2 - y1, x2 - x1) * 180) / Math.PI,
  };
}
