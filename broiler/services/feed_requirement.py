"""Mortality-adjusted lifetime feed requirement — the one place it is worked out.

The Feed Summary (Daily Entry, web and phone) shows, per feed:

    REQUIRED  SENT  FED  BALANCE  TO FEED   (+ suggested dispatch)

REQUIRED is the lifetime allowance for the birds placed, less the allowance the
departed birds will never eat:

    required = placed x phase cap
             - sum over departures of (birds x future entitlement per bird)

The *future entitlement* of a bird that leaves on age ``d`` is the part of the
phase's per-bird cap that falls on days strictly after ``d`` — the bird keeps
the full standard through the day it left and gives back only what comes after.
Each departure group is worked out separately, per phase, so a death on day 2
and a death on day 10 give back different amounts, and a death after a phase
has ended gives back nothing from it.

Daily weights come from the breed's Standard (feed intake per day) and the
phase boundaries from the Feed Phase Master. The phase cap is spread over the
phase's days in proportion to the daily standard, so the phase total is always
the cap even if the standard's daily figures do not sum to it exactly. Where a
breed has no standard rows the cap is spread evenly over the days.

Pure arithmetic: nothing here reads the database, so every figure is checkable
by hand. The caller gathers the placements, the departures and the standard.
Decimal throughout; callers round for display only.
"""
from decimal import Decimal

ZERO = Decimal("0")


def _dec(v):
    return v if isinstance(v, Decimal) else Decimal(str(v if v is not None else 0))


def future_entitlement_per_bird(cap, from_age, to_age, left_on_age, daily_std=None, last_age=None):
    """Kg per bird of this phase's cap that falls on days after ``left_on_age``.

    ``to_age`` None means the phase runs on; ``last_age`` then names the last
    day it can be reasoned about (the end of the breed's standard). Returns
    ``None`` when the phase is open-ended, the bird left inside it and there is
    no last day to spread the cap over — the caller flags that rather than
    guess.

    ``daily_std`` maps age -> that day's standard feed intake. Missing days, or
    a standard summing to nothing, fall back to an even spread.
    """
    cap = _dec(cap)
    if cap <= 0:
        return ZERO
    end = to_age if to_age is not None else last_age
    if left_on_age < from_age:
        return cap                       # left before the phase began: owes all of it back
    if to_age is not None and left_on_age >= to_age:
        return ZERO                      # phase already over: nothing to give back
    if end is None:
        return None                      # open-ended phase, nothing to bound it
    if left_on_age >= end:
        return ZERO
    days = range(from_age, end + 1)
    if daily_std:
        weights = {a: _dec(daily_std.get(a)) for a in days}
        if any(w <= 0 for w in weights.values()):
            # A standard exists but has a hole inside this phase. Measured and
            # invented days are never mixed, and an even spread is not
            # substituted silently: the line is reported unresolved (None) and
            # left unadjusted until the standard is completed.
            return None
    else:
        # No standard at all for the breed: an explicit, flagged basis
        # ("even_spread" in ``line_basis``), not a silent fallback.
        weights = {a: Decimal(1) for a in days}
    total = sum(weights.values(), ZERO)
    if total <= 0:
        return ZERO
    after = sum((w for a, w in weights.items() if a > left_on_age), ZERO)
    return cap * after / total


def standard_gaps(from_age, to_age, daily_std, last_age):
    """Ages inside the phase the standard has no usable figure for ([] if the
    standard is complete, or if the breed has no standard at all)."""
    end = to_age if to_age is not None else last_age
    if not daily_std or end is None:
        return []
    return [a for a in range(from_age, end + 1) if _dec(daily_std.get(a)) <= 0]


def line_basis(line, daily_std, last_age):
    """How a phase line's daily weights are known: ``standard`` (complete),
    ``even_spread`` (breed has no standard rows) or ``unresolved`` (a hole in
    the standard, or an open-ended phase with nothing to bound it)."""
    if not daily_std:
        return "unresolved" if line["to_age"] is None and last_age is None else "even_spread"
    if standard_gaps(line["from_age"], line["to_age"], daily_std, last_age):
        return "unresolved"
    return "standard"


def future_curve(cap, from_age, to_age, daily_std, last_age, up_to_age):
    """{age: kg per bird given back if a bird leaves that day}, ages 0..up_to_age.

    Lets a client price an unsaved loss on an earlier day with the server's
    own figures instead of re-deriving the standard."""
    out = {}
    for a in range(0, up_to_age + 1):
        f = future_entitlement_per_bird(cap, from_age, to_age, a, daily_std, last_age)
        out[a] = ZERO if f is None else f
    return out


def row_position(required, fed, balance, future_per_bird, live, lost=0, typed=0,
                 sibling_to_feed=0, carry_in=0):
    """One feed line's To Feed and Suggested Dispatch — the single rule.

    ``required``/``fed``/``balance`` are the saved figures; ``lost`` birds booked
    as dead or culled on the unsaved row give back ``future_per_bird`` kg each;
    ``typed`` kg is about to be fed; ``live`` is the flock before this row's
    losses. ``sibling_to_feed`` is what the farm's other active batches still
    need of the same feed.

    * No live birds after the losses -> nothing left to feed, so To Feed and
      dispatch are both zero.
    * Farm stock is one pile. Dispatch is worked out for the whole farm
      (all batches' To Feed less the stock) and this batch is shown its share,
      pro rata to its To Feed, so sibling batches never each subtract the same
      stock. With no siblings this is simply max(0, To Feed - Balance).

    * ``carry_in`` is what the earlier feeds of the programme were fed past
      their own requirement (Pre Starter, then Starter, then Finisher). That
      over-feeding is the flock's feed already eaten, so it comes off this
      feed's requirement; ``carry_out`` hands on whatever is still unabsorbed.
    * ``extra`` is the stock at the farm beyond what the farm still needs of
      this feed: max(0, balance - farm To Feed).

    The server uses this function for saved rows; the web panel and the phone
    carry a line-for-line copy, checked against the same test vectors
    (mobile/src/domain/feedSummaryVectors.json).
    """
    required, fed, balance = _dec(required), _dec(fed), _dec(balance)
    live_after = _dec(live) - _dec(lost)
    required_after = required - _dec(lost) * _dec(future_per_bird) - _dec(carry_in)
    fed_after = fed + _dec(typed)
    balance_after = balance - _dec(typed)
    to_feed_kg = max(ZERO, required_after - fed_after) if live_after > 0 else ZERO
    farm_to_feed = to_feed_kg + _dec(sibling_to_feed)
    farm_dispatch = max(ZERO, farm_to_feed - balance_after)
    share = farm_dispatch * to_feed_kg / farm_to_feed if farm_to_feed > 0 else ZERO
    return {"to_feed": to_feed_kg, "dispatch": share, "farm_dispatch": farm_dispatch,
            "farm_to_feed": farm_to_feed, "required": required_after,
            "fed": fed_after, "balance": balance_after,
            "carry_out": max(ZERO, fed_after - required_after),
            "extra": max(ZERO, balance_after - farm_to_feed)}


def mortality_adjustment(lines, departures, daily_std, last_age):
    """Allowance handed back by the departed, per feed item.

    ``lines``       [{"item": id, "from_age", "to_age", "cap"}], one per phase.
    ``departures``  {age: birds} — every bird that has left, by the age it left
                    at (deaths, culls, sales and lifted birds, each counted
                    once by the caller).

    Returns ``({item: kg}, ledger, unresolved)``. ``ledger`` is the audit trail
    — one row per (age, item) with the birds, the entitlement per bird and the
    kg given back — and ``unresolved`` lists items whose adjustment could not
    be bounded (open-ended phase with no standard), left unadjusted.
    """
    adj, ledger, unresolved = {}, [], set()
    for age in sorted(departures):
        birds = _dec(departures[age])
        if birds <= 0:
            continue
        for ln in lines:
            fut = future_entitlement_per_bird(ln["cap"], ln["from_age"], ln["to_age"],
                                              age, daily_std, last_age)
            if fut is None:
                unresolved.add(ln["item"])
                continue
            if fut == 0:
                continue
            kg = birds * fut
            adj[ln["item"]] = adj.get(ln["item"], ZERO) + kg
            ledger.append({"age": age, "item": ln["item"], "birds": int(birds),
                           "per_bird_kg": fut, "kg": kg})
    return adj, ledger, unresolved


def required_by_item(lines, placed, departures, daily_std, last_age):
    """``({item: required kg}, ledger, unresolved)`` for the birds placed."""
    adj, ledger, unresolved = mortality_adjustment(lines, departures, daily_std, last_age)
    placed = _dec(placed)
    out = {}
    for ln in lines:
        out[ln["item"]] = out.get(ln["item"], ZERO) + _dec(ln["cap"]) * placed
    for item, kg in adj.items():
        out[item] -= kg
    return out, ledger, unresolved


def to_feed(required, fed):
    """Still to be fed against the lifetime requirement; never negative."""
    return max(ZERO, _dec(required) - _dec(fed))


def suggested_dispatch(to_feed_kg, balance):
    """What more has to reach the farm to cover the rest of the requirement.

    A calculation, not a transaction: nothing is sent until an authorised user
    posts a feed issue.
    """
    return max(ZERO, _dec(to_feed_kg) - _dec(balance))


# ---------------------------------------------------------------------------
# Scheduled to date, and carry-over, for the Feed Scheduling report.
#
# Same rules as ``future_entitlement_per_bird`` above, read the other way: a
# phase's cap is spread over its days in proportion to the daily standard, and
# a bird that leaves on age d eats through day d and nothing after. Required is
# the whole lifetime of that; *scheduled to date* is the part of it that falls
# on days up to today, for the birds that were actually there on each day.
# ---------------------------------------------------------------------------

def daily_entitlement(cap, from_age, to_age, daily_std=None, last_age=None):
    """``({age: kg per bird that day}, basis)`` for one phase line.

    The phase total is always ``cap``: each day takes its share of the cap in
    proportion to the daily standard. ``basis`` is ``standard`` (every day has a
    figure), ``even_spread`` (the breed has no standard at all) or
    ``unresolved`` (a hole in the standard, or an open-ended phase with nothing
    to bound it) - in which case the dict is empty and nothing is invented.
    """
    cap = _dec(cap)
    end = to_age if to_age is not None else last_age
    if cap <= 0 or end is None or end < from_age:
        return {}, "unresolved"
    days = range(from_age, end + 1)
    if daily_std:
        weights = {a: _dec(daily_std.get(a)) for a in days}
        if any(w <= 0 for w in weights.values()):
            return {}, "unresolved"
        basis = "standard"
    else:
        weights = {a: Decimal(1) for a in days}
        basis = "even_spread"
    total = sum(weights.values(), ZERO)
    if total <= 0:
        return {}, "unresolved"
    return {a: cap * w / total for a, w in weights.items()}, basis


def eligible_birds(placed, departures, age):
    """Birds fed on ``age``: placed, less every bird that left on an earlier
    day. A bird keeps the full day it leaves on, as in the requirement."""
    gone = sum((_dec(n) for a, n in departures.items() if a < age), ZERO)
    return max(ZERO, _dec(placed) - gone)


def scheduled_by_item(lines, placed, departures, daily_std, last_age, age):
    """What each feed should have delivered by ``age`` (inclusive), and today's
    own allowance, for the birds actually eligible on each day.

    Returns ``(by_item, basis)`` where ``by_item[item]`` is
    ``{"to_date": kg, "day": kg, "day_per_bird": kg}`` and ``basis[item]`` is
    the worst basis across the item's lines. An item with an unresolved line is
    left out of ``by_item`` (the caller shows a dash) rather than guessed.
    ``to_date`` at the end of the programme equals ``required_by_item``.
    """
    by_item, basis, bad = {}, {}, set()
    rank = {"standard": 0, "even_spread": 1, "unresolved": 2}
    for ln in lines:
        if _dec(ln["cap"]) <= 0:
            continue                     # no allowance, so nothing to schedule
        ent, b = daily_entitlement(ln["cap"], ln["from_age"], ln["to_age"], daily_std, last_age)
        item = ln["item"]
        if rank[b] >= rank[basis.get(item, "standard")]:
            basis[item] = b
        if b == "unresolved":
            bad.add(item)
            continue
        acc = by_item.setdefault(item, {"to_date": ZERO, "day": ZERO, "day_per_bird": ZERO})
        for a, kg in ent.items():
            if a <= age:
                acc["to_date"] += kg * eligible_birds(placed, departures, a)
            if a == age:
                acc["day"] += kg * eligible_birds(placed, departures, a)
                acc["day_per_bird"] += kg
    for item in bad:
        by_item.pop(item, None)
    return by_item, basis


def carry_in_by_item(order, required, fed):
    """Feed already eaten past its own requirement, handed to the next feed.

    ``order`` lists the feed items in programme order; ``required`` and ``fed``
    map item -> kg. Returns ``{item: carry_in}``: the over-feeding of the feeds
    before it, taken off its requirement. The same chain ``row_position`` runs
    one row at a time (``carry_out = max(0, fed - (required - carry_in))``),
    written once here so the report cannot count it twice.
    """
    out, carry = {}, ZERO
    for item in order:
        out[item] = carry
        net = _dec(required.get(item)) - carry
        carry = max(ZERO, _dec(fed.get(item)) - net)
    return out


def standard_intake_to_date(daily_std, placed, departures, age):
    """kg the breed's own daily standard says the flock should have eaten by
    ``age`` (inclusive): each day's standard intake for the birds eligible that
    day, from day 1. ``None`` when the standard is missing or has a hole in
    1..age - the caller keeps whatever it used before rather than invent a day.

    Unlike ``scheduled_by_item`` this is the breed benchmark itself, not the
    feed programme's phase caps, so it is not scaled to a cap; it is
    mortality-adjusted the same way.
    """
    if not daily_std or age is None:
        return None
    if age < 1:
        return ZERO
    days = range(1, age + 1)
    if any(_dec(daily_std.get(a)) <= 0 for a in days):
        return None
    return sum((_dec(daily_std[a]) * eligible_birds(placed, departures, a) for a in days), ZERO) / 1000


def flock_figures(lines, placed, departures, daily_std, age, fed):
    """Everything the feed engine says about one flock on one day, in one call.

    ``lines`` are the phase lines (item, from_age, to_age, cap), ``fed`` maps
    item -> kg fed. Returns ``required`` (lifetime requirement), ``carry`` (feed
    already eaten past an earlier feed's requirement, handed to the next),
    ``net`` (required less carry), ``sched``/``basis`` (see
    ``scheduled_by_item``) and ``unresolved``. Every report that works out a
    flock's requirement, schedule or cap calls this, so they cannot disagree.
    """
    last_age = max(daily_std) if daily_std else None
    required, _ledger, unresolved = required_by_item(lines, placed, departures, daily_std, last_age)
    sched, basis = ({}, {})
    if age is not None and age >= 0:
        sched, basis = scheduled_by_item(lines, placed, departures, daily_std, last_age, age)
    first_age = {}
    for ln in lines:
        first_age[ln["item"]] = min(first_age.get(ln["item"], 10**6), ln["from_age"] or 0)
    order = sorted(required, key=lambda i: (first_age.get(i, 10**6), i))
    carry = carry_in_by_item(order, required, {i: _dec(fed.get(i)) for i in order})
    net = {i: max(ZERO, required[i] - carry.get(i, ZERO)) for i in required}
    return {"required": required, "carry": carry, "net": net, "sched": sched,
            "basis": basis, "unresolved": unresolved, "last_std_age": last_age}


def cap_position(fed, required, carry=ZERO):
    """Where a flock stands against a feed's phase cap: ``(reached, ratio)``.

    The cap is a kg-per-bird allowance, so for a flock that has lost birds the
    honest total is the engine's requirement (each departed bird owed only what
    it would have eaten). Feed eaten past an earlier feed's requirement counts
    towards this one. ``reached`` is exactly ``fed + carry >= required`` - the
    point the engine's To Feed hits zero; ``ratio`` is fed + carry over
    required, or ``None`` when nothing is required.
    """
    required = _dec(required)
    eaten = _dec(fed) + _dec(carry)
    if required <= 0:
        return False, None
    return eaten >= required, eaten / required
