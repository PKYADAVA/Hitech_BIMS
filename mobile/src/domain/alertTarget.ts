import { SearchPage } from "@/domain/globalSearch";

/** Django "app.Model" of an alert's record to the register that shows one of them. */
export const ALERT_RECORD_RESOURCE: Record<string, string> = {
  "broiler.BroilerBatch": "broiler-batches",
  "sales.Customer": "sales-customers",
  "purchase.Supplier": "purchase-suppliers",
  "inventory.Item": "inventory-items",
};

export interface AlertLink {
  tab?: string;
  object_label?: string;
  object_id?: string;
}

/**
 * The app's screen for the web page an alert links to. `pages` holds only what this user may
 * open, so an alert never leads somewhere they are not allowed.
 */
export function alertPage(alert: AlertLink, pages: SearchPage[]): SearchPage | null {
  if (!alert.tab) return null;
  // Some report tiles carry no tab of their own, only the web page's name.
  return pages.find((p) => p.tab === alert.tab)
    ?? pages.find((p) => (p.target.params as { webReportName?: string } | undefined)?.webReportName === alert.tab)
    ?? null;
}

/**
 * The one record to open instead of its list: only when the list the alert links to is the
 * register of that very record (a batch alert that links to Batches).
 */
export function alertRecord(
  alert: AlertLink, page: SearchPage, resourceTabs: Record<string, string>,
): { resourceKey: string; id: number } | null {
  const resourceKey = ALERT_RECORD_RESOURCE[alert.object_label ?? ""];
  const id = Number(alert.object_id);
  if (!resourceKey || resourceTabs[resourceKey] !== page.tab || !Number.isInteger(id) || id <= 0) {
    return null;
  }
  return { resourceKey, id };
}

/** A push asking the person to punch in (the website was refused their location). */
export function isPunchInPush(data: unknown): boolean {
  return (data as { type?: unknown } | null | undefined)?.type === "punch_in";
}

/** A push telling the person their open day is about to be closed by itself. */
export function isStillWorkingPush(data: unknown): boolean {
  return (data as { type?: unknown } | null | undefined)?.type === "still_working";
}

/** The alert a tapped push was about, from the data the server sent with it. */
export function pushedAlertId(data: unknown): number | null {
  const payload = data as { type?: unknown; notification_id?: unknown } | null | undefined;
  if (payload?.type !== "alert") return null;
  const id = Number(payload.notification_id);
  return Number.isInteger(id) && id > 0 ? id : null;
}
