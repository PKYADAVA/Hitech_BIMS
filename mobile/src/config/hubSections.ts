/**
 * A module hub's sections and tiles, as data.
 *
 * The hub draws them; the strip under an opened screen's header draws the
 * other tiles of the same section. One list, so the two cannot disagree.
 */
import { REPORT_TABS, RESOURCE_TABS, TAB_ORDER } from "@/api/permissions";
import { MODULES, ModuleKey, ReportLink, RESOURCES } from "./catalog";
import { mergeWebScreens, WebScreen, webScreensFor } from "./webScreens";

export interface HubTarget {
  screen: string;
  params?: Record<string, unknown>;
}

export interface HubTile {
  key: string;
  title: string;
  icon: string;
  target: HubTarget;
  /** The web tab, for a tile that is neither a resource nor a report. */
  tab?: string;
}

export interface HubSection {
  key: string;
  label: string;
  icon: string;
  tiles: HubTile[];
}

/**
 * Icon colours, handed out by position: neighbouring tiles differ, and a tile
 * keeps its colour between the module page and the strip. Mid tones, so they
 * read on both the light and the dark surface.
 */
const ICON_COLOURS = [
  "#2563eb", "#16a34a", "#ea580c", "#9333ea", "#dc2626",
  "#0891b2", "#db2777", "#ca8a04", "#6366f1", "#0d9488",
];

export const iconColour = (position: number) => ICON_COLOURS[position % ICON_COLOURS.length];

/** Pages the server lists as web pages that the app now draws itself. */
const NATIVE_FOR_WEB: Record<string, string> = {
  notification_transaction: "SmsTransaction",
  whatsapp_settings: "WhatsappSettings",
  whatsapp_conversations: "WhatsappConversations",
};

const MENU_PLACE = new Map(TAB_ORDER.map((tab, at) => [tab, at]));
const LAST = Number.MAX_SAFE_INTEGER;

/** Where a tab sits in the ERP's menu; anything the menu does not list goes after. */
export const menuPlace = (tab: string | undefined) => (tab ? MENU_PLACE.get(tab) ?? LAST : LAST);

/** The ERP tab behind a tile. */
export const tileTab = (tile: HubTile) =>
  tile.tab ?? RESOURCE_TABS[tile.key] ?? REPORT_TABS[tile.key]
  ?? (tile.key.startsWith("web-") ? tile.key.slice(4) : undefined);

/** Sections and the tiles in them, in the order of the ERP's menu. */
function inMenuOrder(sections: HubSection[]): HubSection[] {
  const place = (tile: HubTile) => menuPlace(tileTab(tile));
  for (const section of sections) section.tiles.sort((a, b) => place(a) - place(b));
  const first = (section: HubSection) => (section.tiles.length ? place(section.tiles[0]) : LAST);
  return sections.sort((a, b) => first(a) - first(b));
}

/** Where opening a report goes: its own screen, else its web page, else the report screen. */
export function reportTarget(rep: ReportLink): HubTarget | null {
  if (rep.nativeScreen) return { screen: rep.nativeScreen };
  if (rep.webReportName) {
    return { screen: "ReportWebView", params: { title: rep.title, webReportName: rep.webReportName } };
  }
  if (rep.path) return { screen: "Report", params: { title: rep.title, path: rep.path } };
  return null;
}

/** The sections this user sees in a module, in the hub's order. */
export function buildSections(
  moduleKey: ModuleKey,
  canTab: (tab: string) => boolean,
  webScreens: WebScreen[] | undefined,
): HubSection[] {
  const mod = MODULES[moduleKey];
  const sections: HubSection[] = [];

  // A tile shows if it has no tab mapping (module-gated) or the user can view
  // its tab. Sections with no visible tiles are left out entirely.
  for (const section of mod.sections) {
    const keys = section.resourceKeys
      .filter((k) => !RESOURCE_TABS[k] || canTab(RESOURCE_TABS[k]))
      .sort((a, b) => RESOURCES[a].title.localeCompare(RESOURCES[b].title));
    if (keys.length === 0) continue;
    sections.push({
      key: section.title,
      label: section.title,
      icon: RESOURCES[keys[0]].icon,
      tiles: keys.map((key) => {
        const r = RESOURCES[key];
        return {
          key,
          title: r.title,
          icon: r.icon,
          // A register with its own screen opens that; everything else opens
          // the generic list.
          target: r.nativeScreen ? { screen: r.nativeScreen } : { screen: "List", params: { resourceKey: key } },
        };
      }),
    });
  }

  // A report sits under "Reports" unless it names another section, e.g. Daily
  // Attendance belongs with the attendance screens.
  for (const rep of mod.reports ?? []) {
    // A tile in this list can be a report or a screen of its own (Ready Bird Lifting): either way the
    // user's permission for its tab decides, and a tile with no tab stays open to the module.
    const tab = REPORT_TABS[rep.key] ?? RESOURCE_TABS[rep.key];
    if (tab && !canTab(tab)) continue;
    const target = reportTarget(rep);
    if (!target) continue;
    const label = rep.section ?? "Reports";
    let home = sections.find((s) => s.label === label);
    if (!home) {
      home = { key: label, label, icon: rep.section ? rep.icon : "chart-bar", tiles: [] };
      sections.push(home);
    }
    home.tiles.push({ key: rep.key, title: rep.title, icon: rep.icon, target });
  }

  // Web pages with no screen of their own on the phone: the server lists them,
  // already narrowed to this user. They join the section of the same name, or
  // get one of their own ahead of Tools.
  sections.push(...mergeWebScreens<HubTile, HubSection>(
    sections,
    webScreensFor(webScreens, moduleKey),
    (w) => ({
      key: `web-${w.tab}`,
      title: w.title,
      icon: w.icon,
      target: NATIVE_FOR_WEB[w.tab]
        ? { screen: NATIVE_FOR_WEB[w.tab] }
        : { screen: "ReportWebView", params: { title: w.title, webReportName: w.url_name } },
    }),
    (w, tiles) => ({ key: w.section, label: w.section, icon: tiles[0].icon, tiles }),
  ));

  // A screen of the module that lists no records, under the web menu's own heading.
  for (const tool of mod.tools ?? []) {
    if (!tool.section || (tool.tab && ![tool.tab, ...(tool.orTabs ?? [])].some(canTab))) continue;
    // The server's page of the same screen is already there: one tile, not two.
    if (sections.some((s) => s.tiles.some((t) => t.target.screen === tool.screen))) continue;
    let home = sections.find((s) => s.label === tool.section);
    if (!home) {
      home = { key: tool.section, label: tool.section, icon: tool.icon, tiles: [] };
      sections.push(home);
    }
    home.tiles.push({
      key: tool.key, title: tool.title, icon: tool.icon, target: { screen: tool.screen }, tab: tool.tab,
    });
  }

  inMenuOrder(sections);

  const tools = (mod.tools ?? []).filter((t) => !t.section && (!t.tab || canTab(t.tab)));
  if (tools.length > 0) {
    sections.push({
      key: "Tools",
      label: "Tools",
      icon: "tools",
      tiles: tools.map((tool) => ({
        key: tool.key, title: tool.title, icon: tool.icon, target: { screen: tool.screen },
      })),
    });
  }
  return sections;
}

/** The param that tells two tiles on the same screen apart. */
const WHICH: Record<string, string> = { List: "resourceKey", Report: "path", ReportWebView: "webReportName" };

/** The section holding the screen now open, and its tile there. */
export function sectionFor(
  sections: HubSection[],
  screen: string,
  params: object | undefined,
): { section: HubSection; tile: HubTile } | undefined {
  const name = WHICH[screen];
  const wanted = name ? (params as Record<string, unknown> | undefined)?.[name] : undefined;
  for (const section of sections) {
    const tile = section.tiles.find(
      (t) => t.target.screen === screen && (!name || t.target.params?.[name] === wanted));
    if (tile) return { section, tile };
  }
  return undefined;
}
