/** Which of Layer's own screens the bottom bar's shortcut stands for. */
export interface LayerPlace {
  name: string;
  /** The record type a list or a record belongs to; absent on the hub. */
  key?: string;
}

/** The shortcut is lit only on its own register and records, not on every list or record in Layer. */
export function onShortcut(where: LayerPlace, shortcutKey: string | undefined): boolean {
  return !!shortcutKey && (where.name === "List" || where.name === "Detail") && where.key === shortcutKey;
}
