/**
 * The website's global search, for the phone: pages matched here from the menu the phone already
 * holds, records answered by the server. Matching and ranking follow `user/services/global_search.py`.
 */

export const MIN_QUERY = 2;
export const PAGE_LIMIT = 8;

/** One screen that can be found. */
export interface SearchPage {
  key: string;
  title: string;
  moduleTitle: string;
  section: string;
  /** The ERP's tab code, so the short names people type ("coa") find their page. */
  tab?: string;
  icon: string;
  /** The root route holding the module, and the screen inside it. */
  route: string;
  target: { screen: string; params?: object };
}

const words = (query: string) => query.toLowerCase().split(/\s+/).filter(Boolean).slice(0, 6);

function score(label: string, terms: string[]): number {
  const text = label.toLowerCase();
  const whole = terms.join(" ");
  if (text === whole) return 100;
  if (text.startsWith(whole)) return 80;
  if (text.includes(whole)) return 60;
  return 40 - Math.min(text.length, 39);
}

/** Pages whose module, section, name or tab code holds every word typed, best first. */
export function matchPages(pages: SearchPage[], query: string): { shown: SearchPage[]; more: number } {
  if (query.trim().length < MIN_QUERY) return { shown: [], more: 0 };
  const terms = words(query);
  const hits = pages
    .filter((p) => {
      const haystack = `${p.moduleTitle} ${p.section} ${p.title} ${(p.tab ?? "").replace(/_/g, " ")}`
        .toLowerCase();
      return terms.every((t) => haystack.includes(t));
    })
    .map((page) => ({ page, score: score(page.title, terms) }))
    .sort((a, b) => b.score - a.score || a.page.title.localeCompare(b.page.title));
  return {
    shown: hits.slice(0, PAGE_LIMIT).map((h) => h.page),
    more: Math.max(0, hits.length - PAGE_LIMIT),
  };
}

/** A record the server found. */
export interface SearchRecord {
  kind: string;
  id: number;
  title: string;
  subtitle: string;
}

/** Which register holds each kind of record the server searches. */
export const RECORD_RESOURCE: Record<string, string> = {
  Supplier: "purchase-suppliers",
  Customer: "sales-customers",
  Item: "inventory-items",
  Farmer: "broiler-farmers",
  Farm: "broiler-farms",
  Batch: "broiler-batches",
  Employee: "hr-employees",
  Ledger: "account-chart-of-accounts",
  Office: "inventory-warehouses",
};

/** The root route that presents each module over the search, so Back returns to it. */
export const MODULE_ROUTE: Record<string, string> = {
  broiler: "BroilerModule",
  hatchery: "HatcheryModule",
  layer: "LayerModule",
  sms: "SmsModule",
  account: "AccountModule",
  inventory: "InventoryModule",
  sales: "SalesModule",
  purchase: "PurchaseModule",
  hr: "HrModule",
  user: "UserModule",
  change_requests: "ChangeRequestModule",
};

/** Screens that sit on the root itself rather than inside a module. */
export const ROOT_SCREENS = ["FarmRoute", "Notifications", "Profile", "SyncCenter"];
