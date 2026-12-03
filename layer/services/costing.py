"""Flock costing and profitability, derived on demand from posted documents.

Nothing here is stored: every figure is recomputed from the documents, so a corrected
or cancelled document changes the numbers on the next look, and the cost ledger can
never disagree with the documents behind it.

Costs charged to a flock
------------------------
* **Chicks**   - the amount on each posted chick receipt (free chicks cost nothing).
* **Feed**     - what each posted feed document actually issued from stock, net of any
                 reversal (so a corrected document counts once, at its new value).
* **Medicine** - the same, for vaccination and medicine documents.
* **Other**    - posted flock expenses (labour, electricity, litter, ...).

Birds moved into another flock take a share of cost with them (see ``move_share``): it comes off the flock they
leave and goes on the flock they join, under the same heads.

Not charged: packing material and anything issued at farm level (no flock to put it
on), and the cost of bringing a flock already on the farm at go-live (an opening-balance
flock has no chick receipt, so only costs recorded since then appear).

Revenue
-------
* **Spent hens** belong to the flock they were sold from, exactly.
* **Eggs** are sold from the farm's store and cannot be traced to a flock, so each sale
  (before tax, net of its returns) is shared between the flocks that collected eggs on that farm,
  in proportion to the gradeable eggs each had collected there up to the sale date. A flock that
  has laid on two farms gets a share of both. This is an allocation, not a measurement, and the
  reports say so.

Profit is realised profit: revenue received for what was sold, less costs recorded.
Eggs and birds still on hand are not valued.
"""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Sum

from layer import formats
from layer.models import (LayerBirdSale, LayerBirdTransfer, LayerChickReceipt, LayerEggCollection, LayerEggSale,
                          LayerEggSaleReturn, LayerFeedConsumption, LayerFlock, LayerFlockExpense,
                          LayerHealthEvent, LayerStockLink, WorkflowDocument)

ZERO = Decimal("0")
POSTED = WorkflowDocument.POSTED
KINDS = ("Chicks", "Feed", "Medicine", "Other")


def _q(value, places="0.01"):
    return Decimal(value).quantize(Decimal(places))


def net_stock_amount(doc):
    """What the document actually issued from stock, less anything since reversed."""
    issued = reversed_ = ZERO
    for link in doc.stock_links().select_related("reverses"):
        if link.kind == LayerStockLink.ISSUE:
            issued += link.amount
        elif link.kind == LayerStockLink.REVERSAL and link.reverses is not None \
                and link.reverses.kind == LayerStockLink.ISSUE:
            reversed_ += link.amount
    return issued - reversed_


def net_stock_amounts(docs):
    """``{document id: net_stock_amount(document)}`` for documents of one kind, asking the database once for all of
    them instead of once for each."""
    docs = list(docs)
    if not docs:
        return {}
    from django.contrib.contenttypes.models import ContentType
    out = {d.pk: ZERO for d in docs}
    links = LayerStockLink.objects.filter(
        source_content_type=ContentType.objects.get_for_model(type(docs[0])),
        source_object_id__in=list(out)).select_related("reverses")
    for link in links:
        if link.kind == LayerStockLink.ISSUE:
            out[link.source_object_id] += link.amount
        elif link.kind == LayerStockLink.REVERSAL and link.reverses is not None                 and link.reverses.kind == LayerStockLink.ISSUE:
            out[link.source_object_id] -= link.amount
    return out


def _in_range(qs, start, end):
    if start:
        qs = qs.filter(date__gte=start)
    if end:
        qs = qs.filter(date__lte=end)
    return qs


def _mixes():
    """Posted moves of birds from one flock into another."""
    return (LayerBirdTransfer.objects.filter(status=POSTED, to_flock__isnull=False)
            .select_related("flock", "to_flock").order_by("date", "id"))


def move_share(move, known=None):
    """``{kind: amount}`` of cost that goes with the birds of one move between flocks.

    The share is ``birds moved / (the giving flock's birds at the end of that day + all it moved into other flocks
    that day)`` of everything it carries up to that day: its own costs to the day, plus what it received from
    other flocks before the day, less what it gave them before it. Worked out when asked for, never stored, so a
    late or corrected cost dated before the move is shared too. Every earlier move is strictly older, so the
    sum cannot go round in circles."""
    known = {} if known is None else known
    if move.pk in known:
        return known[move.pk]
    source, day = move.flock, move.date
    carried = {kind: ZERO for kind in KINDS}
    for e in _own_entries(source, end=day):
        carried[e["kind"]] += e["amount"]
    for earlier in _mixes().filter(date__lt=day, to_flock=source):
        for kind, amount in move_share(earlier, known).items():
            carried[kind] += amount
    for earlier in _mixes().filter(date__lt=day, flock=source):
        for kind, amount in move_share(earlier, known).items():
            carried[kind] -= amount
    left = (source.ledger.filter(date__lte=day).aggregate(t=Sum("quantity"))["t"] or 0)
    gone_that_day = _mixes().filter(date=day, flock=source).aggregate(t=Sum("quantity"))["t"] or 0
    birds = left + gone_that_day
    fraction = min(Decimal(move.quantity) / birds, Decimal(1)) if birds > 0 else ZERO
    known[move.pk] = {kind: _q(amount * fraction) for kind, amount in carried.items()}
    return known[move.pk]


def _moved_entries(flock, start=None, end=None):
    known, out = {}, []
    moves = _in_range(_mixes(), start, end)
    for move, sign in [(m, -1) for m in moves.filter(flock=flock)] + [(m, 1) for m in moves.filter(to_flock=flock)]:
        other = move.to_flock if sign < 0 else move.flock
        words = (f"{formats.number(move.quantity)} birds moved to {other.name}: their share of cost" if sign < 0
                 else f"{formats.number(move.quantity)} birds came from {other.name}: their share of cost")
        for kind, amount in move_share(move, known).items():
            if amount:
                out.append({"date": move.date, "kind": kind, "doc": move.transfer_no, "label": words,
                            "amount": sign * amount, "moved": True})
    return out


def cost_entries(flock, start=None, end=None):
    """Every cost charged to ``flock`` as dicts, oldest first: date, kind, doc, label, amount. The shares that
    moved in or out with birds are marked ``moved``."""
    out = _own_entries(flock, start, end) + _moved_entries(flock, start, end)
    out.sort(key=lambda x: (x["date"], x["doc"]))
    return out


def _own_entries(flock, start=None, end=None):
    """What was spent on the flock itself."""
    out = []
    for r in _in_range(LayerChickReceipt.objects.filter(flock=flock, status=POSTED), start, end):
        out.append({"date": r.date, "kind": "Chicks", "doc": r.receipt_no,
                    "label": f"{formats.number(r.qty_received)} chicks at {formats.number(r.rate)}", "amount": r.amount})
    feed = list(_in_range(LayerFeedConsumption.objects.filter(flock=flock, status=POSTED).select_related("item"),
                          start, end))
    issued = net_stock_amounts(feed)
    for d in feed:
        out.append({"date": d.date, "kind": "Feed", "doc": d.consumption_no,
                    "label": f"{d.quantity_kg} kg {d.item.description or d.item.item_code}",
                    "amount": issued[d.pk]})
    events = list(_in_range(LayerHealthEvent.objects.filter(flock=flock, status=POSTED).select_related("item"),
                            start, end))
    issued = net_stock_amounts(events)
    for d in events:
        out.append({"date": d.date, "kind": "Medicine", "doc": d.event_no,
                    "label": f"{d.get_kind_display()}: {d.item.description or d.item.item_code}",
                    "amount": issued[d.pk]})
    for e in _in_range(LayerFlockExpense.objects.filter(flock=flock, status=POSTED).select_related("category"),
                       start, end):
        out.append({"date": e.date, "kind": "Other", "doc": e.expense_no,
                    "label": f"{e.category.name}{f' - {e.payee}' if e.payee else ''}", "amount": e.amount})
    out.sort(key=lambda x: (x["date"], x["doc"]))
    return out


def eggs_collected(flock, start=None, end=None):
    """(laid, gradeable) eggs collected by the flock on posted collections."""
    laid = gradeable = 0
    for c in _in_range(LayerEggCollection.objects.filter(flock=flock, status=POSTED), start, end):
        laid += c.total
        gradeable += c.gradeable
    return laid, gradeable


def _returned_amounts():
    """Posted return value per sale id, before tax (tax is not income)."""
    out = defaultdict(lambda: ZERO)
    for r in LayerEggSaleReturn.objects.filter(status=POSTED):
        out[r.sale_id] += r.net_amount
    return out


def collecting_farm_ids(flock):
    """The farms the flock has collected eggs on: those of the sheds it collected them in."""
    return sorted(set(LayerEggCollection.objects.filter(flock=flock, status=POSTED)
                      .values_list("shed__farm_id", flat=True)))


def _running(rows):
    """``(sorted days, eggs up to and including each)`` for ``(day, eggs)`` pairs."""
    days = defaultdict(int)
    for day, eggs in rows:
        days[day] += eggs
    ordered = sorted(days)
    totals, held = [], 0
    for day in ordered:
        held += days[day]
        totals.append(held)
    return ordered, totals


def _up_to(running, day):
    from bisect import bisect_right
    ordered, totals = running
    at = bisect_right(ordered, day)
    return totals[at - 1] if at else 0


def egg_revenue(flock, end=None):
    """The flock's allocated share of egg sales, net of returns: for each farm it collected on, that farm's
    sales shared among the flocks by the eggs each had collected THERE up to the sale date."""
    returned = _returned_amounts()
    total = ZERO
    for farm_id in collecting_farm_ids(flock):
        collections = defaultdict(list)               # flock_id -> [(date, gradeable)]
        for c in LayerEggCollection.objects.filter(shed__farm_id=farm_id, status=POSTED):
            collections[c.flock_id].append((c.date, c.gradeable))
        # eggs collected up to and including each day, for this flock and for every flock on the farm: running totals
        # read by bisect, rather than every collection added up again for every sale
        mine_by_day = _running(collections.get(flock.pk, ()))
        farm_by_day = _running([row for rows in collections.values() for row in rows])
        sales = LayerEggSale.objects.filter(farm_id=farm_id, status=POSTED)
        for sale in (sales.filter(date__lte=end) if end else sales):
            mine = _up_to(mine_by_day, sale.date)
            farm = _up_to(farm_by_day, sale.date)
            if farm:
                total += (sale.net_revenue - returned[sale.pk]) * mine / farm
    return _q(total)


def bird_revenue(flock, end=None):
    qs = LayerBirdSale.objects.filter(flock=flock, status=POSTED)
    if end:
        qs = qs.filter(date__lte=end)
    return sum((b.net_revenue for b in qs), ZERO)


def egg_stock_value(farm):
    """Book value of the eggs in the farm's egg store now: ungraded and every grade, each at the
    inventory's own valuation (so the item's valuation method applies)."""
    from inventory.models import warehouse_item_stock
    from inventory.services.valuation import compute_issue_rate
    from layer.models import LayerEggGrade, LayerStockSettings
    store = farm.egg_store
    if store is None:
        return ZERO
    item_ids = set(LayerEggGrade.objects.values_list("item_id", flat=True))
    ungraded = LayerStockSettings.get_solo().ungraded_egg_item_id
    if ungraded:
        item_ids.add(ungraded)
    from inventory.models import Item
    total = ZERO
    for item in Item.objects.filter(pk__in=item_ids):
        qty = warehouse_item_stock(item.pk, store.pk)
        if qty > 0:
            try:
                rate = compute_issue_rate(item, store.pk, date.today(), qty)
            except Exception:
                rate = item.standard_cost_per_unit
            total += Decimal(qty) * Decimal(rate or 0)
    return total


def flock_egg_stock_value(flock):
    """The flock's share of the unsold eggs, at book value: for each egg store of the farms it collected on,
    the store's value times the flock's part of the gradeable eggs collected into it. Farms sharing one store
    are taken together, so a flock that laid on both is not given the store twice."""
    from layer.models import LayerFarm
    stores = defaultdict(list)
    for farm in LayerFarm.objects.filter(pk__in=collecting_farm_ids(flock), egg_store__isnull=False).order_by("pk"):
        stores[farm.egg_store_id].append(farm)
    total = ZERO
    for farms in stores.values():
        collected = LayerEggCollection.objects.filter(shed__farm_id__in=[f.pk for f in farms], status=POSTED)
        everyone = sum(c.gradeable for c in collected)
        mine = sum(c.gradeable for c in collected if c.flock_id == flock.pk)
        if everyone and mine:
            total += egg_stock_value(farms[0]) * Decimal(mine) / Decimal(everyone)
    return total


def summary(flock, end=None):
    """The flock's costs by head, per-unit costs, revenue and profit."""
    by_kind = {k: ZERO for k in KINDS}
    for e in cost_entries(flock, end=end):
        by_kind[e["kind"]] += e["amount"]
    cost = sum(by_kind.values(), ZERO)
    housed = flock.birds_housed()
    # birds moved to another flock took their cost with them, so the cost left is not spread over them
    carrying = housed - flock.birds_given()
    laid, gradeable = eggs_collected(flock, end=end)
    eggs_rev, birds_rev = egg_revenue(flock, end=end), bird_revenue(flock, end=end)
    revenue = eggs_rev + birds_rev
    # Unsold eggs on hand are valued only for "now": a past cut-off date has no stock figure.
    stock_value = _q(flock_egg_stock_value(flock)) if end is None else None
    return {
        "flock": flock, "by_kind": by_kind, "cost": cost, "housed": housed,
        "laid": laid, "gradeable": gradeable,
        "cost_per_bird": _q(cost / carrying) if carrying > 0 else None,
        "cost_per_egg": _q(cost / laid, "0.0001") if laid else None,
        "cost_per_dozen": _q(cost * 12 / laid) if laid else None,
        "egg_revenue": eggs_rev, "bird_revenue": birds_rev, "revenue": revenue,
        "profit": revenue - cost,
        "profit_per_bird": _q((revenue - cost) / carrying) if carrying > 0 else None,
        "stock_value": stock_value,
        "profit_with_stock": (revenue - cost + stock_value) if stock_value is not None else None,
    }


def budget_rows(flock):
    """The flock's budget against its actuals, one row per line: label, budget, actual,
    variance (actual less budget) and the share of the budget used. None when the flock
    has no active budget."""
    from layer.models import LayerFlockBudget
    budget = LayerFlockBudget.objects.filter(flock=flock, is_active=True).first()
    if budget is None:
        return None
    r = summary(flock)
    k = r["by_kind"]

    def row(label, planned, actual):
        planned, actual = Decimal(planned or 0), Decimal(actual or 0)
        return {"label": label, "budget": planned, "actual": actual, "variance": actual - planned,
                "used_pct": _q(actual * 100 / planned) if planned > 0 else None}

    return [row("Chicks", budget.chicks, k["Chicks"]), row("Feed", budget.feed, k["Feed"]),
            row("Medicine", budget.medicine, k["Medicine"]), row("Other costs", budget.other, k["Other"]),
            row("Total cost", budget.cost, r["cost"]), row("Eggs laid", budget.eggs, r["laid"]),
            row("Revenue", budget.revenue, r["revenue"]),
            row("Profit", Decimal(budget.revenue or 0) - budget.cost, r["profit"])]


def weekly(flock):
    """Running cost per egg by week (Monday start): eggs laid, feed kg, operating cost
    (feed + medicine + other; the chicks are a one-off and are left out) and the cost of
    each egg that week."""
    weeks = defaultdict(lambda: {"eggs": 0, "feed_kg": ZERO, "cost": ZERO})

    def monday(d):
        return d - timedelta(days=d.weekday())

    for c in LayerEggCollection.objects.filter(flock=flock, status=POSTED):
        weeks[monday(c.date)]["eggs"] += c.total
    for f in LayerFeedConsumption.objects.filter(flock=flock, status=POSTED):
        weeks[monday(f.date)]["feed_kg"] += f.quantity_kg
    for e in cost_entries(flock):
        if e["kind"] != "Chicks" and not e.get("moved"):          # a share moving with birds is not spending
            weeks[monday(e["date"])]["cost"] += e["amount"]
    rows = []
    for start in sorted(weeks):
        w = weeks[start]
        rows.append({"start": start, **w,
                     "per_egg": _q(w["cost"] / w["eggs"], "0.0001") if w["eggs"] else None,
                     "feed_per_egg_g": _q(w["feed_kg"] * 1000 / w["eggs"], "0.1") if w["eggs"] else None})
    return rows
