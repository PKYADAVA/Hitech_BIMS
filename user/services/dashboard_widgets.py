"""Dashboard widgets — the four numbers worth looking at before anything else.

Every widget **reuses the engine that already owns its figure** rather than
re-deriving it. That is not a style preference: this codebase has repeatedly
grown parallel copies of the same calculation which then drift apart (four
separate stock engines, each of which had to be fixed for the same Sent/
Received bug). A dashboard that disagrees with the report it links to is worse
than no dashboard, so:

* Stock alerts calls ``inventory.services.item_summary.negative_stock``.
* Receivables / Payables call the same per-party row builders the Customer and
  Supplier Balance reports use.
* Live Flock and Daily Entries aggregate straight off the transaction tables,
  using the same definitions the Live Flock report does (birds placed = chick-
  category stock transfers into the batch; alive = placed − mortality − culls −
  sold).

Each widget is gated on the tab codes of the report it links to, so the
dashboard can never show a figure from a module the user cannot open — the same
rule, and the same permission source, as the global search.

Filters (Date / Branch / Line / Supervisor / Farm) match the broiler reports'
filter bar. They are broiler-shaped, so they do not all apply to every widget:
Receivables & Payables is a party-level figure with no farm dimension at all,
and stock lives at locations rather than under a supervisor. Rather than
silently ignore a filter, each widget reports which ones it actually applied
and the card says so — a number that quietly ignored your filter is a wrong
number.
"""
import logging
from datetime import timedelta

from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone

from user.access import allowed_view_tabs

logger = logging.getLogger(__name__)

# Widget payloads are the same for everyone who can see them, so the unfiltered
# ones are cached by widget and the permission filter runs after the cache read.
# Note LocMemCache is per-process: with several gunicorn workers each warms its
# own copy, so this trims repeat loads rather than guaranteeing one computation
# per interval. Filtered views are never cached — the key space is unbounded and
# a filtered dashboard is a deliberate, occasional query.
CACHE_SECONDS = 300

#: The filter bar, in the order it is drawn.
FILTER_KEYS = ("date", "branch", "line", "supervisor", "farm")

FILTER_LABELS = {"date": "Date", "branch": "Branch", "line": "Line",
                 "supervisor": "Supervisor", "farm": "Farm"}


def parse_filters(params):
    """Normalise the filter bar's querystring into typed values."""
    from django.utils.dateparse import parse_date

    out = dict.fromkeys(FILTER_KEYS)
    raw = (params.get("date") or "").strip()
    out["date"] = parse_date(raw) if raw else None
    for key in ("branch", "supervisor", "farm"):
        value = (params.get(key) or "").strip()
        out[key] = int(value) if value.isdigit() else None
    # Line is a CharField on BroilerFarm holding the line's name, not a foreign
    # key to BroilerLine — the same reason the Day Record report filters it as
    # a string.
    out["line"] = (params.get("line") or "").strip() or None
    return out


def _active(filters):
    return [k for k in FILTER_KEYS if filters.get(k)]


def _scope_farms(qs, filters, prefix):
    """Narrow a queryset that reaches a BroilerFarm through ``prefix``."""
    p = f"{prefix}__" if prefix else ""
    for key, field in (("farm", "id"), ("branch", "branch_id"),
                       ("line", "line"), ("supervisor", "supervisor_id")):
        if filters.get(key):
            qs = qs.filter(**{f"{p}{field}": filters[key]})
    return qs


def _scope_to_user(qs, user, prefix):
    """Narrow a farm-linked queryset to the branches and farms the user may see.

    The filter bar only offers what they are scoped to, but a querystring is not
    a permission — the totals have to be scoped too, or a hand-typed farm id
    reads another branch's flock.
    """
    from user.services.scoping import scope_multi

    p = f"{prefix}__" if prefix else ""
    return scope_multi(user, qs, branches=f"{p}branch_id", farms=f"{p}id")


def _batches_live_on(day, filters, user=None):
    """Flocks that were live on ``day``, narrowed by the farm-side filters.

    A batch counts as live if it had started by then and had not ended: either
    it is still running, or it ended *after* the day being asked about. The end
    date is the day the flock closed, so a batch ending on ``day`` is already
    finished — with no date filter this is exactly the report's "open" set.
    """
    from broiler.models import BroilerBatch

    qs = BroilerBatch.objects.filter(
        Q(start_date__lte=day) | Q(start_date__isnull=True)
    ).filter(
        Q(end_date__isnull=True, is_closed=False) | Q(end_date__gt=day)
    )
    qs = _scope_farms(qs, filters, "broiler_farm")
    if user is not None:
        qs = _scope_to_user(qs, user, "broiler_farm")
    return qs


def _inr(value):
    """Indian-grouped rupees, no paise — dashboards are for magnitudes."""
    try:
        n = int(round(float(value or 0)))
    except (TypeError, ValueError):
        return "0"
    sign, n = ("-" if n < 0 else ""), abs(n)
    text = str(n)
    if len(text) > 3:                       # 1234567 -> 12,34,567
        head, tail = text[:-3], text[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        text = ",".join(parts) + "," + tail
    return sign + text


def _num(value):
    """Thousands-grouped integer for counts of birds, bags and so on."""
    try:
        return f"{int(round(float(value or 0))):,}"
    except (TypeError, ValueError):
        return "0"


def _pct(part, whole):
    try:
        part, whole = float(part or 0), float(whole or 0)
    except (TypeError, ValueError):
        return None
    return (part / whole * 100) if whole else None


def _tone_over(value, warn, bad):
    """Tone for a metric where higher is worse (mortality)."""
    if value is None:
        return None
    return "bad" if value >= bad else ("warn" if value >= warn else "good")


def _tone_under(value, warn, bad):
    """Tone for a metric where lower is worse (reporting completeness)."""
    if value is None:
        return None
    return "bad" if value < bad else ("warn" if value < warn else "good")


# ---------------------------------------------------------------------------
# Builders. Each returns the widget body, including "filters_used" so the card
# can be honest about which parts of the filter bar it could act on.
# ---------------------------------------------------------------------------

def _live_flock(viewable, filters, user=None):
    """Flocks live on the chosen date: birds alive, mortality, average age.

    Aggregated across the batches in a handful of queries rather than by running
    the per-batch costing engine N times — the report does the latter because it
    prints a row per flock; a dashboard only needs the totals.
    """
    from django.db.models import Min, Sum
    from broiler.models import BirdSale, DailyEntry
    from inventory.models import Item, StockTransfer

    day = filters.get("date") or timezone.localdate()
    used = list(FILTER_KEYS)          # this widget can act on all five

    batch_qs = _batches_live_on(day, filters, user)
    batches = list(batch_qs.values_list("id", "start_date"))
    if not batches:
        return {"stats": [{"label": "Open batches", "value": "0"}],
                "note": "No live flocks match this filter.", "filters_used": used}

    ids = [b[0] for b in batches]
    chick_ids = list(Item.objects.filter(category__name__icontains="chick")
                     .values_list("id", flat=True))

    # Grouped by batch rather than one flat aggregate, so the same query also
    # answers "which batches" for the Attention Required list below — one
    # trip per table instead of a flat total plus N per-batch lookups.
    # .order_by() before every .annotate(): these models carry a default
    # Meta.ordering of ("-date", "-id"), which Django folds into the GROUP
    # BY if left in, grouping by (batch, date, id) — a row per transaction
    # rather than per batch — and silently dropping all but the last row
    # once collected into a dict keyed by batch id.
    # The earliest placement rides along on the same aggregate, because it is
    # what the age is measured from when a batch has no start_date of its own.
    placed_by_batch, first_in = {}, {}
    for r in (StockTransfer.objects.filter(
            to_batch_id__in=ids, item_id__in=chick_ids, date__lte=day
        ).values("to_batch_id").order_by()
         .annotate(t=Sum("quantity"), first=Min("date"))):
        placed_by_batch[r["to_batch_id"]] = float(r["t"] or 0)
        first_in[r["to_batch_id"]] = r["first"]
    losses_by_batch = {
        r["batch_id"]: float(r["m"] or 0) + float(r["c"] or 0) for r in
        DailyEntry.objects.filter(batch_id__in=ids, date__lte=day)
        .values("batch_id").order_by().annotate(m=Sum("mortality"), c=Sum("culls"))
    }
    sold_by_batch = {
        r["batch_id"]: float(r["b"] or 0) for r in
        BirdSale.objects.filter(batch_id__in=ids, date__lte=day)
        .values("batch_id").order_by().annotate(b=Sum("birds"))
    }

    placed = sum(placed_by_batch.values())
    mort_culls = sum(losses_by_batch.values())
    sold = sum(sold_by_batch.values())
    alive = placed - mort_culls - sold
    mort_pct = _pct(mort_culls, placed)

    # A batch created straight from a chicks placement carries no start_date,
    # and every batch here was created that way — which is why this tile read
    # "—" on a farm plainly full of birds. The placement is the day the chicks
    # went in, so it stands in when the column is blank: the same rule
    # _placement_date applies on the forms and the age bands use for their own
    # figures. A batch with neither is left out rather than counted as day 0.
    ages = [max((day - placed_on).days, 0)
            for batch_id, start in batches
            if (placed_on := start or first_in.get(batch_id))]
    avg_age = round(sum(ages) / len(ages)) if ages else None

    # Attention Required: live batches with any recorded mortality or culls,
    # worst first — the same per-batch definition as the headline figure
    # above, just not summed away.
    concerns = []
    for batch in batch_qs.select_related("shed"):
        bp = placed_by_batch.get(batch.id, 0)
        bl = losses_by_batch.get(batch.id, 0)
        if bp <= 0 or bl <= 0:
            continue
        pct = _pct(bl, bp)
        if pct:
            concerns.append((pct, batch))
    concerns.sort(key=lambda t: -t[0])

    rows = [{
        "label": f"Batch {b.batch_name}" if b.batch_name else f"Batch #{b.id}",
        "meta": (f"Shed {b.shed.unit_no}" if b.shed_id and b.shed.unit_no else "—"),
        "value": f"{pct:.2f}%",
        "tone": _tone_over(pct, warn=5, bad=8),
    } for pct, b in concerns[:3]]

    note = None
    if not chick_ids:
        note = "No item category matching “chick”, so birds placed cannot be counted."
    elif not placed:
        note = "No chick placements recorded against these batches yet."
    elif avg_age is None:
        note = ("Avg age is blank: none of these batches has a start date or a "
                "chicks placement to date it from.")

    return {
        "stats": [
            {"label": "Open batches", "value": _num(len(batches))},
            {"label": "Birds alive", "value": _num(alive)},
            {"label": "Mortality",
             "value": ("—" if mort_pct is None else f"{mort_pct:.2f}%"),
             "sub": f"{_num(mort_culls)} incl. culls",
             "tone": _tone_over(mort_pct, warn=5, bad=8)},
            {"label": "Avg age", "value": ("—" if avg_age is None else f"{avg_age} d")},
        ],
        "rows": rows,
        "rows_title": "Attention Required" if rows else None,
        "more": max(0, len(concerns) - len(rows)),
        "note": note,
        "filters_used": used,
    }


def _flock_by_breed(batch_ids, day, total_alive):
    """Live birds split by breed, for the Live Flock donut.

    Same definition as the headline figure directly above -- placed less
    mortality, culls and sales -- but grouped, so the slices always add up to
    the number in the middle rather than being a second, differently-derived
    count of the same birds.

    Returns ``[]`` when the split would not be meaningful: no breeds recorded,
    or a negative total, where proportions have no geometry.
    """
    from django.db.models import Sum
    from broiler.models import BirdSale, BroilerBatch, DailyEntry
    from inventory.models import Item, StockTransfer

    if not batch_ids or total_alive <= 0:
        return []

    # Breed's readable name is `description`; `code` is the BRE-0001 handle.
    breed_of = dict(BroilerBatch.objects.filter(id__in=batch_ids)
                    .values_list("id", "breed__description"))
    if not any(breed_of.values()):
        return []

    chick_ids = list(Item.objects.filter(category__name__icontains="chick")
                     .values_list("id", flat=True))

    # .order_by() before every .annotate(): all three models carry a
    # Meta.ordering of ("-date", "-id"), and Django folds a default ordering
    # into the GROUP BY. Left in, these group by (batch, date, id) -- a row per
    # transaction rather than per batch -- and hand back wider rows than the
    # aggregate asked for.
    per = {b: 0.0 for b in batch_ids}
    for row in (StockTransfer.objects
                .filter(to_batch_id__in=batch_ids, item_id__in=chick_ids, date__lte=day)
                .values("to_batch_id").order_by().annotate(t=Sum("quantity"))):
        per[row["to_batch_id"]] = per.get(row["to_batch_id"], 0.0) + float(row["t"] or 0)
    for row in (DailyEntry.objects
                .filter(batch_id__in=batch_ids, date__lte=day)
                .values("batch_id").order_by()
                .annotate(m=Sum("mortality"), c=Sum("culls"))):
        per[row["batch_id"]] = (per.get(row["batch_id"], 0.0)
                                - float(row["m"] or 0) - float(row["c"] or 0))
    for row in (BirdSale.objects
                .filter(batch_id__in=batch_ids, date__lte=day)
                .values("batch_id").order_by().annotate(b=Sum("birds"))):
        per[row["batch_id"]] = per.get(row["batch_id"], 0.0) - float(row["b"] or 0)

    totals = {}
    for bid, alive in per.items():
        if alive <= 0:
            continue                       # a batch already out adds no slice
        totals[breed_of.get(bid) or "Unspecified"] = (
            totals.get(breed_of.get(bid) or "Unspecified", 0.0) + alive)
    if not totals:
        return []

    grand = sum(totals.values())
    palette = ["#16a34a", "#2563eb", "#7c3aed", "#d97706", "#0891b2", "#dc2626"]
    return [{"label": name, "value": _num(v),
             "pct": round(v / grand * 100, 1), "colour": palette[i % len(palette)]}
            for i, (name, v) in enumerate(
                sorted(totals.items(), key=lambda kv: -kv[1]))]


def _daily_entries(viewable, filters, user=None):
    """Which live flocks have reported on the chosen day — and which have not.

    The point of this one is same-day: a missing entry is fixable this evening
    and awkward next week.
    """
    from broiler.models import DailyEntry

    day = filters.get("date") or timezone.localdate()
    used = list(FILTER_KEYS)

    batches = list(_batches_live_on(day, filters, user)
                   .select_related("broiler_farm"))
    if not batches:
        return {"stats": [{"label": "Expected", "value": "0"}],
                "note": "No live flocks match this filter.", "filters_used": used}

    reported = set(DailyEntry.objects.filter(
        batch_id__in=[b.id for b in batches], date=day)
        .values_list("batch_id", flat=True))
    missing = [b for b in batches if b.id not in reported]
    pct = _pct(len(reported), len(batches))

    rows = [{
        "label": (b.broiler_farm.farm_name if b.broiler_farm_id else "") or "—",
        "meta": b.batch_name or "",
    } for b in missing[:5]]

    return {
        "stats": [
            {"label": "Reported", "value": f"{len(reported)} of {len(batches)}",
             "sub": ("—" if pct is None else f"{pct:.0f}% of live flocks"),
             "tone": _tone_under(pct, warn=90, bad=60)},
            {"label": "Not yet in", "value": _num(len(missing)),
             "tone": "bad" if missing else "good"},
        ],
        "rows": rows,
        "rows_title": "Waiting on" if rows else None,
        "more": max(0, len(missing) - 5),
        "note": "Every live flock has reported." if not missing else None,
        "filters_used": used,
    }


def _ageing(parties, amount_key, credit_days):
    """Split what is outstanding into overdue, due today, and the rest.

    A party's ``gap`` is how many days its balance has been standing. Against
    the credit period agreed with them, that says whether the money is late,
    falling due now, or simply not yet payable — which is the distinction
    somebody scanning a dashboard is actually after: a large total that is all
    within terms needs no action, and a small one that is all overdue does.

    Parties with no credit period agreed are treated as due immediately, which
    is what "no terms" means, and matches how the balance reports read them.
    """
    overdue, due_today = [], []
    for p in parties:
        days = credit_days(p)
        gap = p.get("gap") or 0
        if gap > days:
            overdue.append(p)
        elif gap == days:
            due_today.append(p)
    total = lambda group: sum((g[amount_key] for g in group), 0)
    return (
        {"label": "Overdue", "value": "₹" + _inr(total(overdue)),
         "sub": f"{len(overdue)} part{'y' if len(overdue) == 1 else 'ies'}",
         "tone": "bad" if overdue else None},
        {"label": "Due today", "value": "₹" + _inr(total(due_today)),
         "sub": f"{len(due_today)} part{'y' if len(due_today) == 1 else 'ies'}",
         "tone": None},
    )


#: How Receivables breaks its overdue money up, widest window first — the
#: order the tile row itself reads in, left to right.
#:
#: Nested, not exclusive: money two days late is inside the week and the month
#: as well. Each band runs from day zero (a balance raised today already
#: counts) up to its own limit, so 0-2 days is a subset of 0-7, which is a
#: subset of 0-1 month.
#:
#: No "Total overdue"/no-ceiling band. There was one, briefly — twice — on the
#: grounds that a debt older than the widest band would otherwise fall outside
#: every tile. Both times it went back out once day-zero balances started
#: counting as overdue too: with every owed balance at least zero days old,
#: a no-ceiling band always equals the sum of everything owed, which is Total
#: receivable already sitting one tile to the left of this row. A tile that
#: cannot read differently from its neighbour is not carrying information.
#: The accepted cost is real and was accepted knowingly: a balance over a
#: month old shows in Total receivable and nowhere in this row.
OVERDUE_WINDOWS = (
    (30, "Overdue 0-1 month"),
    (7, "Overdue 0-7 days"),
    (2, "Overdue 0-2 days"),
)


def _overdue_windows(parties, amount_key, windows=OVERDUE_WINDOWS):
    """What is late, by how recently it went late.

    A party's ``gap`` — days since its balance last moved — is read directly
    as how late the money is, with no credit-period offset netted out of it.
    Any standing balance is overdue from the day it was raised, regardless of
    what credit terms that party was given; a customer with a 30-day credit
    period sitting at day 15 counts as 15 days overdue here, not 0. Deliberate:
    lateness for this card is "how long has this money been outstanding," a
    collections question, not "is this party in breach of their terms," which
    is what Customer Balance's own Debit/Credit split already answers.

    A balance raised today (``gap == 0``) counts from day zero, not from day
    one — it is still money owed, so it belongs in the narrowest band rather
    than being excluded from every band until it turns a day old.

    The whole of a party's balance ages by that one figure — this is a
    party-level ageing, not a document-level one, so a customer sits in one
    window rather than being split across several by invoice.

    A band counts everything from the day it went late up to its own limit, so
    the figures nest rather than partition: 0-7 days includes the two-day
    money. ``windows`` has no no-ceiling entry — see OVERDUE_WINDOWS for why —
    so a balance older than the widest band's own limit ages out of every
    band this function returns, on purpose.
    """
    late = [(p.get("gap") or 0, p) for p in parties]
    late = [(days, p) for days, p in late if days >= 0]
    out = []
    for span, label in windows:
        inside = [p for days, p in late if span is None or days <= span]
        total = sum((p[amount_key] for p in inside), 0)
        out.append({
            "label": label,
            "value": "₹" + _inr(total),
            "sub": f"{len(inside)} customer{'' if len(inside) == 1 else 's'}",
            "tone": "bad" if total else None,
        })
    return out


#: Bar colours, in the order a chart's series or bands take them. Picked to
#: stay apart for a reader who cannot separate red from green.
CHART_COLOURS = ("#2bb3a3", "#2f9ef5", "#f5a524", "#8b5cf6", "#f97316", "#1f2937")


def _bars(groups, series=("",), colours=CHART_COLOURS):
    """A bar chart the card can draw: what the bars are, and what they measure.

    ``groups`` is ``[{"label": …, "values": [n, …], "meta": …}]`` — one cluster
    per branch, age band or whatever the widget counts. ``series`` names the
    bars inside a cluster; one unnamed series draws a plain bar per group and
    no legend.

    Deliberately data, not markup: the card renders it as inline SVG, so a
    dashboard costs no charting library on a connection that is already the
    slowest part of a supervisor's day.
    """
    return {
        "series": [{"label": name,
                    "colour": colours[i % len(colours)]}
                   for i, name in enumerate(series)],
        # A colour per group as well, for a single-series chart where the bands
        # are the subject and one flat colour says nothing.
        "groups": [{**g, "colour": colours[i % len(colours)]}
                   for i, g in enumerate(groups)],
    }


#: How the flock ages are banded: weeks up to five, then the two the birds
#: actually go out in. Broilers lift somewhere past five weeks, so the last band
#: is what is ready now and the one before it is what is ready next week.
#:
#: The bands cannot overlap, so "42+" starts at 42 and the band before it ends
#: at 41 — a flock on its forty-second day belongs to the band the label says
#: it does.
AGE_BANDS = ((0, 7), (8, 14), (15, 21), (22, 28), (29, 35), (36, 41), (42, None))

#: A flock counts as "ready to lift" once it clears this age — the band
#: breakdown stays weekly regardless.
READY_TO_LIFT_DAYS = 36


def _flock_ages(viewable, filters, user=None):
    """Birds alive by age band — what is ready to lift and what is behind it.

    A single total says how many birds are on the farms; it does not say
    whether they are a week old or going out on Friday, which is the question
    behind every lifting plan. Banded by week, with the farms in each band, so
    a band reads as "four farms, 8,287 birds, ready in a fortnight".

    Same definition of alive as the Live Flock card and report — placed less
    mortality, culls and birds already lifted — so the bands add up to the
    figure beside them.
    """
    from django.db.models import Min, Sum
    from broiler.models import BirdSale, DailyEntry
    from inventory.models import Item, StockTransfer

    day = filters.get("date") or timezone.localdate()
    used = list(FILTER_KEYS)

    batches = list(_batches_live_on(day, filters, user)
                   .values_list("id", "start_date", "broiler_farm_id"))
    if not batches:
        return {"stats": [{"label": "Available birds", "value": "0"}],
                "note": "No live flocks match this filter.", "filters_used": used}

    ids = [b[0] for b in batches]
    chick_ids = list(Item.objects.filter(category__name__icontains="chick")
                     .values_list("id", flat=True))

    # Three aggregates for the whole set rather than three per flock.
    placed, first_in = {}, {}
    for row in (StockTransfer.objects
                .filter(to_batch_id__in=ids, item_id__in=chick_ids, date__lte=day)
                .values("to_batch_id").annotate(q=Sum("quantity"), first=Min("date"))):
        placed[row["to_batch_id"]] = float(row["q"] or 0)
        first_in[row["to_batch_id"]] = row["first"]
    lost = {r["batch_id"]: float(r["m"] or 0) + float(r["c"] or 0)
            for r in (DailyEntry.objects.filter(batch_id__in=ids, date__lte=day)
                      .values("batch_id").annotate(m=Sum("mortality"), c=Sum("culls")))}
    sold = {r["batch_id"]: float(r["b"] or 0)
            for r in (BirdSale.objects.filter(batch_id__in=ids, date__lte=day)
                      .values("batch_id").annotate(b=Sum("birds")))}

    bands = [{"birds": 0.0, "farms": set()} for _ in AGE_BANDS]
    undated = 0.0
    for batch_id, start, farm_id in batches:
        alive = placed.get(batch_id, 0.0) - lost.get(batch_id, 0.0) - sold.get(batch_id, 0.0)
        if alive <= 0:
            continue
        # A flock created from a chicks placement carries no start_date; the
        # placement itself is the date it began, which is what the Daily Entry
        # lookup falls back to as well.
        placed_on = start or first_in.get(batch_id)
        if not placed_on:
            undated += alive
            continue
        age = max((day - placed_on).days, 0)
        for i, (low, high) in enumerate(AGE_BANDS):
            if age >= low and (high is None or age <= high):
                bands[i]["birds"] += alive
                bands[i]["farms"].add(farm_id)
                break

    total = sum(b["birds"] for b in bands) + undated
    groups = []
    for (low, high), band in zip(AGE_BANDS, bands):
        farms = len(band["farms"])
        groups.append({
            "label": f"{low} - {high}" if high else f"{low}+ Days",
            "meta": f"{farms} farm{'' if farms == 1 else 's'} · {_num(band['birds'])}",
            "values": [round(band["birds"])],
        })

    ready = sum(band["birds"] for (low, _high), band in zip(AGE_BANDS, bands)
                if low >= READY_TO_LIFT_DAYS)
    return {
        "stats": [
            {"label": "Available birds", "value": _num(total)},
            {"label": "Ready to lift", "value": _num(ready),
             "sub": f"{READY_TO_LIFT_DAYS} days and over"},
            {"label": "Farms", "value": _num(len({b[2] for b in batches}))},
        ],
        "chart": _bars(groups, series=("Birds",)),
        "note": (f"{_num(undated)} birds are on flocks with no placement date, "
                 "so they are counted in the total but sit in no band."
                 if undated else None),
        "filters_used": used,
    }


#: The windows the Lifting Details chart offers, shortest first; the longest
#: is also how much data the card is sent.
#:
#: Two, not the usual week/fortnight/month. The chart draws two bars a day in
#: a card that is half a dashboard column wide, so a month is sixty bars in
#: four hundred pixels — a texture rather than a reading. A range nobody can
#: read off is not a range worth offering.
LIFTING_CHART_DAYS = (7, 14)


def _liftings(viewable, filters, user=None):
    """The day's liftings: how many went out, how many birds, and what weight.

    A lifting is the one broiler transaction nobody at the desk witnesses — the
    birds leave the farm and the branch is billed for whatever the slip says —
    so the dashboard's job here is the shape of the day rather than the detail:
    how many trucks, how many birds, what weight, and across how many farms.
    The register behind the card has the rest.

    Birds go out a few times a week, so with no date chosen the card shows the
    last day that had a lifting rather than today: a dashboard that is a row of
    noughts six mornings out of seven is a dashboard nobody reads. Choosing a
    date on the filter bar overrides that and answers for exactly that day,
    however quiet it was.

    The previous lifting day is on the card too, as the sub line. A count on
    its own says nothing — eighteen liftings is a busy day or a slow one
    depending on what the day before it did.

    Under the tiles, the same question over a window rather than a day: birds
    and weight per day for the last week or fortnight, both series in one
    chart. The tiles answer "what happened on this day"; the chart answers
    "and is that normal", which is the question the tiles raise and cannot
    settle. The window ends on the day the card is showing, so choosing a date
    on the filter bar moves the chart with the tiles instead of leaving a
    week that has nothing to do with the figures above it.
    """
    from django.db.models import Sum
    from broiler.models import BirdSale

    used = list(FILTER_KEYS)          # every filter reaches a lifting's farm

    def scoped():
        qs = _scope_farms(BirdSale.objects.all(), filters, "farm")
        return qs if user is None else _scope_to_user(qs, user, "farm")

    def on(when):
        return scoped().filter(date=when)

    def last_day_before(when):
        row = scoped().filter(date__lt=when).order_by("-date").values("date").first()
        return row["date"] if row else None

    chosen = filters.get("date")
    latest = scoped().order_by("-date").values("date").first()
    day = chosen or (latest["date"] if latest else timezone.localdate())

    today = on(day)
    count = today.count()
    farms = today.values("farm_id").distinct().count()

    # Against the last day that had liftings rather than the calendar day
    # before, which on this trade is almost always nought and says nothing.
    previous = last_day_before(day)
    before = on(previous).count() if previous else 0
    if not count:
        against = ""
    elif not previous:
        against = "the first lifting recorded"
    elif count == before:
        against = f"same as {previous.strftime('%d %b')}"
    else:
        against = (f"{_num(abs(count - before))} "
                   f"{'more' if count > before else 'fewer'} than "
                   f"{previous.strftime('%d %b')}")

    rows = [{
        "label": (r.farm.farm_name if r.farm_id else "") or "—",
        "value": f"{_num(r.birds)} birds",
        "meta": f"{float(r.net_weight or 0):,.0f} kg",
    } for r in today.select_related("farm").order_by("-id")[:3]]

    # Birds and weight per day across the window, ending on the day the card
    # is showing. Every day in the window is in the list, including the ones
    # nothing moved on — the opposite of the rule the branch chart this
    # replaced used. A branch that lifted nothing is not part of the day's
    # story and was left off; a Tuesday that lifted nothing between two busy
    # days is the whole shape of the week, and a gap where a bar should be is
    # what shows it.
    window = day - timedelta(days=LIFTING_CHART_DAYS[-1] - 1)
    per_day = {
        r["date"]: r for r in
        scoped().filter(date__gte=window, date__lte=day)
        .values("date").annotate(b=Sum("birds"), w=Sum("net_weight"))
    }
    chart_days = []
    for offset in range(LIFTING_CHART_DAYS[-1]):
        when = window + timedelta(days=offset)
        row = per_day.get(when)
        birds = round(float(row["b"] or 0)) if row else 0
        kg = round(float(row["w"] or 0), 1) if row else 0.0
        chart_days.append({
            "date": when.isoformat(),
            "label": when.strftime("%d %b"),
            "values": [birds, kg],
        })

    return {
        # Two tiles, not five. Birds lifted, net weight and average weight are
        # the same figures Sale Overview carries as Sold birds, Sold weight and
        # Mean body wt — and the two cards sit in the same row, so the reader
        # met each number twice and had to work out whether they were the same
        # number. What is left is what only this card answers: how many
        # liftings there were, and across how many farms.
        "stats": [
            {"label": "Liftings", "value": _num(count), "sub": against},
            {"label": "Farms covered", "value": _num(farms)},
        ],
        # The window, for the card to slice to whichever range is chosen.
        # Sent whole rather than re-fetched per range: a fortnight of two
        # numbers is a few hundred bytes, and a round trip to redraw a chart
        # somebody is flicking between two settings of is a round trip they
        # wait for.
        "chart_days": chart_days,
        # Through _bars so the palette stays defined in exactly one place;
        # the groups come from chart_days, so only the series half is wanted.
        "chart_series": _bars([], series=("Birds", "Weight"))["series"],
        "chart_ranges": list(LIFTING_CHART_DAYS),
        "chart_title": "Birds & weight per day",
        "chart_kind": "bars",
        "rows": rows,
        "rows_title": "Latest liftings" if rows else None,
        # Which day is on the card. Unasked-for dates have to say so, or a
        # figure from last Tuesday reads as this morning's.
        "note": (_showing_note(day, chosen) if count
                 else _last_lifting_note(scoped(), day)),
        "filters_used": used,
    }


def _showing_note(day, chosen):
    """Name the day a card is answering for, when nobody asked for it."""
    if chosen:
        return None
    if day == timezone.localdate():
        return None
    return (f"Showing {day.strftime('%d-%m-%Y')} — the last day with a lifting. "
            "Pick a date to see another.")


def _last_lifting_note(qs, day):
    """"No liftings on this day", plus when there last was one.

    Birds go out a few times a week, so a blank day is normal and a card that
    says nothing but nought reads as a card that is broken. The last lifting
    says which it is.
    """
    previous = qs.filter(date__lt=day).order_by("-date").first()
    if previous is None:
        return "No liftings recorded here yet."
    gap = (day - previous.date).days
    return (f"No liftings on this day. The last was {previous.date.strftime('%d %b')}"
            f" — {_num(previous.birds)} birds, {gap} day{'' if gap == 1 else 's'} ago.")


def _last_sale_date(branch_ids=None):
    """The day of the most recent bird sale, or None if there has never been one.

    Narrowed to the branches the card is answering for: landing on the day
    another branch last sold is a card full of noughts about the wrong place,
    whether that branch was picked from the filter bar or is simply the only
    one this user may see.
    """
    from broiler.models import BirdSale

    qs = BirdSale.objects.all()
    if branch_ids is not None:
        qs = qs.filter(farm__branch_id__in=branch_ids)
    row = qs.order_by("-date").values("date").first()
    return row["date"] if row else None


def _sale_branches(filters, user):
    """Which branches this card answers for.

    ``None`` means every branch — nobody narrowed it and nothing limits the
    reader. A list means these and no others, and an empty list is a real
    answer rather than a missing one: a user permitted no branch at all, or one
    who asked for a branch outside their own access, sees nothing rather than
    everything. Collapsing that into "no limit" is the exact failure the
    scoping module exists to prevent.
    """
    from user.services.scoping import allowed_ids

    allowed = allowed_ids(user, "branches")          # None = no limit
    chosen = filters.get("branch")
    if chosen:
        chosen = int(chosen)
        if allowed is not None and chosen not in allowed:
            return []
        return [chosen]
    return None if allowed is None else sorted(allowed)


#: The windows the Sale Value Trend offers, shortest first; the longest is
#: also how much data the card is sent. Same two as the lifting chart, and
#: for the same reason — a month of daily marks in a half-width card is a
#: texture rather than a reading.
SALE_TREND_DAYS = (7, 14)


def _sale_trend(branch_ids, day):
    """Sale value and birds sold per day, ending on the day the card shows.

    Two quantities that cannot share a scale: a day's value is in lakhs and
    its birds are in thousands, so a single axis draws one of them as a line
    along the floor. Value is the bars against the left axis and birds the
    line against the right — the shape being asked for is whether the money
    follows the birds, which is a comparison of two shapes rather than of two
    heights.

    Money only, not receipts: a receipt is booked at an office and dated to
    when it was taken, so putting it on a daily line beside the day's billing
    would draw one lot's payment against another lot's sale. The Difference
    tile answers that question for the day, which is the day it means.
    """
    from django.db.models import Sum
    from broiler.models import BirdSale

    window = day - timedelta(days=SALE_TREND_DAYS[-1] - 1)
    rows = BirdSale.objects.filter(date__gte=window, date__lte=day)
    if branch_ids is not None:
        rows = rows.filter(farm__branch_id__in=branch_ids)
    per_day = {r["date"]: r for r in
               rows.values("date").annotate(v=Sum("amount"), b=Sum("birds"))}

    days = []
    for offset in range(SALE_TREND_DAYS[-1]):
        when = window + timedelta(days=offset)
        row = per_day.get(when)
        days.append({
            "date": when.isoformat(),
            "label": when.strftime("%d %b"),
            "values": [round(float(row["v"] or 0)) if row else 0,
                       round(float(row["b"] or 0)) if row else 0],
        })
    return {
        "chart_days": days,
        "chart_series": _bars([], series=("Sale value", "Birds sold"))["series"],
        "chart_ranges": list(SALE_TREND_DAYS),
        "chart_title": "Sale value trend",
        "chart_kind": "combo",
        # What the two axes count, so the chart can label them without the
        # card knowing which widget it is drawing.
        "chart_axes": ["money", "count"],
    }


def _sale_note(day, chosen, orphan_money):
    """The line under the card: which day, and what it could not place.

    Money taken at an office with no branch mapped to it belongs to no branch,
    so a branch view leaves it out — and says so. A total that silently loses a
    receipt is worse than one that admits what it left out, and the fix is a
    minute in the Office → Branch master rather than anything here.
    """
    parts = []
    if not chosen:
        parts.append(f"Showing {day.strftime('%d-%m-%Y')} — the last day with "
                     "a sale. Pick a date to see another.")
    if orphan_money:
        parts.append(f"₹{_inr(orphan_money)} was received at offices with no "
                     "branch mapped, so it is in no branch's figures.")
    return " ".join(parts) or None


def _sale_overview(viewable, filters, user=None):
    """One day's bird sales, and the money taken that day against them.

    The day, not the running position: this is the sale sheet for a trading
    day — what went out, at what weight and rate, and what was collected while
    it went. The Difference is that day's billing less that day's receipts, so
    it is what is still to be collected *on this lot* rather than the ledger's
    outstanding balance, which is what Receivables is for.

    Date and Branch. A receipt is booked at an *office*, never at a farm, and
    the Office → Branch master (inventory.Mapping, type sector_branch) says
    which branch an office belongs to — so both halves can be narrowed to the
    same branch and the difference between them still means something. The
    farm-side filters below branch — Line, Supervisor, Farm — have no such
    bridge, so the card says it could not apply them rather than showing a
    figure that quietly ignored them.

    That same bridge is what lets a scoped reader see the card at all. It used
    to refuse them outright, on the grounds that scoping the sales and leaving
    the receipts whole would have handed a branch manager the rest of the
    country's money; with the offices mapped, both halves narrow together and
    a branch manager gets their own branch's sheet.

    Money taken at an office mapped to no branch is nobody's on a branch view.
    For a reader who can see the whole business it is named on the card rather
    than dropped — a total that silently loses a receipt is worse than one that
    admits what it left out — and for a scoped reader it is not mentioned,
    being outside their access as much as it is outside any branch.
    """
    from django.db.models import Sum
    from broiler.models import BirdSale, BirdSaleReceipt, BroilerBatch
    from broiler.views import _placement_date
    from inventory.services.offices import mapped_office_ids, offices_for_branches
    from user.services.scoping import is_unscoped

    # Which branches this card answers for, before the day is picked: a reader
    # limited to one branch should land on the day *that* branch last sold.
    branch_ids = _sale_branches(filters, user)
    # With no date chosen the card stands at the last day that had a sale
    # rather than today: the trade is a few days a week, and a card dated to a
    # morning nothing happened on invites the reader to think nothing has
    # happened at all.
    chosen = filters.get("date")
    day = chosen or _last_sale_date(branch_ids) or timezone.localdate()

    sales = BirdSale.objects.filter(date=day)
    receipts = BirdSaleReceipt.objects.filter(date=day)
    used = ["date"] + (["branch"] if filters.get("branch") else [])
    orphan_money = 0.0
    if branch_ids is not None:
        sales = sales.filter(farm__branch_id__in=branch_ids)
        # Whatever was taken at these branches' own offices. An office with no
        # branch mapped to it is nobody's, so it is left out here rather than
        # folded into whichever branch is being looked at.
        receipts = receipts.filter(location_id__in=offices_for_branches(branch_ids))
        # What that leaves unaccounted for is worth saying to somebody who can
        # see the whole business and act on it. To a reader scoped to part of
        # it, money outside every branch is outside their access too, and a
        # total of it is not theirs to be shown.
        if is_unscoped(user):
            orphan_money = float(BirdSaleReceipt.objects.filter(date=day)
                                 .exclude(location_id__in=mapped_office_ids())
                                 .aggregate(t=Sum("amount"))["t"] or 0)

    totals = sales.aggregate(b=Sum("birds"), w=Sum("net_weight"), v=Sum("amount"))
    birds = float(totals["b"] or 0)
    weight = float(totals["w"] or 0)
    value = float(totals["v"] or 0)

    # Nothing sold *and* nothing received is an empty day. Money on a day with
    # no lifting is not empty — it is a payment against an earlier one, and
    # hiding it was how a ₹2,00,000 receipt showed up nowhere at all.
    money_in = float(receipts.aggregate(t=Sum("amount"))["t"] or 0)
    if not birds and not weight and not money_in:
        if branch_ids == []:
            # Two different empties, and telling them apart is the difference
            # between "ask an administrator" and "pick another branch".
            return {"stats": [{"label": "Sold birds", "value": "0"}],
                    "note": ("That branch is outside your access."
                             if filters.get("branch") else
                             "Your access does not include a branch to show "
                             "sales for."),
                    "filters_used": used}
        last = _last_sale_date(branch_ids)
        where = " here" if branch_ids is not None else ""
        # The trend goes on this return too. A day of noughts is exactly when
        # somebody wants to know whether the week behind it was quiet as well.
        return {"stats": [{"label": "Sold birds", "value": "0"}],
                **_sale_trend(branch_ids, day),
                "note": ("No bird sales on this day. The last was "
                         f"{last.strftime('%d-%m-%Y')}."
                         if last else f"No bird sales recorded{where} yet."),
                "filters_used": used}

    # Cash is cash; everything else — transfer, cheque, UPI, card — reaches a
    # bank, which is the split the overview asks for.
    cash = float(receipts.filter(mode="Cash").aggregate(t=Sum("amount"))["t"] or 0)
    banked = float(receipts.exclude(mode="Cash").aggregate(t=Sum("amount"))["t"] or 0)
    received = cash + banked
    outstanding = value - received

    # Age at sale, weighted by the birds that went out on each lifting: a
    # 12,000-bird lifting and a 200-bird one are not two equal opinions about
    # the age a flock leaves at.
    #
    # batch.start_date alone understates this: a batch created straight from a
    # chicks placement carries no start_date at all, so a card with even one
    # such lifting on the day would show no age at all rather than the age of
    # the liftings it *does* know. _placement_date falls back to that
    # placement's own date — the same rule the age reports already use.
    rows = list(sales.values_list("date", "batch_id", "birds"))
    batches = BroilerBatch.objects.in_bulk({b for _d, b, _c in rows if b})
    bird_days, head = 0.0, 0.0
    for sale_date, batch_id, count in rows:
        start = _placement_date(batches.get(batch_id))
        if not start:
            continue                       # no placement recorded: no age to take
        bird_days += max((sale_date - start).days, 0) * float(count or 0)
        head += float(count or 0)
    mean_age = (bird_days / head) if head else None

    return {
        "stats": [
            {"label": "Sold birds", "value": _num(birds),
             "icon": "fa-solid fa-kiwi-bird"},
            {"label": "Sold weight", "value": f"{weight:,.2f} Kg",
             "icon": "fa-solid fa-scale-balanced"},
            {"label": "Mean age", "value": ("—" if mean_age is None else f"{mean_age:.2f} d"),
             "sub": "weighted by birds", "icon": "fa-solid fa-hourglass-half"},
            {"label": "Mean body wt",
             "value": (f"{weight / birds:.3f} Kg" if birds else "—"),
             "sub": "sold weight per bird", "icon": "fa-solid fa-weight-hanging"},
            {"label": "Avg sale rate",
             "value": (f"₹{value / weight:,.2f}" if weight else "—"), "sub": "per kg",
             "icon": "fa-solid fa-tag"},
            {"label": "Sale value", "value": "₹" + _inr(value),
             "icon": "fa-solid fa-coins"},
            {"label": "Cash received", "value": "₹" + _inr(cash),
             "icon": "fa-solid fa-money-bill-wave"},
            {"label": "Bank received", "value": "₹" + _inr(banked),
             "sub": "transfer, cheque, UPI, card",
             "icon": "fa-solid fa-landmark"},
            {"label": "Difference", "value": "₹" + _inr(outstanding),
             "sub": "billed less received, this day",
             "icon": "fa-solid fa-arrow-trend-down",
             "tone": "bad" if outstanding > 0 else "good"},
        ],
        # Which day the card is showing, and what a branch view could not
        # account for.
        "note": _sale_note(day, chosen, orphan_money),
        "filters_used": used,
        **_sale_trend(branch_ids, day),
    }


def _receivables(viewable, filters, user=None):
    """Money owed to us, by customer.

    Split from payables because they were one widget sharing one row list, so
    the "largest outstanding" under Receivables listed suppliers alongside
    customers — the same party and the same figure appearing under both
    headings, which reads as money counted twice.

    Calls the balance report's own per-party row builder, so the dashboard
    total and the report total are the same number by construction. A party
    balance has no farm, line or supervisor dimension, so only the date
    applies — it becomes the "as on" date.
    """
    from sales.models import Customer
    from sales.views import _customer_balance_row

    day = filters.get("date") or timezone.localdate()
    as_on = filters.get("date")          # None = all time, i.e. today's position

    parties = [_customer_balance_row(c, None, as_on, day)
               for c in Customer.objects.all()]
    owed = [p for p in parties if p["debit"] > 0]
    total = sum((p["debit"] for p in owed), 0)
    return {
        "stats": [{"label": "Total receivable", "value": "₹" + _inr(total),
                   "sub": f"from {len(owed)} customer{'' if len(owed) == 1 else 's'}",
                   "tone": "warn" if total else None},
                  *_overdue_windows(owed, "debit")],
        "rows": [{"label": p["name"], "value": "₹" + _inr(p["debit"]),
                  "meta": f"{p['gap']}d"}
                 for p in sorted(owed, key=lambda p: -p["debit"])[:3]],
        "rows_title": "Largest outstanding" if owed else None,
        "note": "Nothing outstanding." if not owed else None,
        "filters_used": ["date"],
    }


def _payables(viewable, filters, user=None):
    """Money we owe, by supplier. The other half of what used to be one widget.

    See _receivables: the two were sharing a row list, so each heading listed
    the other's parties.
    """
    from purchase.models import Supplier
    from purchase.views import _supplier_balance_row

    day = filters.get("date") or timezone.localdate()
    as_on = filters.get("date")

    parties = [_supplier_balance_row(s, None, as_on, day)
               for s in Supplier.objects.all()]
    due = [p for p in parties if p["credit"] > 0]
    total = sum((p["credit"] for p in due), 0)
    # Suppliers carry no credit period in this system, so everything owed is
    # due now — stated here rather than left implied by a zero.
    return {
        "stats": [{"label": "Total payable", "value": "₹" + _inr(total),
                   "sub": f"to {len(due)} supplier{'' if len(due) == 1 else 's'}",
                   "tone": "warn" if total else None},
                  *_ageing(due, "credit", lambda _p: 0)],
        "rows": [{"label": p["name"], "value": "₹" + _inr(p["credit"]),
                  "meta": f"{p['gap']}d"}
                 for p in sorted(due, key=lambda p: -p["credit"])[:3]],
        "rows_title": "Largest outstanding" if due else None,
        "note": "Nothing outstanding." if not due else None,
        "filters_used": ["date"],
    }


def _stock_alerts(viewable, filters, user=None):
    """Negative balances — stock booked out of somewhere it was never booked in.

    These are always data errors, and they silently corrupt valuation until
    someone notices, which is exactly what a dashboard is for. Stock sits at a
    location: a Warehouse (an "Office"), which carries no Branch, Line or
    Supervisor of its own, or a Farm, which carries all three — so those three
    filters narrow the farm-located rows exactly as _scope_farms does
    elsewhere, and drop warehouse-located rows entirely once any of them is
    set, the same way choosing a Farm already excludes every warehouse.
    """
    from broiler.models import BroilerFarm
    from inventory.services.item_summary import negative_stock

    from user.services.scoping import allowed_ids, farm_ids_for

    farm_id = filters.get("farm")
    rows = negative_stock(as_of_date=filters.get("date"),
                          location_type="farm" if farm_id else None,
                          location_id=farm_id)
    used = ["date", "farm"]

    farm_filters = {k: filters[k] for k in ("branch", "line", "supervisor") if filters.get(k)}
    if farm_filters:
        used += list(farm_filters.keys())
        qs = BroilerFarm.objects.all()
        for key, field in (("branch", "branch_id"), ("line", "line"), ("supervisor", "supervisor_id")):
            if key in farm_filters:
                qs = qs.filter(**{field: farm_filters[key]})
        allowed_farm_ids = set(qs.values_list("id", flat=True))
        rows = [r for r in rows
                if r["location_type"] == "farm" and r["location_id"] in allowed_farm_ids]

    # Stock sits at a location, so the warehouse and farm scopes apply. Done
    # here rather than in negative_stock because that engine is shared with the
    # report, which does its own filtering.
    if user is not None:
        limits = {"warehouse": allowed_ids(user, "sectors"),
                  "farm": farm_ids_for(user)}
        if any(v is not None for v in limits.values()):
            rows = [r for r in rows
                    if limits.get(r["location_type"]) is None
                    or r["location_id"] in limits[r["location_type"]]]

    if not rows:
        return {"stats": [{"label": "Negative balances", "value": "0", "tone": "good"}],
                "note": "No negative stock anywhere.", "filters_used": used}

    worst = sorted(rows, key=lambda r: r["quantity"])[:5]
    return {
        "stats": [
            {"label": "Negative balances", "value": _num(len(rows)), "tone": "bad"},
            {"label": "Items affected", "value": _num(len({r["item_id"] for r in rows}))},
            {"label": "Locations", "value": _num(len({(r["location_type"], r["location_id"])
                                                      for r in rows}))},
        ],
        "rows": [{"label": r["item"], "value": _num(r["quantity"]),
                  "meta": r["location"]} for r in worst],
        "rows_title": "Worst offenders",
        "more": max(0, len(rows) - 5),
        "filters_used": used,
    }


#: One colour per module, so the band and the findings list agree at a glance.
MODULE_COLOURS = {
    "Broiler": "#3b82f6",
    "Purchase": "#f59e0b",
    "Inventory": "#10b981",
    "Sales": "#8b5cf6",
    "Account": "#64748b",
    "Hatchery": "#ec4899",
    "Human Resource": "#06b6d4",
}


def _duplicate_entries(viewable, filters, user=None):
    """Records that look like they were entered twice, across every module.

    Counts only. The analyser's second query per check — the one that fetches
    the matching rows so the page can table them — is the expensive half, and a
    card saying "3 possible duplicates" never needed it; the page itself does
    the full pass when somebody opens it.

    Reuses ``duplicate_scan`` rather than counting anything itself, for the
    reason at the top of this module: a dashboard that disagrees with the page
    it links to is worse than no dashboard.

    None of the dashboard's filters apply. Duplicates are a property of the
    records themselves, and the scan spans modules that have no farm, branch or
    supervisor dimension at all — so an empty ``filters_used`` here is what
    makes the card say so rather than quietly ignoring them.
    """
    from user.services import duplicate_scan

    checks = duplicate_scan.run(counts_only=True)
    totals = duplicate_scan.summary(checks)
    found = sorted((c for c in checks if c.count), key=lambda c: -c.count)

    if totals["failed"]:
        note = f"{len(totals['failed'])} check(s) could not run — open the page for the reason."
    elif not found:
        note = f"Nothing found in {totals['checks']} checks."
    else:
        note = None

    stats = [
        {"label": "Checks run", "value": _num(totals["checks"])},
        {"label": "Possible duplicates", "value": _num(totals["groups"]),
         "tone": "bad" if totals["groups"] else "good"},
        {"label": "Entry duplicates", "value": _num(totals["entry_groups"]),
         "tone": "bad" if totals["entry_groups"] else "good"},
        {"label": "Records involved", "value": _num(totals["records"])},
    ]

    # Module-wise, so the card says where the work is before it is opened.
    # Only modules with something to show: a band of zeros is chart furniture.
    by_module: dict[str, int] = {}
    for check in found:
        by_module[check.module] = by_module.get(check.module, 0) + check.count
    ordered = sorted(by_module.items(), key=lambda kv: -kv[1])
    total = sum(count for _name, count in ordered) or 1
    bands = [{"label": name, "count": count,
              "share": round(count * 100.0 / total, 1),
              "colour": MODULE_COLOURS.get(name, "#94a3b8")}
             for name, count in ordered]

    return {
        "stats": stats,
        # Its own shape, drawn by duplicatesCard in home.html: a share-of-total
        # band reads better here than the generic bar chart, because the
        # question is "which module holds the work", not "how many each".
        "bands": bands,
        "findings": [{"title": c.title, "count": c.count, "module": c.module,
                      "matched_on": c.matched_on,
                      "colour": MODULE_COLOURS.get(c.module, "#94a3b8")}
                     for c in found[:5]],
        "more": max(0, len(found) - 5),
        "checked_at": timezone.localtime().strftime("%d-%m-%Y %H:%M"),
        "note": note,
        # Deliberately empty: see the docstring.
        "filters_used": [],
    }


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

#: key, title, the tab codes that gate it, the page it links to, and its look.
def _duration(minutes):
    """"6h 42m" — the way this module writes a travel time."""
    minutes = int(minutes or 0)
    hours, mins = divmod(minutes, 60)
    if hours and mins:
        return f"{hours}h {mins:02d}m"
    return f"{hours}h" if hours else f"{mins}m"


def _farm_route(viewable, filters, user=None):
    """Today's planned round: how far, how long, and what is next.

    The planner's own summary, small enough to read on the way out of the
    door. It shows a *saved* round rather than calculating one — a dashboard
    that called a routing provider on every page load would cost money to look
    at, and the figures here have to match the ones on the route itself
    anyway.

    "Next visit" is the first stop nobody has checked into yet, which is the
    only question a supervisor halfway through a day is actually asking.
    """
    from broiler.models import Branch, FarmRoute
    from user.services.scoping import branches_for

    day = filters.get("date") or timezone.localdate()
    routes = (FarmRoute.objects.filter(date=day)
              .exclude(status=FarmRoute.STATUS_CANCELLED)
              .select_related("branch", "supervisor", "trip")
              .prefetch_related("stops__farm"))
    allowed = set(branches_for(user, Branch.objects.all())
                  .values_list("id", flat=True))
    routes = [r for r in routes
              if not r.branch_id or r.branch_id in allowed]
    if filters.get("branch"):
        routes = [r for r in routes if r.branch_id == filters["branch"]]
    if filters.get("supervisor"):
        routes = [r for r in routes if r.supervisor_id == filters["supervisor"]]

    if not routes:
        return {"stats": [{"label": "Routes today", "value": "0"}],
                "note": "No round has been planned for this day.",
                "filters_used": ["date", "branch", "supervisor"]}

    farms = sum(r.farm_count for r in routes)
    distance = sum(float(r.planned_distance_km or 0) for r in routes)
    minutes = sum(int(r.planned_minutes or 0) for r in routes)
    # An estimate anywhere in the day makes the total an estimate, and the
    # card says so rather than letting a straight-line figure read as a
    # measured one.
    estimated = any(r.distance_basis == FarmRoute.BASIS_STRAIGHT for r in routes)

    nxt, nxt_km = None, None
    for route in sorted(routes, key=lambda r: r.id):
        for stop in route.stops.all():
            if stop.kind == "farm" and not stop.visited_at:
                nxt = stop.label or (stop.farm.farm_name if stop.farm_id else "")
                nxt_km = float(stop.leg_distance_km or 0)
                break
        if nxt:
            break

    stats = [
        {"label": "Farms", "value": _num(farms)},
        {"label": "Distance", "value": f"{distance:,.1f} km",
         "sub": "straight-line estimate" if estimated else "by road"},
        {"label": "Estimated time", "value": _duration(minutes)},
    ]
    if nxt:
        stats.append({"label": "Next visit", "value": nxt,
                      "sub": f"{nxt_km:,.1f} km from the last stop"})
    else:
        stats.append({"label": "Next visit", "value": "—",
                      "sub": "every farm on the round has been reached"})
    return {"stats": stats,
            "note": (f"{len(routes)} round{'' if len(routes) == 1 else 's'} planned "
                     f"for {day.strftime('%d-%m-%Y')}."),
            "filters_used": ["date", "branch", "supervisor"]}


def _broiler_activity(viewable, filters, user=None):
    """Recent events across the broiler farms this user can see, newest first.

    The gathering itself lives in broiler.services.activity_log, shared with
    the full Recent Activity Log page this card links to — one definition of
    what counts as an event and how it is scoped, so the card and the page
    can never disagree about either.
    """
    from broiler.models import BroilerFarm
    from broiler.services.activity_log import (CATEGORIES, activity_ago,
                                               as_datetime, gather_events)

    day = filters.get("date") or timezone.localdate()
    used = list(FILTER_KEYS)
    events = gather_events(filters, user)

    def scoped(qs, prefix):
        qs = _scope_farms(qs, filters, prefix)
        return qs if user is None else _scope_to_user(qs, user, prefix)

    total_farms = scoped(BroilerFarm.objects.all(), "").count()

    if not events:
        # A quiet week is still worth measuring. The card used to answer with
        # one grey sentence in the middle of four hundred pixels of white,
        # which reads as a card that failed to load rather than as a week
        # nothing happened in — and it left the farm count out, which is the
        # figure that says how big the nothing is.
        #
        # Only the two facts that are true without any events. "Stock Alerts"
        # is not among them: zero events in the category is not the same
        # statement as zero items below zero, and there is a card of its own
        # that answers that one.
        quiet = [{"label": "Total Activities", "value": "0",
                  "sub": "in the last 7 days"}]
        if total_farms:
            quiet.append({"label": "Active Farms",
                          "value": f"0 / {_num(total_farms)}",
                          "sub": "Farms with activity today"})
        return {"timeline": [], "timeline_filters": [], "footer_stats": quiet,
                "empty": "Nothing has been recorded on these farms this week.",
                "filters_used": used}

    stock_alerts = sum(1 for e in events if e["category"] == "stock")
    farms_today = {e["farm"] for e in events if as_datetime(e["when"]).date() == day}

    # The card wants a rounded-off display string; the page it links to keeps
    # the real timestamp, which is why the two take different shapes of the
    # same row rather than sharing one.
    timeline = []
    for event in events[:12]:
        row = {k: v for k, v in event.items() if k != "when"}
        row["time_ago"] = activity_ago(as_datetime(event["when"]))
        timeline.append(row)

    present = {e["category"] for e in events}
    timeline_filters = [{"key": "all", "label": "All Activities"}] + [
        {"key": k, "label": label} for k, label, _colour in CATEGORIES if k in present]

    footer_stats = [
        {"label": "Total Activities", "value": _num(len(events)),
         "sub": "in the last 7 days"},
        {"label": "Last Activity", "value": timeline[0]["time_ago"],
         "sub": f"{timeline[0]['title']} — {timeline[0]['farm']}"},
        {"label": "Stock Alerts", "value": _num(stock_alerts),
         "tone": "bad" if stock_alerts else "good"},
    ]
    if total_farms:
        footer_stats.append({
            "label": "Active Farms", "value": f"{len(farms_today)} / {_num(total_farms)}",
            "sub": "Farms with activity today",
        })

    return {
        "timeline": timeline,
        "timeline_filters": timeline_filters,
        "footer_stats": footer_stats,
        "note": None,
        "filters_used": used,
    }


#: One line under each card's name, saying what it answers.
#:
#: A dashboard is a dozen cards with two-word titles, and "Liftings" and
#: "Sale Overview" both sound like they might hold the day's birds. The line
#: costs nothing to read once and settles which card to look at.
#:
#: Kept out of the WIDGETS tuples so adding one to a card does not mean
#: re-typing its permissions, and out of the templates so the phone and the
#: web page cannot end up describing the same card differently.
SUBTITLES = {
    "live_flock": "Birds on the farms right now",
    "daily_entries": "What the farms reported today",
    "flock_ages": "Available birds, by age",
    "liftings": "Birds lifted from farms",
    "sale_overview": "Today's sale summary",
    "broiler_activity": "Live farm activities",
    "farm_route": "Today's planned round",
    "receivables": "What customers still owe",
    "payables": "What is still owed to suppliers",
    "stock_alerts": "Items that have gone below zero",
}


WIDGETS = [
    ("live_flock", "Live Flock", ("live_flock_summary_report",),
     "live_flock_summary_report", "fa-solid fa-egg", "gs-blue", _live_flock),
    ("daily_entries", "Daily Entries", ("daily_entry_list",),
     "daily_entry_list", "fa-solid fa-clipboard-check", "gs-green", _daily_entries),
    ("flock_ages", "Age wise Available Birds", ("live_flock_summary_report",),
     "live_flock_summary_report", "fa-solid fa-chart-column", "gs-purple", _flock_ages),
    ("liftings", "Lifting Details", ("bird_sale_list",),
     "bird_sale_list", "fa-solid fa-truck-fast", "gs-cyan", _liftings),
    ("sale_overview", "Sale Overview", ("bird_sale_list",),
     "bird_sale_list", "fa-solid fa-receipt", "gs-green", _sale_overview),
    # Rendered with the other cards, then lifted into the row beside Alerts —
    # what needs attention next to what just happened. home.html does the
    # moving (placeActivity), so this entry's position no longer decides where
    # the card lands, only that it is built with the rest.
    #
    # Gated on any of the five transaction lists it draws from — the same
    # "any of these" shape as Farm Route Today — and opens the full Recent
    # Activity Log, which is the same events without the card's cut-off.
    ("broiler_activity", "Broiler — Recent Activity",
     ("activity_log", "chicks_placement_list", "stock_transfer_list",
      "daily_entry_list", "medicine_entry_list", "bird_sale_list"),
     "activity_log", "fa-solid fa-clock-rotate-left", "gs-green", _broiler_activity),
    # Gated on Route History and linking to it, not to the planner: the gate is
    # an "any of these" test, so a widget that links outside it would show a
    # card to somebody who cannot open what it points at. What this reads is
    # saved rounds, which is what Route History shows.
    ("farm_route", "Farm Route Today", ("route_history",),
     "route_history", "fa-solid fa-route", "gs-cyan", _farm_route),
    # Two widgets, not one: each answers to its own permission, so a user who
    # may see customer balances and not supplier ones now gets the half they
    # are entitled to instead of a card mixing both.
    ("receivables", "Receivables", ("customer_balance",),
     "customer_balance", "fa-solid fa-indian-rupee-sign", "gs-orange", _receivables),
    ("payables", "Payables", ("supplier_balance",),
     "supplier_balance", "fa-solid fa-indian-rupee-sign", "gs-amber", _payables),
    ("stock_alerts", "Stock Alerts", ("negative_stock_report",),
     "negative_stock_report", "fa-solid fa-triangle-exclamation", "gs-red", _stock_alerts),
    # Its own full-width row (see home.html): it lists findings from any of
    # seven modules, and a third of a row cannot carry a check title, a count
    # and the module it came from without wrapping every line.
    ("duplicates", "Duplicate Entries", ("duplicate_analyser",),
     "duplicate_analyser", "fa-solid fa-clone", "gs-orange", _duplicate_entries),
]


#: The dashboard blocks that are not data cards: rendered server-side in
#: home.html, so they have no builder — but they are switched off and ordered
#: from the same page, because "which widgets do I see" should mean all of them.
EXTRA_PANELS = [
    ("quick_actions", "Quick Actions",
     ("broiler_batch", "chicks_placement_list", "stock_transfer_list",
      "daily_entry_list", "medicine_entry_list", "bird_sale_list",
      "bird_sale_receipt_list"),
     "fa-solid fa-bolt", "gs-purple"),
    # A quick "how far is that farm" without opening the finder.
    ("farm_distance", "Farm Distance Finder", ("farm_distance_finder",),
     "fa-solid fa-location-dot", "gs-purple"),
    ("field_team", "Field Team — Live", ("tracking_dashboard",),
     "fa-solid fa-location-dot", "gs-cyan"),
    # No tab gate: alerts are addressed to a person, not granted by a module.
    # See the empty-tabs note in dashboard_panels.
    ("alerts_widget", "Alerts & Notifications", (),
     "fa-solid fa-bell", "gs-red"),
    # The exceptions somebody has to answer for, as against the feed of
    # everything that has been raised. Same gate, same reasoning.
    ("action_required", "Action Required", (),
     "fa-solid fa-triangle-exclamation", "gs-red"),
]


#: Default top-to-bottom order of the dashboard, and so the order a group is
#: offered when it has never been configured. Quick Actions leads: it is the one
#: block people act on rather than read.
#:
#: Only the default. A group with saved rows carries its own positions, so
#: changing this never moves anybody's configured dashboard.
DEFAULT_PANEL_ORDER = (
    "quick_actions",
    # Then Action Required, then the alerts feed. The three at the top are the
    # blocks people act on: where to start work, what has gone wrong that is
    # still open, and everything that has been raised. Only below them does
    # the dashboard begin reporting figures — a list of exceptions sitting
    # under three rows of totals is a list nobody scrolls to.
    "action_required",
    "alerts_widget",
    "farm_distance",
    # Live Flock, Daily Entries and Age wise Available Birds share a row: they
    # are the same question in three parts — what is on the farms, whether it
    # reported today, and when it goes out.
    "live_flock", "daily_entries", "flock_ages",
    "liftings", "sale_overview",
    "broiler_activity",
    # The day's round sits with the field widgets rather than the money ones:
    # it is about who is going where, which is the same question Field Team
    # answers from the other end.
    "farm_route",
    "receivables", "payables", "stock_alerts",
    # Before Field Team and on a row of its own: data health is something you
    # check and clear, so it reads better as a band than as one card in three.
    "duplicates",
    "field_team",
)

#: Blocks drawn by home.html itself rather than in the data-card grid, so their
#: positions say nothing about where that grid sits.
SERVER_PANELS = ("quick_actions", "field_team", "farm_distance")


def all_panels():
    """``(key, title, tabs, icon, colour)`` for every switchable block,
    in DEFAULT_PANEL_ORDER."""
    by_key = {key: (key, title, tabs, icon, colour)
              for key, title, tabs, _url, icon, colour, _build in WIDGETS}
    by_key.update({row[0]: row for row in EXTRA_PANELS})

    ordered = [by_key.pop(key) for key in DEFAULT_PANEL_ORDER if key in by_key]
    # A panel added to the registry but not yet placed above still appears,
    # after the ones that were — better than silently vanishing.
    ordered.extend(by_key.values())
    return ordered


def dashboard_panels(user, as_group=None, prefs_override=None):
    """``{key: position}`` for the dashboard blocks this user may see.

    Both gates applied: the tab matrix decides what is possible, Dashboard
    Access decides what is wanted. Used by home.html to show and order the
    server-rendered blocks alongside the data cards.
    """
    if as_group is not None:
        viewable, prefs = group_viewable_tabs(as_group), group_preferences(as_group)
        decided = saved_keys(group=as_group)
    else:
        viewable, prefs = allowed_view_tabs(user), widget_preferences(user)
        decided = saved_keys(user=user)
    if prefs_override is not None:
        # An override is the editor's live form, which posts every widget — so
        # it has an opinion about all of them and nothing is "undecided".
        prefs, decided = prefs_override, {k for k, *_ in all_panels()}
    out = {}
    for index, (key, _title, tabs, _icon, _colour) in enumerate(all_panels()):
        # An empty tabs tuple means the panel is not owned by any module page,
        # so there is no report permission to inherit. Only Alerts uses this:
        # every user reads the notifications addressed to them regardless of
        # which modules they can open, and the payload is scoped per user
        # anyway. Dashboard Access can still switch it off, which is the point
        # of listing it here rather than hard-coding it into home.html.
        if tabs and not any(t in viewable for t in tabs):
            continue
        # Switched off only counts when the configuration actually says so. A
        # widget the registry gained since the last save was never offered to
        # the administrator, so it defaults on — matching what the editor shows
        # for it, which is a ticked switch.
        if prefs is not None and key in decided and key not in prefs:
            continue
        out[key] = (prefs or {}).get(key, index)
    return out


def parse_panel_override(raw):
    """``"live_flock:0,stock_alerts:1"`` -> ``{"live_flock": 0, ...}``.

    Lets the editor preview the switches as they stand rather than as they were
    last saved. An empty string is a real answer — "nothing enabled" — so the
    caller distinguishes absent from empty, not this function.

    Unknown keys are dropped: this arrives from a querystring, and it can only
    ever hide panels anyway, since the tab gate is applied separately.
    """
    known = {key for key, *_ in all_panels()}
    prefs = {}
    for chunk in (raw or "").split(","):
        key, _, position = chunk.partition(":")
        key = key.strip()
        if key in known:
            prefs[key] = int(position) if position.strip().isdigit() else 0
    return prefs


def group_viewable_tabs(group):
    """Tabs a group may view — the group-level twin of allowed_view_tabs.

    It has to reproduce *all* of that function's rules, not just the permission
    rows, or the preview quietly withholds panels the group really would get:

    * Access Type = Admin bypasses the matrix entirely, and
    * a group with no rows at all is treated as unconfigured, which ``user_can``
      reads as unrestricted rather than as forbidden.
    """
    from user.access import ALL_TAB_CODES
    from user.models import GroupTabPermission

    profile = getattr(group, "access_profile", None)
    if profile is not None and (profile.access_type == "admin"):
        return set(ALL_TAB_CODES)

    tabs = set(GroupTabPermission.objects.filter(group=group)
               .filter(_group_any_action_q())
               .values_list("tab_code", flat=True))
    return tabs or set(ALL_TAB_CODES)


def withheld_panels(group, prefs_override=None):
    """Titles of panels switched on but withheld by the tab matrix.

    Without this the preview just looks broken: six switched on, three shown,
    no explanation.
    """
    viewable = group_viewable_tabs(group)
    prefs = group_preferences(group) if prefs_override is None else prefs_override
    out = []
    for key, title, tabs, _icon, _colour in all_panels():
        wanted = key in prefs if prefs is not None else True
        # A panel with no tabs cannot be withheld — there is no report
        # permission behind it. Same rule as dashboard_panels/panels_for_group;
        # all three have to agree or the preview contradicts the dashboard.
        if wanted and tabs and not any(t in viewable for t in tabs):
            out.append(title)
    return out


def group_preferences(group):
    """``{key: position}`` for a group, or None when it is unconfigured."""
    from user.models import GroupDashboardWidget

    rows = list(GroupDashboardWidget.objects.filter(group=group))
    if not rows:
        return None
    return {r.widget_key: r.position for r in rows if r.enabled}


def saved_keys(group=None, user=None):
    """Which widgets a configuration has actually *decided* about.

    An enabled-only map cannot tell "switched off" from "added to the registry
    after this group was last saved", and those need opposite answers. A save
    writes a row for every widget in the registry, so a key with no row at all
    is one the administrator has never been shown — treating it as off hides a
    new widget from every configured group, silently and permanently.

    That is exactly what happened to Alerts & Notifications: groups configured
    before it existed never saw it, while the editor showed its switch on.
    """
    from user.models import GroupDashboardWidget

    rows = GroupDashboardWidget.objects.all()
    if group is not None:
        rows = rows.filter(group=group)
    elif user is not None and getattr(user, "is_authenticated", False):
        own = own_widget_rows(user)
        if own:
            return {r.widget_key for r in own}
        rows = rows.filter(group__in=user.groups.all())
    else:
        return set()
    return set(rows.values_list("widget_key", flat=True))


def panels_for_group(group):
    """What a group's dashboard would hold — for the Preview action.

    Answers for the *group* rather than a signed-in user, so an administrator
    can see the result without impersonating anyone. Each panel reports both
    halves of the decision: whether the group's tabs allow it at all, and
    whether Dashboard Access has it switched on.
    """
    from user.models import GroupDashboardWidget

    # Shared with the preview so the two can never disagree — this used to run
    # its own query and missed the Admin bypass and the unconfigured rule.
    allowed = group_viewable_tabs(group)
    rows = {r.widget_key: r for r in
            GroupDashboardWidget.objects.filter(group=group)}
    configured = bool(rows)

    out = []
    for index, (key, title, tabs, icon, colour) in enumerate(all_panels()):
        row = rows.get(key)
        out.append({
            "key": key, "title": title, "icon": icon, "colour": colour,
            "tabs": list(tabs),
            # No tabs means no report permission to inherit, so the matrix has
            # nothing to withhold — the same rule dashboard_panels applies.
            "permitted": not tabs or any(t in allowed for t in tabs),
            "switched_on": row.enabled if row else not configured or False,
            "position": row.position if row else index,
        })
    out.sort(key=lambda p: p["position"])
    for p in out:
        p["shown"] = p["permitted"] and p["switched_on"]
    return out


def _group_any_action_q():
    from django.db.models import Q
    from user.access import ACTIONS

    q = Q()
    for action in ACTIONS:
        q |= Q(**{f"can_{action}": True})
    return q


def own_widget_rows(user):
    """This person's own dashboard rows, when their own setup is switched on.

    ``[]`` while the switch is off, or on with nothing saved — then the groups
    answer, exactly as before."""
    from user.models import UserDashboardWidget, UserProfile

    if not getattr(user, "pk", None):
        return []
    if not UserProfile.objects.filter(user=user, individual_dashboard=True).exists():
        return []
    return list(UserDashboardWidget.objects.filter(user=user))


def widget_preferences(user):
    """``{widget_key: position}`` for the widgets this user's groups enable.

    ``None`` means "not configured" — no group has said anything about widgets,
    so every widget the tab matrix allows is shown, in registry order. That
    keeps groups working that predate this setting.

    Enabled in *any* group wins, at the earliest position any group gives it,
    which is how the tab matrix combines groups too.

    Deliberately *not* skipped for unrestricted users. The Admin access type
    and the superuser flag are about what someone may reach; which cards they
    want and in what order is a preference, and skipping it here meant
    configuring a manager group's dashboard silently did nothing — the preview
    showed the chosen order and their real dashboard showed the registry one.
    A user in no configured group still gets None, so nothing changes for a
    superuser who is not in one.
    """
    from user.models import GroupDashboardWidget

    if not user or not user.is_authenticated:
        return None
    own = own_widget_rows(user)
    if own:
        # The person's own cards replace their groups', not add to them.
        return {r.widget_key: r.position for r in own if r.enabled}
    rows = list(GroupDashboardWidget.objects.filter(group__in=user.groups.all()))
    if not rows:
        return None

    prefs = {}
    for row in rows:
        if not row.enabled:
            continue
        if row.widget_key not in prefs or row.position < prefs[row.widget_key]:
            prefs[row.widget_key] = row.position
    return prefs


def _link(url_name, viewable, filters):
    """The report link, carrying whatever of the filter the report understands."""
    from urllib.parse import urlencode
    from django.urls import NoReverseMatch, reverse

    if url_name not in viewable:
        return ""
    try:
        url = reverse(url_name)
    except NoReverseMatch:
        return ""
    # Only the broiler reports share this filter vocabulary; sending branch=3 to
    # the Customer Balance report would just be noise in its querystring.
    if url_name in ("live_flock_summary_report", "daily_entry_list"):
        carried = {k: (v.isoformat() if k == "date" else v)
                   for k, v in filters.items() if v}
        if carried:
            url += "?" + urlencode(carried)
    return url


def _ignored_note(filters, used):
    """Name the filters a widget could not act on, so a figure is never quietly
    unfiltered."""
    ignored = [FILTER_LABELS[k] for k in _active(filters) if k not in used]
    if not ignored:
        return None
    if len(ignored) == 1:
        return f"{ignored[0]} does not apply here."
    return f"{', '.join(ignored[:-1])} and {ignored[-1]} do not apply here."


def _scope_signature(user):
    """Short, stable key for a user's data scope, for the widget cache."""
    from user.services.scoping import SCOPES, allowed_ids, is_unscoped

    if is_unscoped(user):
        return "all"
    parts = []
    for scope in sorted(SCOPES):
        ids = allowed_ids(user, scope)
        parts.append("*" if ids is None else ",".join(str(i) for i in sorted(ids)))
    return "|".join(parts)


def _positions(prefs):
    """Where each widget sits, saved ones and never-configured ones together.

    A saved dashboard numbers its cards 0, 1, 2… A widget added to the registry
    afterwards has no number, and taking one from the default order instead
    mixes two numberings: the new card landed wherever that index happened to
    fall among the saved ones, which is how Lifting Details ended up beside
    Receivables and Sale Overview beside Payables.

    So an undecided widget is placed immediately after whichever card precedes
    it in the default order — the position it was designed to hold, expressed
    in the numbering the configuration is actually using.
    """
    if not prefs:
        return dict(prefs or {})
    places, previous, nudge = dict(prefs), None, 0
    for key in DEFAULT_PANEL_ORDER:
        if key in prefs:
            previous, nudge = prefs[key], 0
        else:
            nudge += 1
            # Before everything if it leads the order and nothing above it is
            # configured; otherwise a hair after the card it follows.
            places[key] = (previous if previous is not None else -1) + nudge / 1000
    return places


def dashboard_widgets(user, filters=None, use_cache=True, as_group=None,
                      prefs_override=None):
    """Widget payloads for everything ``user`` is allowed to see.

    One widget failing must not take the dashboard down with it, so a builder
    that raises is logged and rendered as a card that says so.
    """
    filters = filters or dict.fromkeys(FILTER_KEYS)
    # ``as_group`` answers for a group rather than the signed-in user, so the
    # Dashboard Access preview can render the real dashboard as that group would
    # get it instead of the viewer's own.
    if as_group is not None:
        viewable, prefs = group_viewable_tabs(as_group), group_preferences(as_group)
        decided = saved_keys(group=as_group)
    else:
        viewable = allowed_view_tabs(user)
        # A second, narrower switch on top of the tab gate: it can hide a widget
        # the matrix allows, never reveal one it withholds.
        prefs = widget_preferences(user)
        decided = saved_keys(user=user)
    if prefs_override is not None:
        # The editor previewing its own unsaved switches. It posts every widget,
        # so it has an opinion about all of them.
        prefs = prefs_override
        decided = {k for k, *_ in WIDGETS}
    # A filtered view is a deliberate question with an unbounded key space;
    # only the default dashboard is worth caching.
    use_cache = (use_cache and not _active(filters)
                 and as_group is None and prefs_override is None)

    places = _positions(prefs)
    out = []
    for key, title, tabs, url_name, icon, colour, build in WIDGETS:
        if not any(t in viewable for t in tabs):
            continue
        # Switched off only counts when the configuration actually says so — the
        # same rule dashboard_panels applies to the server-rendered blocks. A
        # widget the registry gained since the group was last saved was never
        # offered to the administrator, and treating its missing row as "off"
        # hid it from every configured group, silently and for good. That is how
        # Alerts & Notifications went missing; the panels were fixed and the
        # data cards were left reading the old way, so a new card appeared for
        # unconfigured groups only.
        if prefs is not None and key in decided and key not in prefs:
            continue
        card = {"key": key, "title": title, "icon": icon, "colour": colour,
                "subtitle": SUBTITLES.get(key, ""),
                "url": _link(url_name, viewable, filters)}
        # The visible tabs are part of the key: Receivables & Payables builds a
        # different body for someone who may see only one of its two halves.
        # So is the data scope — without it a user limited to one branch would
        # be served the figures computed for another.
        seen = "|".join(sorted(t for t in tabs if t in viewable))
        cache_key = f"dash:widget:{key}:{seen}:{_scope_signature(user)}"
        body = cache.get(cache_key) if use_cache else None
        if body is None:
            try:
                body = build(viewable, filters, user) or {}
            except Exception:
                logger.exception("dashboard widget %r failed", key)
                body = {"error": True,
                        "note": "This figure could not be calculated just now."}
            else:
                if use_cache:
                    cache.set(cache_key, body, CACHE_SECONDS)
        card.update(body)
        card["ignored"] = _ignored_note(filters, card.get("filters_used") or [])
        card["position"] = places.get(key, len(out))
        out.append(card)

    if prefs is not None:
        # Stable: widgets sharing a position keep their registry order.
        out.sort(key=lambda c: c["position"])
    return out
