/**
 * Feed sent to a farm beyond what it still needs — the phone's half.
 *
 * The same rule as `judge()` in broiler/services/feed_over_need.py and
 * `judgeOverNeed` on the Stock Transfer page; `overNeedVectors.json` holds all
 * three to the same figures. Feed moves in whole bags, so the room allowed over
 * the need is the larger of the margin and one bag. Advice only: nothing here
 * stops a save.
 */

/** One feed, as the server's farm-need answer describes it. Numbers arrive as strings. */
export interface FarmNeedLine {
  name: string;
  farm_to_feed: string;
  balance: string;
  bag_kg?: string;
}

export interface OverNeedVerdict {
  room: number;
  over: number;
  overPercent: number;
  aboveNeed: boolean;
  beyondMargin: boolean;
}

export function judgeOverNeed(
  need: number,
  quantity: number,
  marginPercent: number,
  bagKg: number,
): OverNeedVerdict {
  const room = Math.max((need * marginPercent) / 100, bagKg);
  const over = Math.max(0, quantity - need);
  return {
    room,
    over,
    overPercent: need > 0 ? (over / need) * 100 : over > 0 ? 100 : 0,
    aboveNeed: over > 0,
    beyondMargin: quantity > need + room,
  };
}

/** What the farm still needs of this feed: the plan's need less what is in the store. */
export const farmNeedOf = (line: FarmNeedLine): number =>
  Math.max(0, Number(line.farm_to_feed) - Number(line.balance));

/** The one-line note under a Stock Transfer row. Empty when there is nothing to say. */
export function overNeedNote(
  line: FarmNeedLine | undefined,
  marginPercent: number,
  quantity: number,
): string {
  if (!line || !(quantity > 0)) return "";
  const need = farmNeedOf(line);
  const v = judgeOverNeed(need, quantity, marginPercent, Number(line.bag_kg) || 0);
  if (!v.aboveNeed) return `✔ Fits — the farm needs ${need.toFixed(2)} kg more of ${line.name}`;
  const extra = need > 0
    ? `${v.over.toFixed(2)} kg (${v.overPercent.toFixed(1)}%) more than the farm needs of ${line.name} (${need.toFixed(2)} kg)`
    : `the farm needs no more ${line.name}; this sends ${v.over.toFixed(2)} kg extra`;
  return v.beyondMargin
    ? `✖ ${extra} — an alert will be raised when it is saved`
    : `ℹ ${extra} — within the room allowed`;
}
