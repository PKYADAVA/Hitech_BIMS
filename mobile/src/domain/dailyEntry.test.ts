/**
 * The Daily Entry rules the screen depends on but cannot show you it got right.
 *
 * The screen derives each row's date instead of asking for one, shows the feed
 * left on the farm after the row, and heads the card with the flock's mortality
 * and today's feed against the breed standard. All of it is arithmetic that is
 * wrong in ways nobody notices on a phone — a day off by one, a balance that
 * ignores the row above, a percentage of the wrong base — so it lives here as
 * pure functions and is checked here.
 */
import {
  feedAnalysis,
  addDays, adviseDailyEntry, ageOnDate, farmFeedBalance, feedPerBirdG, feedPlanLines,
  feedStandard, feedTone, lastWeightNote, typedFeed,
  flockSummary, interpCurve, lookupForPickedBatch, priorListFeed, todayISO, type DailyEntryLookup, type FeedRow,
} from "./dailyEntry";

describe("addDays", () => {
  it("advances a day", () => {
    expect(addDays("2026-08-01", 1)).toBe("2026-08-02");
  });

  it("crosses a month end", () => {
    expect(addDays("2026-08-31", 1)).toBe("2026-09-01");
  });

  it("crosses a year end", () => {
    expect(addDays("2026-12-31", 1)).toBe("2027-01-01");
  });

  it("handles a leap day", () => {
    expect(addDays("2028-02-28", 1)).toBe("2028-02-29");
    expect(addDays("2027-02-28", 1)).toBe("2027-03-01");
  });

  it("advances by more than one, which is how a second row on the same farm is dated", () => {
    expect(addDays("2026-08-01", 3)).toBe("2026-08-04");
  });

  it("returns the same day for zero", () => {
    expect(addDays("2026-08-01", 0)).toBe("2026-08-01");
  });

  it("does not shift the day under a timezone", () => {
    // Parsing "2026-08-01" as a timestamp and formatting it locally is what
    // turns it into 31 July west of UTC. The parts are used instead.
    expect(addDays("2026-08-01", 1)).toBe("2026-08-02");
    expect(addDays("2026-01-01", 1)).toBe("2026-01-02");
  });
});

describe("todayISO", () => {
  it("is a plain ISO date", () => {
    expect(todayISO()).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  });

  it("is the device's day, not UTC's", () => {
    const now = new Date();
    const expected = [
      String(now.getFullYear()),
      String(now.getMonth() + 1).padStart(2, "0"),
      String(now.getDate()).padStart(2, "0"),
    ].join("-");
    expect(todayISO()).toBe(expected);
  });
});

describe("farmFeedBalance", () => {
  const row = (over: Partial<FeedRow> = {}): FeedRow => ({ farm: "1", ...over });
  /** The row being drawn, as the screen passes it: its own slots and kgs. */
  const own = (qty1: string, qty2?: string, item = "7"): FeedRow =>
    row({ feed_1: item, feed_1_qty: qty1,
          ...(qty2 == null ? {} : { feed_2: item, feed_2_qty: qty2 }) });
  const none = row();

  it("is the opening balance less this row's kgs", () => {
    expect(farmFeedBalance(100, "7", [], own("20"))).toBe(80);
  });

  it("subtracts an earlier row feeding the same item", () => {
    const above = [row({ feed_1: "7", feed_1_qty: "30" })];
    expect(farmFeedBalance(100, "7", above, own("20"))).toBe(50);
  });

  it("ignores earlier rows feeding a different item", () => {
    const above = [row({ feed_1: "9", feed_1_qty: "30" })];
    expect(farmFeedBalance(100, "7", above, own("20"))).toBe(80);
  });

  it("counts the item in either slot — one store, two boxes", () => {
    const above = [
      row({ feed_1: "7", feed_1_qty: "10" }),
      row({ feed_2: "7", feed_2_qty: "15" }),
    ];
    expect(farmFeedBalance(100, "7", above, own("5"))).toBe(70);
  });

  it("counts both slots of a single row using the same item twice", () => {
    const above = [row({ feed_1: "7", feed_1_qty: "10", feed_2: "7", feed_2_qty: "10" })];
    expect(farmFeedBalance(100, "7", above, none)).toBe(80);
  });

  it("counts both slots of the row being drawn, not just the one asked about", () => {
    // One pile, two boxes: 60 through each of a 100 kg store is 20 short, and
    // charging the row for one box reported 40 left in both of them.
    expect(farmFeedBalance(100, "7", [], own("60", "60"))).toBe(-20);
  });

  it("goes negative rather than clamping, so shortage is visible", () => {
    expect(farmFeedBalance(10, "7", [], own("25"))).toBe(-15);
  });

  it("treats a blank or missing quantity as nothing fed", () => {
    const above = [row({ feed_1: "7", feed_1_qty: "" }), row({ feed_1: "7" })];
    expect(farmFeedBalance(100, "7", above, none)).toBe(100);
  });

  it("ignores a quantity that is not a number", () => {
    const above = [row({ feed_1: "7", feed_1_qty: "abc" })];
    expect(farmFeedBalance(100, "7", above, none)).toBe(100);
  });

  it("handles fractional kgs", () => {
    expect(farmFeedBalance(100, "7", [row({ feed_1: "7", feed_1_qty: "12.5" })], own("7.25")))
      .toBeCloseTo(80.25);
  });
});

describe("ageOnDate", () => {
  it("counts placement day as Age 0", () => {
    expect(ageOnDate("2026-07-22", "2026-07-22")).toBe(0);
  });

  it("makes the first entry day Age 1, as the server does", () => {
    expect(ageOnDate("2026-07-22", "2026-07-23")).toBe(1);
  });

  it("crosses a month end", () => {
    expect(ageOnDate("2026-07-22", "2026-08-04")).toBe(13);
  });

  it("never goes negative for a day before placement", () => {
    expect(ageOnDate("2026-07-22", "2026-07-20")).toBe(0);
  });

  it("is null when the placement is unknown", () => {
    expect(ageOnDate(null, "2026-08-04")).toBeNull();
    expect(ageOnDate(undefined, "2026-08-04")).toBeNull();
    expect(ageOnDate("2026-07-22", "")).toBeNull();
  });
});

describe("flockSummary", () => {
  const lookup = (over: Partial<DailyEntryLookup> = {}): DailyEntryLookup =>
    ({
      batch: 1,
      batch_name: "F-1",
      age_days: 10,
      start_date: "2026-07-22",
      next_date: "2026-08-01",
      feed_phase: null,
      std_feed_kg: null,
      std_weight_g: null,
      std_note: null,
      bs_curve: [],
      cum_feed_before_kg: null,
      consumed_by_item: [],
      consumed_total_kg: null,
      consumed_per_bird_actual_g: null,
      live_birds: 0,
      opening_birds: 5000,
      mortality_to_date: 0,
      culls_to_date: 0,
      sold_to_date: 0,
      ...over,
    }) as DailyEntryLookup;

  it("is all-live on a flock that has lost nothing", () => {
    const s = flockSummary(lookup(), { mortality: "0", culls: "0" })!;
    expect(s.live).toBe(5000);
    expect(s.livePct).toBeCloseTo(100);
    expect(s.mortalityPct).toBe(0);
  });

  it("adds what is being typed to the losses already booked", () => {
    const s = flockSummary(lookup({ mortality_to_date: 40, culls_to_date: 10 }), {
      mortality: "12",
      culls: "3",
    })!;
    expect(s.mortality).toBe(52);
    expect(s.culls).toBe(13);
    expect(s.live).toBe(5000 - 52 - 13);
  });

  it("counts birds already sold out of the live figure", () => {
    const s = flockSummary(lookup({ sold_to_date: 1000 }), {})!;
    expect(s.live).toBe(4000);
    expect(s.livePct).toBeCloseTo(80);
  });

  it("gives each loss as a share of the birds placed", () => {
    const s = flockSummary(lookup({ mortality_to_date: 50 }), {})!;
    expect(s.mortalityPct).toBeCloseTo(1);
  });

  it("never reports negative live birds", () => {
    const s = flockSummary(lookup({ mortality_to_date: 4990 }), { mortality: "100" })!;
    expect(s.live).toBe(0);
  });

  it("is null without an opening count, rather than dividing by zero", () => {
    expect(flockSummary(lookup({ opening_birds: 0 }), {})).toBeNull();
    expect(flockSummary(lookup({ opening_birds: undefined }), {})).toBeNull();
    expect(flockSummary(null, {})).toBeNull();
  });
});

describe("feedStandard", () => {
  const lookup = (over: Partial<DailyEntryLookup> = {}): DailyEntryLookup =>
    ({ live_birds: 5000, std_feed_kg: "0.013", ...over }) as DailyEntryLookup;

  it("scales the per-bird standard by the live birds", () => {
    const f = feedStandard(lookup(), { feed_1_qty: "35" })!;
    expect(f.stdKg).toBeCloseTo(65);
    expect(f.stdPerBirdG).toBeCloseTo(13);
  });

  it("adds both feed slots into the day's total", () => {
    const f = feedStandard(lookup(), { feed_1_qty: "35", feed_2_qty: "5" })!;
    expect(f.totalKg).toBe(40);
  });

  it("reports the entered feed as a percentage of standard", () => {
    const f = feedStandard(lookup({ std_feed_kg: "0.00596" }), { feed_1_qty: "35" })!;
    expect(f.stdKg).toBeCloseTo(29.8);
    expect(f.pct).toBeCloseTo(117.4, 1);
  });

  it("is null when the standard or the bird count is unknown", () => {
    expect(feedStandard(lookup({ std_feed_kg: null }), { feed_1_qty: "35" })).toBeNull();
    expect(feedStandard(lookup({ live_birds: 0 }), { feed_1_qty: "35" })).toBeNull();
    expect(feedStandard(null, { feed_1_qty: "35" })).toBeNull();
  });
});

describe("feedPerBirdG", () => {
  it("is grams per live bird", () => {
    expect(feedPerBirdG(35, 5000)).toBeCloseTo(7);
  });

  it("is null when the bird count is unknown, not Infinity", () => {
    expect(feedPerBirdG(35, 0)).toBeNull();
  });
});

describe("feedTone", () => {
  it("agrees with the written advisory at every threshold", () => {
    expect(feedTone(0)).toBe("info");     // nothing entered yet
    expect(feedTone(80)).toBe("ok");
    expect(feedTone(100)).toBe("ok");
    expect(feedTone(105)).toBe("warn");   // over, but inside tolerance
    expect(feedTone(110)).toBe("warn");
    expect(feedTone(118)).toBe("bad");    // past the 10% tolerance
    expect(feedTone(40)).toBe("bad");     // under half the standard
  });
});

describe("interpCurve", () => {
  // The real Cobb 430 head, as the lookup sends it: age 1 is already 42 g.
  const curve = [
    { a: 1, w: 42, cf: 13 },
    { a: 2, w: 56, cf: 29 },
    { a: 3, w: 74, cf: 49 },
    { a: 4, w: 94, cf: 73 },
  ];

  it("clamps below the curve instead of extrapolating to nonsense", () => {
    // A 30 g bird is lighter than the curve's first row; the answer is that
    // row's feed, not a negative one.
    expect(interpCurve(curve, "w", 30, "cf")).toBe(13);
  });

  it("clamps above the curve too", () => {
    expect(interpCurve(curve, "w", 5000, "cf")).toBe(73);
  });

  it("reads straight off a row that lands exactly on it", () => {
    expect(interpCurve(curve, "w", 56, "cf")).toBe(29);
  });

  it("interpolates between the two rows that bracket the target", () => {
    // 32.77 g/bird of feed sits between age 2 (29) and age 3 (49).
    expect(interpCurve(curve, "cf", 32.766, "w")).toBeCloseTo(59.4, 1);
  });

  it("is null with no curve or no target", () => {
    expect(interpCurve([], "w", 30, "cf")).toBeNull();
    expect(interpCurve(curve, "w", null, "cf")).toBeNull();
  });
});

describe("priorListFeed", () => {
  const lookup = {
    feed_phase: {
      phase_by_item: {
        "13": { name: "Pre-Starter Feed", ranges: [[1, 10]], max: 0.4 },
        "14": { name: "Starter Feed", ranges: [[11, 20]], max: 1.2 },
      },
    },
  } as unknown as DailyEntryLookup;

  it("totals the kilos on the rows above", () => {
    const prior = priorListFeed(lookup, [
      { farm: "1", feed_1: "13", feed_1_qty: "20" },
      { farm: "1", feed_1: "13", feed_1_qty: "25" },
    ]);
    expect(prior.total).toBe(45);
    expect(prior.byItem["Pre-Starter Feed"]).toBe(45);
  });

  it("keeps the items apart, since each has its own cap", () => {
    const prior = priorListFeed(lookup, [
      { farm: "1", feed_1: "13", feed_1_qty: "20", feed_2: "14", feed_2_qty: "5" },
    ]);
    expect(prior.byItem).toEqual({ "Pre-Starter Feed": 20, "Starter Feed": 5 });
  });

  it("ignores blank and zero quantities", () => {
    const prior = priorListFeed(lookup, [
      { farm: "1", feed_1: "13", feed_1_qty: "0" },
      { farm: "1", feed_1: "13" },
    ]);
    expect(prior).toEqual({ total: 0, byItem: {} });
  });

  it("files an item that is not in the program under a plain name", () => {
    const prior = priorListFeed(lookup, [{ farm: "1", feed_1: "99", feed_1_qty: "10" }]);
    expect(prior.byItem).toEqual({ Feed: 10 });
  });
});

/**
 * The whole notification strip, checked against a real row from the ERP:
 * Green Valley Farm, age 1, 2,289 live birds, 75 kg of Pre-Starter against a
 * 29.8 kg standard, 30 g average weight. Every figure below is the one the web
 * grid puts on screen for that row — this is what "the app shows what the ERP
 * shows" means, and it is checked rather than eyeballed.
 */
describe("adviseDailyEntry — the web grid's notification strip", () => {
  const BIRDS = 2289;
  const lookup = (over: Partial<DailyEntryLookup> = {}): DailyEntryLookup =>
    ({
      batch: 7,
      batch_name: "FARMDE2-1",
      age_days: 1,
      start_date: "2026-07-21",
      next_date: "2026-07-22",
      feed_phase: {
        program: "P",
        phase_name: "Pre-Starter Feed",
        phase_code: "PS",
        feed_item: 13,
        max_feed_qty: "0.400",
        next_name: "Starter Feed",
        next_feed_item: 14,
        phase_by_item: {
          "13": { name: "Pre-Starter Feed", ranges: [[1, 10]], max: 0.4 },
        },
      },
      std_feed_kg: "0.013",
      std_weight_g: "42.0",
      std_note: null,
      bs_curve: [
        { a: 1, w: 42, cf: 13 },
        { a: 2, w: 56, cf: 29 },
        { a: 3, w: 74, cf: 49 },
      ],
      cum_feed_before_kg: "0.00",
      consumed_by_item: [],
      consumed_total_kg: "0.00",
      consumed_per_bird_actual_g: "0.00",
      live_birds: BIRDS,
      ...over,
    }) as unknown as DailyEntryLookup;

  const values = { feed_1: "13", feed_1_qty: "75", avg_weight_gms: "30" };
  const text = (a: ReturnType<typeof adviseDailyEntry>) => a.notes.map((n) => n.text).join("\n");

  it("flags the day's feed against the standard, as the ERP does", () => {
    expect(text(adviseDailyEntry(lookup(), values)))
      .toContain("Total 75.0 kg exceeds Std 29.8 kg/day (252% of std)");
  });

  it("reads the standard feed off the curve at the weight entered", () => {
    expect(text(adviseDailyEntry(lookup(), values)))
      .toContain("Std feed @ this wt: 13 g/bird · 29.8 kg total");
  });

  it("reads the standard weight off the curve at the feed entered", () => {
    expect(text(adviseDailyEntry(lookup(), values))).toContain("Std wt @ this feed: 59 g");
  });

  it("shows the running total this entry rolls into", () => {
    expect(text(adviseDailyEntry(lookup(), values))).toContain(
      "Consumed to date: 0.0 kg · 0.0 g/bird  + this entry 75.0 kg · 32.8 g/bird" +
        " → New total 75.0 kg · 32.8 g/bird"
    );
  });

  it("shows feed per surviving bird, bird-day weighted", () => {
    expect(text(adviseDailyEntry(lookup(), values))).toContain(
      "Actual eaten / live bird: 0.0 g → 32.8 g with this entry" +
        " (bird-day weighted, excludes dead-bird feed)"
    );
  });

  it("gauges the feed against its changeover cap", () => {
    const cap = adviseDailyEntry(lookup(), values).cap!;
    expect(cap.name).toBe("Pre-Starter Feed");
    expect(cap.cum).toBeCloseTo(0.033, 3);
    expect(cap.cap).toBe(0.4);
    expect(Math.round(cap.pct)).toBe(8);
  });

  it("calls the row Needs Review, matching the ERP's pill", () => {
    expect(adviseDailyEntry(lookup(), values).statusLabel).toBe("Needs Review");
  });

  it("is Near Limit when feed is over standard but inside tolerance", () => {
    // 31 kg against a 29.8 kg standard — over, but not by 10%.
    const a = adviseDailyEntry(lookup(), { feed_1: "13", feed_1_qty: "31" });
    expect(a.issues).toEqual([]);
    expect(a.statusLabel).toBe("Near Limit");
  });

  it("is Within Standard on a clean row", () => {
    const a = adviseDailyEntry(lookup(), {
      feed_1: "13",
      feed_1_qty: "29",
      avg_weight_gms: "42",
    });
    expect(a.statusLabel).toBe("Within Standard");
  });

  it("counts feed typed on earlier rows of the same flock", () => {
    const prior = priorListFeed(lookup(), [{ farm: "1", feed_1: "13", feed_1_qty: "30" }]);
    const a = adviseDailyEntry(lookup(), values, undefined, prior);
    // 30 kg already typed above + 75 kg here = 105 kg on the flock.
    expect(text(a)).toContain("New total 105.0 kg");
    expect(a.cap!.cum).toBeCloseTo(105 / BIRDS, 4);
  });

  it("counts one item picked in both slots once against its cap", () => {
    const a = adviseDailyEntry(lookup(), {
      feed_1: "13", feed_1_qty: "40", feed_2: "13", feed_2_qty: "35",
    });
    expect(a.cap!.cum).toBeCloseTo(75 / BIRDS, 4);
  });

  it("says nothing at all without a batch", () => {
    const a = adviseDailyEntry(null, values);
    expect(a.notes).toEqual([]);
    expect(a.cap).toBeNull();
    expect(a.statusLabel).toBe("");
  });
});

describe("feedPlanLines", () => {
  // 2,284 birds on a 0.4 kg/bird cap, having eaten 0.05 kg/bird so far, with
  // 975 kg standing in the farm's store.
  const row = (over: Record<string, string | number> = {}) => ({
    item: 13, name: "Pre-Starter Feed", cap_per_bird_kg: "0.4",
    per_bird_fed_kg: "0.05",
    required_kg: "913.60", sent_kg: "1000.00", fed_kg: "25.00",
    balance_kg: "975.00", remaining_kg: "888.60", excess_kg: "86.40",
    ...over,
  }) as any;

  const one = (over = {}, typed = {}, lost = 0) =>
    feedPlanLines([row(over)], typed, lost).lines[0];

  it("takes the requirement from the server, departed birds and all", () => {
    expect(one().required).toBeCloseTo(913.6, 1);
  });

  it("keeps a sold-out flock's requirement instead of zeroing it", () => {
    // cap x live is nought here; what the flock ate is not.
    expect(one({ required_kg: "563.30" }).required).toBeCloseTo(563.3, 1);
  });

  it("gives back only the allowance a bird lost today had not eaten", () => {
    // 100 birds x (0.4 cap - 0.05 already eaten) = 35 kg back, not 40.
    expect(one({}, {}, 100).required).toBeCloseTo(878.6, 1);
  });

  it("counts what is being typed, so the balance is the one after this entry", () => {
    const r = one({}, { "13": 40 });
    expect(r.fed).toBeCloseTo(65, 1);
    expect(r.balance).toBeCloseTo(935, 1);
    expect(r.remaining).toBeCloseTo(848.6, 1);
  });

  it("reads the balance as the farm's store, not this flock's share of it", () => {
    // A farm whose other flock has eaten the store into deficit: the figure
    // comes from the server as it stands, and is not re-derived from sent.
    const r = one({ balance_kg: "-60.00", sent_kg: "2237.81" });
    expect(r.balance).toBeCloseTo(-60, 1);
    expect(r.flag).toBe("60 unreceived");
  });

  it("flags feed fed but never received, ahead of anything else", () => {
    const r = one({ balance_kg: "0.00" }, { "13": 25 });
    expect(r.flag).toBe("25 unreceived");
    expect(r.warn).toBe(true);
  });

  it("flags a flock fed past its phase cap", () => {
    const r = one({ fed_kg: "1000.00" });
    expect(r.flag).toBe("86 over cap");
    expect(r.warn).toBe(true);
  });

  it("flags feed standing on the farm beyond what this flock still needs", () => {
    // 975 in the store against 888.6 still to feed.
    expect(one().flag).toBe("86 spare");
    expect(one().warn).toBe(false);
  });

  it("says nothing when the position is sound", () => {
    expect(one({ balance_kg: "888.60" }).flag).toBe("");
  });

  it("totals every feed, which is what an order is placed against", () => {
    const { total } = feedPlanLines(
      [row(), row({ item: 14, name: "Starter Feed", cap_per_bird_kg: "1.2",
                    required_kg: "1200.00", sent_kg: "0.00", fed_kg: "0.00",
                    balance_kg: "0.00" })],
      {}, 0);
    expect(total.required).toBeCloseTo(913.6 + 1200, 1);
    expect(total.fed).toBeCloseTo(25, 1);
  });

  it("returns nothing for an empty plan rather than failing", () => {
    const { lines, total } = feedPlanLines([], {}, 0);
    expect(lines).toEqual([]);
    expect(total.required).toBe(0);
  });
});

describe("typedFeed", () => {
  it("counts both slots", () => {
    expect(typedFeed({ feed_1: "13", feed_1_qty: "40",
                       feed_2: "14", feed_2_qty: "10" }))
      .toEqual({ "13": 40, "14": 10 });
  });

  it("sums the two when both slots carry the same feed", () => {
    // The flock ate the total, not whichever slot was read last.
    expect(typedFeed({ feed_1: "13", feed_1_qty: "40",
                       feed_2: "13", feed_2_qty: "15" }))
      .toEqual({ "13": 55 });
  });

  it("ignores a slot with a feed but no quantity, and the reverse", () => {
    expect(typedFeed({ feed_1: "13", feed_1_qty: "0",
                       feed_2: "", feed_2_qty: "20" })).toEqual({});
  });

  it("is empty when nothing is entered", () => {
    expect(typedFeed({})).toEqual({});
  });
});

describe("feedPlanLines flag placement", () => {
  const row = (over: Record<string, string | number> = {}) => ({
    item: 13, name: "Pre-Starter Feed", cap_per_bird_kg: "0.4",
    per_bird_fed_kg: "0.025",
    required_kg: "400.00", sent_kg: "1000.00", fed_kg: "25.00",
    balance_kg: "975.00", remaining_kg: "375.00", excess_kg: null,
    ...over,
  }) as any;
  const one = (over = {}) => feedPlanLines([row(over)], {}, 0).lines[0];

  it("puts an unreceived flag against the balance", () => {
    // The marker has to sit on the figure it explains, or the reader has to
    // guess which of five numbers is the problem.
    expect(one({ balance_kg: "-5.00" }).flagOn).toBe("balance");
  });

  it("puts an over-cap flag against what is left to feed", () => {
    expect(one({ fed_kg: "500.00" }).flagOn).toBe("remaining");
  });

  it("puts a spare-feed flag against the balance it is about", () => {
    expect(one().flagOn).toBe("balance");
  });

  it("marks nothing when the position is sound", () => {
    expect(one({ balance_kg: "375.00" }).flagOn).toBeNull();
  });
});
describe("negative stock is a blocker, not a warning", () => {
  const lookup = {
    batch: 1, batch_name: "B1", age_days: 5, start_date: "2026-07-18",
    next_date: "2026-07-23", feed_phase: null, std_feed_kg: null,
    std_weight_g: null, std_note: null, bs_curve: [], cum_feed_before_kg: null,
    consumed_by_item: [], consumed_total_kg: null,
    consumed_per_bird_actual_g: null, live_birds: 1000,
  } as any;

  const advise = (qty: string, opening: string) =>
    adviseDailyEntry(lookup, { feed_1: "13", feed_1_qty: qty } as any,
                     { feed_1: opening } as any);

  it("refuses feeding more than the farm holds", () => {
    const a = advise("150", "100");
    expect(a.blockers).toHaveLength(1);
    expect(a.blockers[0]).toContain("short by 50.00 kg");
    // And it is not merely a confirmable warning.
    expect(a.issues.join(" ")).not.toContain("short by");
  });

  it("allows feeding exactly what is there", () => {
    expect(advise("100", "100").blockers).toEqual([]);
  });

  it("weighs both slots together when they carry the same feed", () => {
    // One pile at the farm. Weighed apart, 60 + 60 out of 100 kg looked like
    // two comfortable rows, and DailyEntry.clean threw the save back.
    const a = adviseDailyEntry(lookup, {
      feed_1: "13", feed_1_qty: "60", feed_2: "13", feed_2_qty: "60",
    } as any, { feed_1: "100", feed_2: "100" } as any);
    expect(a.blockers).toHaveLength(1);
    expect(a.blockers[0]).toContain("short by 20.00 kg");
  });

  it("keeps two different feeds on their own balances", () => {
    const a = adviseDailyEntry(lookup, {
      feed_1: "13", feed_1_qty: "80", feed_2: "14", feed_2_qty: "80",
    } as any, { feed_1: "100", feed_2: "100" } as any);
    expect(a.blockers).toEqual([]);
  });

  it("allows feeding less than is there", () => {
    expect(advise("40", "100").blockers).toEqual([]);
  });

  it("has no blockers before a flock is known", () => {
    expect(adviseDailyEntry(null as any, {} as any).blockers).toEqual([]);
  });
});

describe("a weighing gone stale is asked about, not refused", () => {
  const lookup = (lastWeightDate: string | null) => ({
    batch: 1, batch_name: "B1", age_days: 20, start_date: "2026-07-01",
    next_date: "2026-07-23", feed_phase: null, std_feed_kg: null,
    std_weight_g: null, std_note: null, bs_curve: [], cum_feed_before_kg: null,
    consumed_by_item: [], consumed_total_kg: null,
    consumed_per_bird_actual_g: null, live_birds: 1000,
    last_weight_g: lastWeightDate ? "45.00" : null, last_weight_date: lastWeightDate,
  } as any);

  const advise = (lastWeightDate: string | null, today: string, values: Record<string, string> = {}) =>
    adviseDailyEntry(lookup(lastWeightDate), values, undefined, undefined, today);

  const warned = (a: ReturnType<typeof advise>) =>
    a.issues.filter((i) => i.includes("Body weight"));

  it("warns with no weight entered three days after the last weighing", () => {
    const a = advise("2026-07-18", "2026-07-21");
    expect(warned(a)).toHaveLength(1);
    expect(warned(a)[0]).toContain("2 days");
  });

  it("does not stop the save", () => {
    expect(advise("2026-07-18", "2026-07-21").blockers).toEqual([]);
  });

  it("is resolved the moment today's weight is entered", () => {
    const a = advise("2026-07-18", "2026-07-21", { avg_weight_gms: "620" });
    expect(warned(a)).toEqual([]);
  });

  it("does not warn at a two-day gap, only three and beyond", () => {
    expect(warned(advise("2026-07-19", "2026-07-21"))).toEqual([]);
  });

  it("does not warn about a flock that has never been weighed at all", () => {
    expect(warned(advise(null, "2026-07-21"))).toEqual([]);
  });

  it("measures against the entry's own date, not whenever it happens to be saved", () => {
    // A supervisor backfilling a missed day is filing an entry dated
    // 2026-07-19 — two days after the last weighing, so no warning — even
    // though this is actually being saved much later, on 2026-07-25.
    expect(warned(advise("2026-07-18", "2026-07-19"))).toEqual([]);
  });
});

describe("lastWeightNote — the line under the weight box", () => {
  const note = (g: string | null, taken: string | null, on?: string) =>
    lastWeightNote({ last_weight_g: g, last_weight_date: taken }, on);

  it("names the weight and the day it was taken", () => {
    const n = note("38.50", "2026-07-19", "2026-07-21");
    expect(n!.text).toContain("38.5");
    expect(n!.text).toContain("Jul");
  });

  it("drops the trailing zeros a decimal field stores", () => {
    expect(note("40.00", "2026-07-22", "2026-07-23")!.text).toContain("40 g");
  });

  it("stays off when the flock has never been weighed", () => {
    expect(note(null, null, "2026-07-23")).toBeNull();
    expect(lastWeightNote(undefined)).toBeNull();
  });

  it("stays off when a server too old to send it answers", () => {
    expect(lastWeightNote({}, "2026-07-23")).toBeNull();
  });

  it("treats a zero weight as never weighed rather than showing 0 g", () => {
    expect(note("0", "2026-07-19", "2026-07-23")).toBeNull();
  });

  // ---- how long since ----------------------------------------------------

  it("counts the days between the weighing and the entry", () => {
    const n = note("40", "2026-07-19", "2026-07-23");
    expect(n!.days).toBe(4);
    expect(n!.text).toContain("4d ago");
  });

  it("reads naturally at nought and one day", () => {
    expect(note("40", "2026-07-23", "2026-07-23")!.text).toContain("today");
    expect(note("40", "2026-07-22", "2026-07-23")!.text).toContain("1d ago");
  });

  it("stays quiet at a day or less, which is the normal rhythm", () => {
    expect(note("40", "2026-07-23", "2026-07-23")!.tone).toBe("info");
    expect(note("40", "2026-07-22", "2026-07-23")!.tone).toBe("info");
  });

  it("turns amber at two days", () => {
    expect(note("40", "2026-07-21", "2026-07-23")!.tone).toBe("warn");
  });

  it("turns red at three days and beyond", () => {
    expect(note("40", "2026-07-20", "2026-07-23")!.tone).toBe("bad");
    expect(note("40", "2026-07-10", "2026-07-23")!.tone).toBe("bad");
  });

  it("crosses a month end without arithmetic trouble", () => {
    const n = note("40", "2026-06-29", "2026-07-02");
    expect(n!.days).toBe(3);
    expect(n!.tone).toBe("bad");
  });

  it("omits the gap, and the colour, without a day to measure against", () => {
    const n = note("40", "2026-07-19", undefined);
    expect(n!.days).toBeNull();
    expect(n!.tone).toBe("info");
    expect(n!.text.split("·")).toHaveLength(2);   // weight and date only
  });
});

// ---- Feed Summary: the single To Feed / Suggested Dispatch rule ---------------

import vectors from "./feedSummaryVectors.json";
import { feedRowPosition, type FeedPlanRow } from "./dailyEntry";

describe("feedRowPosition — shared vectors (same file the server and web are held to)", () => {
  for (const c of (vectors as any).cases) {
    it(c.name, () => {
      const i = c.in;
      const r = feedRowPosition({
        required: i.required, fed: i.fed, balance: i.balance, future: i.future,
        live: i.live, lost: i.lost, typed: i.typed, sibling: i.sibling, carry: i.carry,
      });
      expect(r.toFeed).toBeCloseTo(c.out.to_feed, 2);
      expect(r.dispatch).toBeCloseTo(c.out.dispatch, 2);
      if (c.out.carry_out !== undefined) {
        expect(r.carryOut).toBeCloseTo(c.out.carry_out, 2);
        expect(r.extra).toBeCloseTo(c.out.extra, 2);
      }
    });
  }
});

describe("feedPlanLines — server figures and typed rows", () => {
  const row = (o: Partial<FeedPlanRow> = {}): FeedPlanRow => ({
    item: 13, name: "Pre-Starter Feed", cap_per_bird_kg: "0.4", per_bird_fed_kg: "0.05",
    required_kg: "1000.00", sent_kg: "900.00", fed_kg: "300.00", balance_kg: "200.00",
    remaining_kg: "700.00", excess_kg: null, future_per_bird_kg: "0.4",
    to_feed_kg: "700.00", suggested_dispatch_kg: "500.00", ...o,
  });

  it("shows the server's To Feed and dispatch when nothing is typed", () => {
    const { lines } = feedPlanLines([row({ to_feed_kg: "123.45", suggested_dispatch_kg: "67.89" })], {}, 0, 1000);
    expect(lines[0].toFeed).toBe(123.45);          // the server's own, not recomputed
    expect(lines[0].dispatch).toBe(67.89);
  });

  it("follows typed feed", () => {
    const { lines } = feedPlanLines([row()], { "13": 50 }, 0, 1000);
    expect(lines[0].toFeed).toBeCloseTo(650, 2);
    expect(lines[0].balance).toBeCloseTo(150, 2);
    expect(lines[0].dispatch).toBeCloseTo(500, 2);
  });

  it("gives back the server's future entitlement for typed mortality", () => {
    const { lines } = feedPlanLines([row()], {}, 10, 1000);
    expect(lines[0].required).toBeCloseTo(996, 2);   // 1000 - 10 x 0.4
    expect(lines[0].toFeed).toBeCloseTo(696, 2);
  });

  it("zeroes To Feed and dispatch when the typed loss takes the last birds", () => {
    const { lines, total } = feedPlanLines([row()], {}, 10, 10);
    expect(lines[0].toFeed).toBe(0);
    expect(lines[0].dispatch).toBe(0);
    expect(total.toFeed).toBe(0);
  });

  it("is zero for a batch with no live birds even though required exceeds fed", () => {
    // What the server sends for such a flock is already zero ...
    const gone = row({ to_feed_kg: "0.00", suggested_dispatch_kg: "0.00" });
    const a = feedPlanLines([gone], {}, 0, 0).lines[0];
    expect([a.toFeed, a.dispatch]).toEqual([0, 0]);
    // ... and typing on the row does not bring a requirement back.
    const b = feedPlanLines([gone], { "13": 5 }, 0, 0).lines[0];
    expect([b.toFeed, b.dispatch]).toEqual([0, 0]);
  });

  it("works against an older server that sends neither new field nor live count", () => {
    const old = row({ to_feed_kg: undefined, suggested_dispatch_kg: undefined, future_per_bird_kg: undefined });
    const { lines } = feedPlanLines([old], {}, 0);
    expect(lines[0].toFeed).toBeCloseTo(700, 2);
  });

  it("splits dispatch with a sibling batch instead of subtracting the stock twice", () => {
    const { lines } = feedPlanLines(
      [row({ required_kg: "1000", fed_kg: "0", balance_kg: "600", sibling_to_feed_kg: "500" })],
      { "13": 1 }, 0, 500);
    // farm need 1499 + ... typed 1 kg: balance 599; farm need (999+500) - 599 = 900; share 900 x 999/1499
    expect(lines[0].dispatch).toBeCloseTo((900 * 999) / 1499, 2);
  });
});

// ---------------------------------------------------------------------------
// Leaving the form with something typed
// ---------------------------------------------------------------------------
import { createLeaveGuard, entryFormIsDirty, rowHasUnsavedEntry } from "./dailyEntry";

const blankShape = () => ({
  values: { mortality: "0", culls: "0" } as Record<string, string>,
  photos: { mortality: [], culls: [], feed: [], feed_2: [] } as Record<string, string[]>,
});
const typed = (values: Record<string, string>, photos: Record<string, string[]> = {}) => {
  const r = blankShape();
  return { values: { ...r.values, ...values }, photos: { ...r.photos, ...photos } };
};

describe("what counts as something typed", () => {
  it("a form left as it opened is clean", () => {
    expect(entryFormIsDirty([blankShape()], [blankShape()])).toBe(false);
  });
  it("zero, empty and 0.00 are all nothing", () => {
    expect(rowHasUnsavedEntry(typed({ mortality: "", culls: "0.00", feed_1_qty: "0" }), blankShape())).toBe(false);
  });
  it("typed mortality, culls, feed, weight, remarks, disease each count", () => {
    const cases: Record<string, string>[] = [{ mortality: "3" }, { culls: "1" }, { feed_1_qty: "50" }, { feed_2_qty: "5" },
      { avg_weight_gms: "120" }, { remarks: "wet litter" }, { diseases: "ND" }, { disease_remarks: "x" },
      { feed_1: "7" }];
    for (const v of cases) {
      expect(entryFormIsDirty([typed(v)], [blankShape()])).toBe(true);
    }
  });
  it("blank spaces in a remark are nothing", () => {
    expect(rowHasUnsavedEntry(typed({ remarks: "   " }), blankShape())).toBe(false);
  });
  it("a photo taken counts", () => {
    expect(entryFormIsDirty([typed({}, { mortality: ["file:///a.jpg"] })], [blankShape()])).toBe(true);
  });
  it("only picking a farm or taking the phone's own position is not an entry", () => {
    expect(rowHasUnsavedEntry(typed({ farm: "21", batch: "25", entry_latitude: "26.7" }), blankShape())).toBe(false);
  });
  it("a correction is dirty only when it differs from the saved record", () => {
    const saved = typed({ mortality: "5", feed_1_qty: "40" });
    expect(entryFormIsDirty([typed({ mortality: "5", feed_1_qty: "40.00" })], [saved])).toBe(false);
    expect(entryFormIsDirty([typed({ mortality: "6", feed_1_qty: "40" })], [saved])).toBe(true);
  });
  it("a second row with data is dirty even though the first row is clean", () => {
    expect(entryFormIsDirty([blankShape(), typed({ mortality: "2" })], [blankShape()])).toBe(true);
  });
});

describe("the leave guard", () => {
  const setup = (dirty: boolean) => {
    let release!: (discard: boolean) => void;
    const ask = jest.fn(() => new Promise<boolean>((r) => { release = r; }));
    const replay = jest.fn();
    const state = { dirty };
    const guard = createLeaveGuard({ isDirty: () => state.dirty, ask, replay });
    const press = (action: unknown = { type: "GO_BACK" }) => {
      const e = { preventDefault: jest.fn(), data: { action } };
      guard.handle(e);
      return e;
    };
    return { guard, ask, replay, state, press, answer: (d: boolean) => release(d) };
  };
  const flush = () => new Promise((r) => setImmediate(r));

  it("lets a clean form go with no question", () => {
    const t = setup(false);
    const e = t.press();
    expect(e.preventDefault).not.toHaveBeenCalled();
    expect(t.ask).not.toHaveBeenCalled();
  });

  it("stops a dirty form and asks", () => {
    const t = setup(true);
    const e = t.press();
    expect(e.preventDefault).toHaveBeenCalled();
    expect(t.ask).toHaveBeenCalledTimes(1);
    expect(t.replay).not.toHaveBeenCalled();
  });

  it("repeated Back presses while the question is open stay blocked and do not stack dialogs", () => {
    const t = setup(true);
    const events = [t.press(), t.press(), t.press()];
    events.forEach((e) => expect(e.preventDefault).toHaveBeenCalled());
    expect(t.ask).toHaveBeenCalledTimes(1);
  });

  it("Continue editing keeps the form, replays nothing, and asks again next time", async () => {
    const t = setup(true);
    t.press();
    t.answer(false);
    await flush();
    expect(t.replay).not.toHaveBeenCalled();
    expect(t.state.dirty).toBe(true);                // the guard never touches the form
    t.press();
    expect(t.ask).toHaveBeenCalledTimes(2);
  });

  it("Discard entry replays the stopped navigation once, and then lets it through", async () => {
    const t = setup(true);
    const action = { type: "GO_BACK", source: "header" };
    t.press(action);
    t.answer(true);
    await flush();
    expect(t.replay).toHaveBeenCalledTimes(1);
    expect(t.replay).toHaveBeenCalledWith(action);
    const e = t.press(action);                        // the replayed action arrives
    expect(e.preventDefault).not.toHaveBeenCalled();
    expect(t.ask).toHaveBeenCalledTimes(1);
  });

  it("a saved or durably queued entry never asks", () => {
    const t = setup(true);
    t.guard.allowLeave();                             // the save path calls this just before goBack
    const e = t.press();
    expect(e.preventDefault).not.toHaveBeenCalled();
    expect(t.ask).not.toHaveBeenCalled();
  });

  it("allowing the leave while a question is open does not strand the person", async () => {
    const t = setup(true);
    t.press();
    t.guard.allowLeave();                             // a queued save finished underneath the dialog
    const e = t.press();
    expect(e.preventDefault).not.toHaveBeenCalled();
    t.answer(false);
    await flush();
    expect(t.replay).not.toHaveBeenCalled();
  });

  it("a dialog that fails to show does not leave the form locked", async () => {
    const replay = jest.fn();
    let n = 0;
    const guard = createLeaveGuard({
      isDirty: () => true, replay,
      ask: () => (n++ === 0 ? Promise.reject(new Error("no ui")) : Promise.resolve(true)),
    });
    guard.handle({ preventDefault: jest.fn(), data: { action: 1 } });
    await flush();
    expect(guard.asking).toBe(false);
    guard.handle({ preventDefault: jest.fn(), data: { action: 2 } });
    await flush();
    expect(replay).toHaveBeenCalledWith(2);
  });
});

// ---------------------------------------------------------------------------
// A save where some rows go through and some are refused
// ---------------------------------------------------------------------------
import { keepFailedRows, partialSaveMessage, saveRefusalText } from "./dailyEntry";

describe("why a row was refused", () => {
  it("uses the field reasons when the API only says 'Validation failed.'", () => {
    const e = { message: "Validation failed.", fields: { mortality: ["Ensure this value is less than or equal to 2147483647."] } };
    expect(saveRefusalText(e)).toBe("Mortality: Ensure this value is less than or equal to 2147483647.");
  });
  it("names several fields and turns snake_case into words", () => {
    const e = { message: "Validation failed.", fields: { avg_weight_gms: ["Too many digits."], culls: ["Must be a whole number."] } };
    expect(saveRefusalText(e)).toBe("Avg weight gms: Too many digits.; Culls: Must be a whole number.");
  });
  it("keeps a specific message the server wrote", () => {
    const e = { message: "Pre-Starter Feed is short by 5 kg.", fields: { feed_1_qty: ["x"] } };
    expect(saveRefusalText(e)).toBe("Pre-Starter Feed is short by 5 kg.");
  });
  it("a whole-record rule reads without a field name", () => {
    expect(saveRefusalText({ message: "Validation failed.", fields: { non_field_errors: ["Entry already exists."] } }))
      .toBe("Entry already exists.");
  });
  it("falls back to the message, then to a plain sentence", () => {
    expect(saveRefusalText({ message: "Validation failed.", fields: {} })).toBe("Validation failed.");
    expect(saveRefusalText({ message: "", fields: {} })).toBe("Could not save.");
    expect(saveRefusalText(undefined)).toBe("Could not save.");
  });
  it("ignores empty reasons", () => {
    expect(saveRefusalText({ message: "Validation failed.", fields: { mortality: [""], culls: ["Bad."] } })).toBe("Culls: Bad.");
  });
});

describe("partial multi-row save", () => {
  const rowsFor = (...keys: string[]) => keys.map((key) => ({ key, ...typed({ mortality: "1" }) }));

  it("says how many saved and which row was refused, with the reason", () => {
    const text = partialSaveMessage(1, 2, ["FARMDE2-1: Mortality: Too large."]);
    expect(text).toBe("Saved 1 of 2. These were not saved:\nFARMDE2-1: Mortality: Too large.");
  });
  it("lists every refused row", () => {
    expect(partialSaveMessage(1, 3, ["A: x", "B: y"]).split("\n")).toEqual(["Saved 1 of 3. These were not saved:", "A: x", "B: y"]);
  });
  it("only the refused rows stay on screen, values intact", () => {
    const rows = rowsFor("r1", "r2", "r3");
    const kept = keepFailedRows(rows, new Set(["r2"]));
    expect(kept).toHaveLength(1);
    expect(kept[0]).toBe(rows[1]);                       // the same row, untouched
    expect(kept[0].values.mortality).toBe("1");
  });
  it("saved rows are not offered to a retry, so they cannot be posted twice", () => {
    let rows = rowsFor("r1", "r2");
    const posted: string[] = [];
    const submit = () => {
      const failed = new Set<string>();
      for (const r of rows) {
        posted.push(r.key);
        if (r.key === "r2") failed.add(r.key);           // the server refuses r2 every time
      }
      rows = keepFailedRows(rows, failed);
    };
    submit();
    submit();
    expect(posted).toEqual(["r1", "r2", "r2"]);          // r1 exactly once
  });
  it("when nothing is refused no row is kept", () => {
    expect(keepFailedRows(rowsFor("r1", "r2"), new Set())).toEqual([]);
  });
  it("the refused row is still unsaved work: the form stays dirty and Back asks", async () => {
    const kept = keepFailedRows(rowsFor("r1", "r2"), new Set(["r2"]));
    expect(entryFormIsDirty(kept, [blankShape()])).toBe(true);
    const ask = jest.fn(() => Promise.resolve(false));
    const guard = createLeaveGuard({ isDirty: () => entryFormIsDirty(kept, [blankShape()]), ask, replay: jest.fn() });
    const e = { preventDefault: jest.fn(), data: { action: 1 } };
    guard.handle(e);
    expect(e.preventDefault).toHaveBeenCalled();
    expect(ask).toHaveBeenCalledTimes(1);
  });
});


describe("feedAnalysis", () => {
  const curve = [
    { a: 4, w: 100, cf: 90 },
    { a: 6, w: 150, cf: 160 },
  ];
  const look = (over: Record<string, unknown> = {}) =>
    ({
      age_days: 5,
      live_birds: 1000,
      bs_curve: curve,
      consumed_per_bird_actual_g: "120",
      last_weight_g: "80",
      ...over,
    }) as unknown as DailyEntryLookup;

  it("reads the standard at this age off the breed curve", () => {
    const a = feedAnalysis(look(), 0, 0)!;
    expect(a.standardG).toBeCloseTo(125);
    expect(a.varianceG).toBeCloseTo(-5);
    expect(a.variancePct).toBeCloseTo(-4);
    expect(a.fcrTarget).toBeCloseTo(125 / 125);
  });

  it("works FCR from the weight typed today, else the last weighing", () => {
    expect(feedAnalysis(look(), 0, 0)!.weightSource).toBe("last");
    expect(feedAnalysis(look(), 0, 100)!.weightSource).toBe("today");
    expect(feedAnalysis(look(), 0, 100)!.fcrActual).toBeCloseTo(1.2);
  });

  it("counts feed typed today into the figure", () => {
    expect(feedAnalysis(look(), 10, 0)!.actualG).toBeCloseTo(130);
  });

  it("stays hidden with no curve, no birds or no feed history", () => {
    expect(feedAnalysis(look({ bs_curve: [] }), 0, 0)).toBeNull();
    expect(feedAnalysis(look({ live_birds: 0 }), 0, 0)).toBeNull();
    expect(feedAnalysis(look({ consumed_per_bird_actual_g: null }), 0, 0)).toBeNull();
  });

  it("gives no FCR when no weight is on hand", () => {
    const a = feedAnalysis(look({ last_weight_g: null }), 0, 0)!;
    expect(a.fcrActual).toBeNull();
    expect(a.varianceG).not.toBeNull();
  });
});

describe("lookupForPickedBatch", () => {
  const one = { id: 25, name: "FARMDE2-1", placed_on: "2026-07-21" };
  const two = { id: 30, name: "B-DASHBOARD-CHECK", placed_on: null };
  const full = (over: Partial<DailyEntryLookup> = {}): DailyEntryLookup => ({
    batch: 30, batch_name: "B-DASHBOARD-CHECK", batches: [two, one],
    age_days: 4, start_date: "2026-07-21", next_date: "2026-07-25",
    feed_phase: null, std_feed_kg: "0.02", std_weight_g: "56", std_note: null,
    bs_curve: [], cum_feed_before_kg: null, consumed_by_item: [],
    consumed_total_kg: null, consumed_per_bird_actual_g: null, live_birds: 2284,
    opening_birds: 2289, gps_notice: "notice",
    feed_plan: [{ item: 1, name: "Pre-Starter Feed" } as never],
    ...over,
  });

  it("shows nothing of the server's default batch until one is picked", () => {
    const v = lookupForPickedBatch(full(), "")!;
    expect(v.batch).toBeNull();
    expect(v.live_birds).toBe(0);
    expect(v.opening_birds).toBeUndefined();
    expect(v.feed_plan).toBeUndefined();
    // the picker, the day and the farm's notice survive
    expect(v.batches).toHaveLength(2);
    expect(v.next_date).toBe("2026-07-25");
    expect(v.gps_notice).toBe("notice");
  });

  it("hides the old batch's figures while the picked batch is still loading", () => {
    const v = lookupForPickedBatch(full({ batch: 30 }), "25")!;
    expect(v.batch).toBeNull();
    expect(v.feed_plan).toBeUndefined();
  });

  it("shows the lookup once it is the picked batch's own", () => {
    const l = full({ batch: 25, batch_name: "FARMDE2-1" });
    expect(lookupForPickedBatch(l, "25")).toBe(l);
  });

  it("never touches a farm with a single open batch", () => {
    const l = full({ batches: [one], batch: 25 });
    expect(lookupForPickedBatch(l, "")).toBe(l);
    expect(lookupForPickedBatch(l, undefined)).toBe(l);
  });

  it("passes a missing lookup through", () => {
    expect(lookupForPickedBatch(null, "25")).toBeNull();
  });
});

describe("feedPlanLines — over-fed feed comes off the next one", () => {
  const mk = (item: number, name: string, req: string, sent: string, fed: string, bal: string) => ({
    item, name, cap_per_bird_kg: "1", per_bird_fed_kg: "0", future_per_bird_kg: "0.1",
    required_kg: req, sent_kg: sent, fed_kg: fed, balance_kg: bal, remaining_kg: "0", excess_kg: null,
  }) as any;
  const plan = [
    mk(1, "Pre Starter", "750.50", "710.00", "710.00", "0.00"),
    mk(2, "Starter", "2055.80", "2535.00", "2400.00", "135.00"),
    mk(3, "Finisher", "2530.50", "0.00", "0.00", "0.00"),
  ];
  const { lines, total } = feedPlanLines(plan, {}, 0, 1000);

  it("takes Starter's 344.2 over-feeding off Finisher", () => {
    expect(lines.map((l) => l.toFeed.toFixed(1))).toEqual(["40.5", "0.0", "2186.3"]);
    expect(lines[2].carryIn).toBeCloseTo(344.2, 1);
    expect(lines[2].required).toBeCloseTo(2530.5, 1);   // its own requirement stays visible
  });

  it("totals remaining as required less consumed", () => {
    expect(total.required).toBeCloseTo(5336.8, 1);
    expect(total.fed).toBeCloseTo(3110, 1);
    expect(total.toFeed).toBeCloseTo(2226.8, 1);
    expect(total.dispatch).toBeCloseTo(2226.8, 1);
  });

  it("shows the 135 kg still in store as Extra", () => {
    expect(lines.map((l) => l.extra)).toEqual([0, 135, 0]);
    expect(total.extra).toBeCloseTo(135, 1);
  });
});
