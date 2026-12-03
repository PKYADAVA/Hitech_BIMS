"""Egg production figures: hen-day, hen-housed, the daily flock reconciliation and
egg stock by grade.

Read-only, derived from posted documents and the bird ledger. Several collection
rounds in a day add their eggs together but share ONE flock population, so a
second round never counts the birds again.

Formulas (as specified for the module):
    hen-day %        = eggs produced that day / average live birds that day x 100
    hen-housed       = cumulative eggs / birds originally housed (eggs per hen housed), and
                       the recent rate eggs / (birds housed x days) x 100
    average birds    = (birds at the start of the day + birds at its end) / 2
"""
from datetime import date as _date
from datetime import timedelta
from decimal import Decimal

from django.db.models import Sum

from layer.models import (LayerBirdLedger, LayerDailyRecord, LayerEggCollection, LayerEggGrade,
                          LayerFarm, LayerFlock, LayerShed, LayerStockSettings, WorkflowDocument)
from layer.services.standards import line_for, standard_for, variance_pct

ZERO = Decimal("0")


def _pct(numerator, denominator, places="0.1"):
    if not denominator:
        return None
    return (Decimal(numerator) * 100 / Decimal(denominator)).quantize(Decimal(places))


def percent(numerator, denominator, places="0.1"):
    """``numerator`` as a percentage of ``denominator``; ``None`` where there is nothing to divide by."""
    return _pct(numerator, denominator, places)


def opening_birds(flock, shed, day):
    return (LayerBirdLedger.objects.filter(flock=flock, shed=shed, date__lt=day)
            .aggregate(t=Sum("quantity"))["t"] or 0)


def closing_birds(flock, shed, day):
    return (LayerBirdLedger.objects.filter(flock=flock, shed=shed, date__lte=day)
            .aggregate(t=Sum("quantity"))["t"] or 0)


def average_birds(flock, shed, day):
    """Average live birds in one shed on one day: the mean of its start and end."""
    return (Decimal(opening_birds(flock, shed, day)) + Decimal(closing_birds(flock, shed, day))) / 2


def _collections(flock, day=None, shed=None, start=None, end=None):
    qs = LayerEggCollection.objects.filter(flock=flock, status=WorkflowDocument.POSTED)
    if shed is not None:
        qs = qs.filter(shed=shed)
    if day is not None:
        qs = qs.filter(date=day)
    if start:
        qs = qs.filter(date__gte=start)
    if end:
        qs = qs.filter(date__lte=end)
    return qs


def egg_counts(qs):
    """Totals by class and overall for a queryset of collections."""
    fields = LayerEggCollection.GRADEABLE + LayerEggCollection.WASTAGE
    agg = qs.aggregate(**{f: Sum(f) for f in fields})
    counts = {f: agg[f] or 0 for f in fields}
    counts["gradeable"] = sum(counts[f] for f in LayerEggCollection.GRADEABLE)
    counts["wastage"] = sum(counts[f] for f in LayerEggCollection.WASTAGE)
    counts["total"] = counts["gradeable"] + counts["wastage"]
    return counts


def hen_day_pct(flock, day, shed=None, shed_ids=None):
    """Hen-day production for one day, for one shed, some sheds (``shed_ids``) or the whole flock.

    The numerator is every egg laid (all rounds, all classes); the denominator is
    the average live birds, counted once however many rounds there were.
    """
    return _pct(*hen_day_parts(flock, day, shed=shed, shed_ids=shed_ids))


def hen_day_parts(flock, day, shed=None, shed_ids=None):
    """``(eggs laid, average live birds)`` behind ``hen_day_pct``, for adding days together."""
    sheds = [shed] if shed is not None else list(
        LayerShed.objects.filter(pk__in=flock.ledger.values_list("shed_id", flat=True)))
    collections = _collections(flock, day=day, shed=shed)
    if shed_ids is not None:
        sheds = [s for s in sheds if s.pk in shed_ids]
        collections = collections.filter(shed_id__in=shed_ids)
    eggs = egg_counts(collections)["total"]
    birds = sum(average_birds(flock, s, day) for s in sheds)
    return eggs, birds


def hen_day_parts_many(flock_ids, keys, shed_ids=None):
    """``hen_day_parts`` for many ``(flock id, day)`` pairs at once: ``{(flock id, day): (eggs laid, average live
    birds)}``, the same figures asked of the database four times in all instead of several times for each pair.
    The eggs are every posted collection of the flock on the day (in ``shed_ids`` when given); the birds are the
    mean of each shed's opening and closing birds, over the sheds the flock has ever had birds in."""
    from bisect import bisect_left, bisect_right
    from collections import defaultdict
    fields = LayerEggCollection.GRADEABLE + LayerEggCollection.WASTAGE
    flock_ids = list(flock_ids)
    collections = LayerEggCollection.objects.filter(flock_id__in=flock_ids, status=WorkflowDocument.POSTED)
    if shed_ids is not None:
        collections = collections.filter(shed_id__in=shed_ids)
    eggs = defaultdict(int)
    for row in (collections.values("flock_id", "date").order_by("flock_id", "date")
                .annotate(**{f"s_{f}": Sum(f) for f in fields})):
        eggs[row["flock_id"], row["date"]] += sum(row[f"s_{f}"] or 0 for f in fields)
    sheds = defaultdict(set)                                         # flock -> sheds it has had birds in
    running = {}                                                     # (flock, shed) -> (days, running totals)
    by_day = defaultdict(dict)
    for row in (LayerBirdLedger.objects.filter(flock_id__in=flock_ids).values("flock_id", "shed_id", "date")
                .order_by("flock_id", "shed_id", "date").annotate(t=Sum("quantity"))):
        by_day[row["flock_id"], row["shed_id"]][row["date"]] = row["t"]
        sheds[row["flock_id"]].add(row["shed_id"])
    for key, days in by_day.items():
        ordered = sorted(days)
        totals, held = [], 0
        for day in ordered:
            held += days[day]
            totals.append(held)
        running[key] = (ordered, totals)
    out = {}
    for flock_id, day in keys:
        mine = sheds[flock_id] if shed_ids is None else [s for s in sheds[flock_id] if s in shed_ids]
        birds = 0
        for shed_id in mine:
            ordered, totals = running[flock_id, shed_id]
            before, upto = bisect_left(ordered, day), bisect_right(ordered, day)
            opening = totals[before - 1] if before else 0
            closing = totals[upto - 1] if upto else 0
            birds += (Decimal(opening) + Decimal(closing)) / 2
        out[flock_id, day] = (eggs.get((flock_id, day), 0), birds)
    return out


def hen_housed(flock, as_of=None, days=7):
    """Hen-housed production.

    Two figures, because "cumulative eggs / birds housed x 100" can be read two ways:

    * ``per_hen``: cumulative eggs per hen originally housed. This is what breed
      guides publish and what the production standard stores (``hen_housed_eggs``).
      Includes any eggs an opening-balance flock laid before go-live.
    * ``pct``: the production rate over the last ``days`` days,
      eggs / (birds housed x days) x 100 - the same idea as hen-day, but against the
      birds *originally housed* rather than those alive, so mortality shows up in it.
      Divides by the days that had eggs recorded, not by calendar days.
    """
    as_of = as_of or _date.today()
    counted = egg_counts(_collections(flock, end=as_of))["total"]
    eggs = counted + (flock.opening_eggs_laid or 0)         # plus any laid before go-live
    housed = flock.birds_housed()
    window = _collections(flock, start=as_of - timedelta(days=days - 1), end=as_of)
    recent = egg_counts(window)["total"]
    recorded_days = window.values("date").distinct().count()
    return {"eggs": eggs, "counted": counted, "opening": flock.opening_eggs_laid or 0, "housed": housed,
            "per_hen": (Decimal(eggs) / housed).quantize(Decimal("0.01")) if housed else None,
            "window_days": recorded_days,
            "pct": _pct(recent, housed * recorded_days) if housed and recorded_days else None}


def daily_reconciliation(flock, start, end, shed=None):
    """One row per shed per day that had any bird or egg movement, proving the
    population: opening + moved in - dead - culled = closing, with the day's eggs.

    ``check`` is OK only when the dead and culled birds in the ledger equal those on
    the posted daily records and a record exists whenever eggs were collected.
    """
    ledger = LayerBirdLedger.objects.filter(flock=flock, date__gte=start, date__lte=end)
    colls = _collections(flock, start=start, end=end)
    records = LayerDailyRecord.objects.filter(flock=flock, status=WorkflowDocument.POSTED,
                                              date__gte=start, date__lte=end)
    if shed is not None:
        ledger, colls, records = ledger.filter(shed=shed), colls.filter(shed=shed), records.filter(shed=shed)
    keys = set(ledger.values_list("shed_id", "date")) | set(colls.values_list("shed_id", "date")) \
        | set(records.values_list("shed_id", "date"))
    sheds = LayerShed.objects.in_bulk({k[0] for k in keys})
    rows = []
    for shed_id, day in sorted(keys, key=lambda k: (k[1], sheds[k[0]].name)):
        sh = sheds[shed_id]
        day_rows = LayerBirdLedger.objects.filter(flock=flock, shed=sh, date=day)

        def moved(*types, positive=None):
            qs = day_rows.filter(movement_type__in=types)
            if positive is True:
                qs = qs.filter(quantity__gt=0)
            return qs.aggregate(t=Sum("quantity"))["t"] or 0

        opening = opening_birds(flock, sh, day)
        closing = closing_birds(flock, sh, day)
        dead = -moved(LayerBirdLedger.MORTALITY)
        culled = -moved(LayerBirdLedger.CULLING)
        other = closing - opening + dead + culled              # placements and anything else added or removed
        eggs = egg_counts(_collections(flock, day=day, shed=sh))
        rec = records.filter(shed=sh, date=day)
        rec_dead = rec.aggregate(t=Sum("mortality"))["t"] or 0
        rec_cull = rec.aggregate(t=Sum("culls"))["t"] or 0
        has_record = rec.exists()
        ok = (rec_dead == dead and rec_cull == culled) and (has_record or not eggs["total"])
        rows.append({"date": day, "shed": sh, "opening": opening, "in": other, "dead": dead, "culled": culled,
                     "closing": closing, "eggs": eggs, "has_record": has_record,
                     "hen_day": _pct(eggs["total"], (Decimal(opening) + Decimal(closing)) / 2),
                     "check": "OK" if ok else "Check"})
    return rows


def stock_by_grade(farm=None, farms=None, as_of=None):
    """Egg stock now (or at the end of ``as_of``), by grade and by egg store, straight from the inventory.

    Returns (rows, totals_by_grade). Layer holds no egg stock of its own: this reads
    the same figures the Inventory stock reports do.
    """
    from inventory.models import warehouse_item_stock

    if farm is not None:
        farms = [farm]
    elif farms is None:                                  # none given means every farm; an empty list means none
        farms = list(LayerFarm.objects.filter(is_active=True, egg_store__isnull=False))
    stores = {}
    for f in farms:
        if f.egg_store_id:
            stores.setdefault(f.egg_store_id, f.egg_store)
    grades = list(LayerEggGrade.objects.filter(is_active=True).select_related("item"))
    ungraded = LayerStockSettings.get_solo().ungraded_egg_item
    columns = ([("Ungraded", ungraded)] if ungraded else []) + [(g.code, g.item) for g in grades]
    rows, totals = [], {label: ZERO for label, _ in columns}
    for store in stores.values():
        row = {"store": store, "cells": []}
        for label, item in columns:
            qty = warehouse_item_stock(item.pk, store.pk, as_of_date=as_of)
            row["cells"].append(qty)
            totals[label] += qty
        rows.append(row)
    return {"labels": [c[0] for c in columns], "rows": rows, "totals": totals}


def summary(flock, as_of=None):
    """Laying figures for the flock page: latest recorded day, hen-day against the
    standard, eggs per hen housed against the standard, and wastage."""
    as_of = as_of or _date.today()
    last = (_collections(flock, end=as_of).order_by("-date").values_list("date", flat=True).first())
    if last is None:
        return None
    std = standard_for(flock.breed, last)
    line = line_for(std, flock.age_weeks(last))
    counts = egg_counts(_collections(flock, day=last))
    hd = hen_day_pct(flock, last)
    hh = hen_housed(flock, as_of)
    return {"date": last, "eggs": counts, "hen_day": hd,
            "hen_day_standard": line.hen_day_pct if line else None,
            "hen_day_vs_standard": variance_pct(hd, line.hen_day_pct) if line and hd is not None else None,
            "hen_housed": hh,
            "hen_housed_standard": line.hen_housed_eggs if line else None,
            "wastage_pct": _pct(counts["wastage"], counts["total"], "0.01")}
