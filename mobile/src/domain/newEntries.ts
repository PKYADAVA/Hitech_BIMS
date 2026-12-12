/**
 * What the bottom bar's New button offers. To begin with only what is entered every day, in each
 * module and from Home; the user may then pick their own from everything they are allowed to add.
 */
import { RESOURCE_TABS } from "@/api/permissions";
import { ModuleKey, MODULES, RESOURCES } from "@/config/catalog";
import { hasCreateForm, openRecordForm } from "@/navigation/openForm";

/** Lists with a screen of their own, whose New button opens this. */
const OWN_FORMS: Record<string, string> = {
  "account-vouchers": "VoucherForm",
  "account-petty-expenses": "PettyExpenseForm",
  "inventory-transfer-charges": "TransferChargeForm",
};

/** Everyday entries only. A module left out has nothing to start from its bar. */
export const MODULE_NEW: Partial<Record<ModuleKey, string[]>> = {
  broiler: ["broiler-daily-entries", "broiler-medicine-vaccine", "broiler-bird-sales"],
  hatchery: ["hatchery-egg-purchases", "hatchery-hatch-entries", "hatchery-chick-sales"],
  inventory: ["inventory-stock-transfers", "inventory-medicine-transfers"],
  sales: ["sales-invoices", "sales-receipts"],
  purchase: ["purchase-general-purchases", "purchase-supplier-payments"],
  account: ["account-vouchers", "account-petty-expenses"],
  hr: ["hr-supervisor-trips"],
};

/** Home takes the first few of these the user may add, so someone without Broiler still gets a list. */
export const HOME_NEW = [
  "broiler-daily-entries", "broiler-medicine-vaccine", "broiler-bird-sales", "inventory-stock-transfers",
  "sales-receipts", "purchase-general-purchases", "hatchery-egg-purchases", "account-petty-expenses",
];
export const HOME_NEW_LIMIT = 4;

export interface Rights {
  canModule: (moduleKey: string) => boolean;
  canTab: (tab: string) => boolean;
  canResource: (resourceKey: string, moduleKey: string, action: "add") => boolean;
}

export interface NewEntry {
  key: string;
  title: string;
  icon: string;
  module: ModuleKey;
}

export function newEntries(keys: string[], rights: Rights, limit = keys.length): NewEntry[] {
  const out: NewEntry[] = [];
  for (const key of keys) {
    if (out.length >= limit) break;
    const r = RESOURCES[key];
    if (!r || r.readOnly || !(OWN_FORMS[key] || hasCreateForm(key))) continue;
    const tab = RESOURCE_TABS[key];
    if (!rights.canModule(r.module) || (tab && !rights.canTab(tab))) continue;
    if (!rights.canResource(key, r.module, "add")) continue;
    out.push({ key, title: r.singular, icon: r.icon, module: r.module });
  }
  return out;
}

/** Everything in a module this user may add, under its menu's headings: what New can be set to. */
export function moduleChoices(moduleKey: ModuleKey, rights: Rights): (NewEntry & { group: string })[] {
  const seen = new Set<string>();
  const under = (group: string, keys: string[]) => {
    const fresh = keys.filter((k) => !seen.has(k));
    fresh.forEach((k) => seen.add(k));
    return newEntries(fresh, rights)
      .sort((a, b) => a.title.localeCompare(b.title))
      .map((e) => ({ ...e, group }));
  };
  const listed = MODULES[moduleKey].sections.flatMap((s) => under(s.title, s.resourceKeys));
  return [...listed, ...under("Other", MODULE_NEW[moduleKey] ?? [])];
}

/**
 * What New shows: the user's own picks in the order they made them, or the everyday ones where
 * they have picked none, or none of their picks is allowed any more.
 */
export function pickNew<T extends { key: string }>(choices: T[], everyday: string[], picked?: string[]): T[] {
  const take = (keys: string[]) => keys.flatMap((k) => choices.filter((c) => c.key === k).slice(0, 1));
  const own = picked ? take(picked) : [];
  return own.length ? own : take(everyday);
}

/** Opens the empty form for a resource, through whatever can push a module's screen. */
export function openNew(key: string, go: (screen: string, params?: object) => void) {
  const own = OWN_FORMS[key];
  if (own) return go(own, {});
  openRecordForm({ navigate: go }, key, "create");
}
