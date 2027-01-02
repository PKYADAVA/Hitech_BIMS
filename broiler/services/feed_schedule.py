"""Bulk readers for the Feed Scheduling report.

The Daily Entry feed summary works one flock at a time: its departures, the
farm's stock and what was sent to the batch are each a handful of queries. The
report covers every open flock of a branch, so the same three facts are read
here for many batches at once - a fixed number of queries however many flocks
there are - using the very same sources:

* departures: ``feed_ledger.departure_sources`` (deaths, culls, sales, posted
  lifting challans not yet billed), read for many batches in three queries;
* the farm's stock and what was booked to each batch: the movement replay in
  ``inventory.services.item_summary``, run once per feed item instead of once
  per farm and feed.

Nothing here decides a figure. ``feed_requirement`` does the arithmetic.
"""
from datetime import timedelta
from decimal import Decimal

Z = Decimal("0")


def departures_by_age_bulk(batches):
    """``{batch_id: {age: birds}}`` for every bird that has left each batch.

    ``batches`` is a list of ``(batch_id, placed_on, as_of)``; a bird counts if
    it left on or before ``as_of`` (the same cut as ``_departures_by_age`` read
    with ``before_date = as_of + 1 day``). Age is days since placement, the
    placement day being age 0. A batch with no placement date has none.
    """
    from broiler.models import BirdSale, DailyEntry, LiftingChallan
    info = {bid: (placed_on, as_of) for bid, placed_on, as_of in batches if placed_on}
    if not info:
        return {}
    ids = list(info)
    out = {bid: {} for bid in ids}

    def add(bid, day, birds):
        placed_on, as_of = info[bid]
        if not birds or birds <= 0 or day > as_of:
            return
        age = max((day - placed_on).days, 0)
        out[bid][age] = out[bid].get(age, 0) + int(birds)

    for r in DailyEntry.objects.filter(batch_id__in=ids).values("batch_id", "date", "mortality", "culls"):
        add(r["batch_id"], r["date"], r["mortality"] or 0)
        add(r["batch_id"], r["date"], r["culls"] or 0)
    for r in BirdSale.objects.filter(batch_id__in=ids).values("batch_id", "date", "birds"):
        add(r["batch_id"], r["date"], r["birds"] or 0)
    for r in (LiftingChallan.objects
              .filter(batch_id__in=ids, status=LiftingChallan.STATUS_POSTED, bird_sale__isnull=True)
              .values("batch_id", "date", "total_birds")):
        add(r["batch_id"], r["date"], r["total_birds"] or 0)
    return out


def farm_feed_positions(farm_asof, item_ids):
    """What each farm holds of each feed, and what was booked to each batch.

    ``farm_asof`` is a set of ``(farm_id, as_of)``; the answer is keyed
    ``(farm_id, as_of, item_id)`` and holds

    * ``pool``  - the farm's stock through ``as_of``: everything that arrived,
      less everything that left, less what every flock there has fed. One pile
      shared by all the farm's flocks, as in the Daily Entry. Never clamped: a
      farm that has fed more than it was ever sent reads negative.
    * ``in`` / ``out`` - arrivals and departures booked to each batch id
      (``None`` for movements booked to no batch), feeding left out. Their
      difference is what the Daily Entry calls "Sent" to that batch.
    """
    from inventory.services.item_summary import _collect
    by_farm = {}
    for farm_id, as_of in farm_asof:
        by_farm.setdefault(farm_id, set()).add(as_of)
    if not by_farm or not item_ids:
        return {}
    latest = max(a for days in by_farm.values() for a in days)
    out = {}
    for item_id in item_ids:
        for m in _collect(None, latest, None, item_id):
            kind, farm_id = m["loc"]
            if kind != "farm" or farm_id not in by_farm:
                continue
            for as_of in by_farm[farm_id]:
                if m["date"] > as_of:
                    continue
                cell = out.setdefault((farm_id, as_of, item_id), {"pool": Z, "in": {}, "out": {}})
                arriving = m["dir"] == "in"
                cell["pool"] += m["qty"] if arriving else -m["qty"]
                if m["src"] == "daily_entry":
                    continue
                bucket = cell["in"] if arriving else cell["out"]
                bucket[m["batch"]] = bucket.get(m["batch"], Z) + m["qty"]
    return out
