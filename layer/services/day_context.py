"""What a Daily Record needs to show about one flock's day in one shed: the flock's age, the birds before and
after, anything else that changed the count that day, and the feed already recorded (so that it is not entered
a second time). And what a Feed Consumption entry needs while it is typed, so that wrong kilograms show up: the
grams per bird they come to, beside the breed standard and the feeding schedule, and what the store holds.

Read-only: nothing here saves. The bird figures are sums of the bird ledger, with the entry's own rows left out:
a posted entry being corrected is then counted as posting will count it, after its old rows are reversed.
"""
from bisect import bisect_left, bisect_right
from collections import defaultdict

from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.db.models import Sum
from django.urls import reverse

from layer import formats
from layer.models import (LayerBirdLedger, LayerDailyRecord, LayerFeedConsumption, LayerFeedSchedule, LayerFlock,
                          WorkflowDocument)
from layer.scoping import scope
from layer.services import stock
from layer.services.standards import (FEED_TOLERANCE_PCT, beyond_feed_tolerance, line_for, standard_for,
                                      variance_pct)

DAILY_TAB, FEED_TAB = "layer_daily_record_list", "layer_feed_consumption_list"


def _total(rows):
    return rows.aggregate(t=Sum("quantity"))["t"] or 0


def _other_rows(record):
    """The flock's ledger in the entry's shed, without what the entry itself wrote."""
    rows = LayerBirdLedger.objects.filter(flock_id=record.flock_id, shed_id=record.shed_id)
    if record.pk:
        rows = rows.exclude(source_content_type=ContentType.objects.get_for_model(LayerDailyRecord),
                            source_object_id=record.pk)
    return rows


def _changes(rows, day):
    """Everything else that moved the count that day, netted by kind. A cancelled move nets to nothing."""
    names = dict(LayerBirdLedger.MOVEMENTS)
    found = (rows.filter(date=day).values("movement_type").order_by("movement_type")
             .annotate(birds=Sum("quantity")))
    return [f"{names.get(r['movement_type'], r['movement_type'])} {formats.signed(r['birds'])}"
            for r in found if r["birds"]]


def _feed(user, record):
    """``(item, notes)`` for the day's feed entries, or ``(None, [])`` for a user who may not see them."""
    from user.access import user_can
    if not user_can(user, FEED_TAB, "view"):
        return None, []
    entries = list(scope(user, LayerFeedConsumption.objects
                         .filter(flock_id=record.flock_id, shed_id=record.shed_id, date=record.date)
                         .exclude(status=WorkflowDocument.CANCELLED)).order_by("id"))
    posted = sum(e.quantity_kg for e in entries if e.status == WorkflowDocument.POSTED)
    waiting = sum(1 for e in entries if e.status != WorkflowDocument.POSTED)
    if not entries:
        shown = "none recorded"
    else:
        shown = f"{formats.number(posted)} kg posted"
        if waiting:
            shown += f", {waiting} not posted"
    notes = [{"text": f"Feed {e}: {formats.number(e.quantity_kg)} kg ({e.get_status_display()})",
              "url": reverse("layer_feed_consumption_detail", args=[e.pk]), "problem": False} for e in entries]
    return ["Feed this day", shown, False], notes


def _age(record):
    weeks = record.flock.age_weeks(record.date)
    return ["Age", "not known" if weeks is None else f"{weeks} week{'' if weeks == 1 else 's'}", False]


def _after(record, rows, lost):
    """``(birds posting can take off, the closing item after taking ``lost`` off)``. ``rows`` leave the entry out."""
    on_the_day = _total(rows.filter(date__lte=record.date))
    # posting refuses to take more than the shed held then, or holds now
    removable = max(min(on_the_day, _total(rows)), 0)
    short = lost > removable
    return removable, ["Closing birds after this entry",
                       "not enough birds" if short else formats.whole(on_the_day - lost), short]


def _heading(record):
    return f"{record.flock.name} in {record.shed.name}, {record.shed.farm.name}"


#: The website's Daily Record register, as ``(heading, hidden until asked for)``. A row reads across: opening
#: birds, plus the day's other changes, less dead and culled, leaves the closing birds. The phone keeps the
#: shorter list in ``views.DOCS``.
REGISTER_BEFORE_FEED = [(heading, False) for heading in (
    "Record No", "Date", "Flock", "Shed", "Age (wk)", "Opening birds", "Other changes", "Dead", "Culled",
    "Closing birds")]
REGISTER_FEED = ("Feed posted (kg)", False)
REGISTER_EXTRAS = [("Water (litres)", True), ("Temperature (C)", True), ("Humidity (%)", True)]


def _birds(records):
    """``{(flock, shed): {date: birds that day}}`` for every flock and shed on the register."""
    days = defaultdict(dict)
    for row in (LayerBirdLedger.objects
                .filter(flock_id__in={r.flock_id for r in records}, shed_id__in={r.shed_id for r in records})
                .values("flock_id", "shed_id", "date").order_by("flock_id", "shed_id", "date")
                .annotate(birds=Sum("quantity"))):
        days[row["flock_id"], row["shed_id"]][row["date"]] = row["birds"]
    return days


def warm_birds(records):
    """Work out, in one query, the birds each record's shed held up to and including its day, so a list of
    records does not ask the ledger once for each. It is the figure ``birds_in_shed()`` gives, and what the
    closing birds and the grams per bird are worked from."""
    records = list(records)
    if not records:
        return
    days = _birds(records)
    running = {}                                              # (flock, shed) -> (sorted dates, running totals)
    for key, by_day in days.items():
        dates = sorted(by_day)
        totals, held = [], 0
        for day in dates:
            held += by_day[day]
            totals.append(held)
        running[key] = (dates, totals)
    for r in records:
        dates, totals = running.get((r.flock_id, r.shed_id), ((), ()))
        up_to = bisect_right(dates, r.date)                   # days up to and including the record's own
        before = bisect_left(dates, r.date)                   # days strictly before it: the opening birds
        r._birds_on_day = totals[up_to - 1] if up_to else 0
        r._birds_before_day = totals[before - 1] if before else 0


def _own_birds(records):
    """What each entry itself has on the ledger for its flock, shed and day."""
    rows = (LayerBirdLedger.objects
            .filter(source_content_type=ContentType.objects.get_for_model(LayerDailyRecord),
                    source_object_id__in=[r.pk for r in records])
            .values("source_object_id", "flock_id", "shed_id", "date")
            .order_by("source_object_id", "flock_id", "shed_id", "date").annotate(birds=Sum("quantity")))
    return {(r["source_object_id"], r["flock_id"], r["shed_id"], r["date"]): r["birds"] for r in rows}


def _posted_feed(user, records):
    """``{(flock, shed, date): kg}`` of posted feed the user may see."""
    rows = (scope(user, LayerFeedConsumption.objects
                  .filter(flock_id__in={r.flock_id for r in records}, shed_id__in={r.shed_id for r in records},
                          date__in={r.date for r in records}, status=WorkflowDocument.POSTED))
            .values("flock_id", "shed_id", "date").order_by("flock_id", "shed_id", "date")
            .annotate(kg=Sum("quantity_kg")))
    return {(r["flock_id"], r["shed_id"], r["date"]): r["kg"] for r in rows}


def _or_dash(value):
    return "-" if value is None else value


def _temperature(record):
    given = [str(formats.number(t)) for t in (record.temp_min_c, record.temp_max_c) if t is not None]
    return " - ".join(given) or "-"


def register(user, records):
    """``(columns, cells for each record)``. The whole list is worked out in a few queries, however long it is."""
    from user.access import user_can
    with_feed = user_can(user, FEED_TAB, "view")
    columns = REGISTER_BEFORE_FEED + ([REGISTER_FEED] if with_feed else []) + REGISTER_EXTRAS
    if not records:
        return columns, []

    days, own = _birds(records), _own_birds(records)
    feed = _posted_feed(user, records) if with_feed else {}
    # as LayerFlock.age_weeks counts it, asked once for all the flocks
    placed = LayerFlock.first_arrivals([r.flock_id for r in records if not r.flock.hatch_date],
                                       [LayerBirdLedger.PLACEMENT, LayerBirdLedger.OPENING])
    rows = []
    for r in records:
        held = days.get((r.flock_id, r.shed_id), {})
        opening = sum(birds for day, birds in held.items() if day < r.date)
        that_day = held.get(r.date, 0)
        base = r.flock.hatch_date or placed.get(r.flock_id)
        cells = [r.record_no, f"{r.date:%d-%b-%Y}", r.flock.name, r.shed.name,
                 "-" if base is None else max((r.date - base).days, 0) // 7,
                 opening,
                 formats.signed(that_day - own.get((r.pk, r.flock_id, r.shed_id, r.date), 0)),
                 r.mortality, r.culls,
                 # until it is posted an entry has not come off the count, so there is no closing figure to give
                 opening + that_day if r.status == WorkflowDocument.POSTED else "-"]
        if with_feed:
            cells.append(_or_dash(feed.get((r.flock_id, r.shed_id, r.date))))
        cells += [_or_dash(r.water_litres), _temperature(r), _or_dash(r.humidity_pct)]
        rows.append(cells)
    return columns, rows


def of_record(user, record):
    """For a saved entry's page. Its cards already give the opening and closing birds as the shed stands; an
    entry still to be posted has not come off that count yet, so what it will leave is said here."""
    feed, notes = _feed(user, record)
    rows = _other_rows(record)
    changes = _changes(rows, record.date)
    items = [_age(record), ["Other bird changes this day", ", ".join(changes) or "none", False]]
    if record.status not in (WorkflowDocument.POSTED, WorkflowDocument.CANCELLED):
        closing = _after(record, rows, record.lost)[1]
        items.append(["Closing birds once posted", closing[1], closing[2]])
    if feed:
        items.append(feed)
    return {"title": _heading(record), "items": items, "notes": notes}


def _grams(kg, birds):
    """Grams per bird, as ``LayerFeedConsumption.grams_per_bird`` works it out."""
    return (kg * 1000 / birds).quantize(Decimal("0.1")) if birds else None


def _per_bird(value):
    return "-" if value is None else f"{formats.number(value)} g / bird"


def of_feed_form(user, form):
    """For the Feed Consumption form, after ``is_valid()``: ``None`` until the date, flock and shed are all
    sound. The kilograms and the feed add what depends on them."""
    data = form.cleaned_data
    if not all(data.get(name) for name in ("date", "flock", "shed")):
        return None
    record = form.instance
    day, flock, shed = data["date"], data["flock"], data["shed"]
    kg, item = data.get("quantity_kg"), data.get("item")
    birds = _total(LayerBirdLedger.objects.filter(flock=flock, shed=shed, date__lte=day))

    entries = list(scope(user, LayerFeedConsumption.objects.filter(flock=flock, shed=shed, date=day)
                         .exclude(status=WorkflowDocument.CANCELLED).exclude(pk=record.pk)).order_by("id"))
    posted = sum((e.quantity_kg for e in entries if e.status == WorkflowDocument.POSTED), Decimal("0"))
    waiting = sum(1 for e in entries if e.status != WorkflowDocument.POSTED)

    weeks = flock.age_weeks(day)
    line = line_for(standard_for(flock.breed, day), weeks)
    standard = line.feed_g_per_bird_day if line else None
    planned = LayerFeedSchedule.for_age(flock.breed, weeks) if weeks is not None else None

    items = [["Age", "not known" if weeks is None else f"{weeks} week{'' if weeks == 1 else 's'}", False],
             ["Birds in shed", formats.whole(birds), False],
             ["This entry", _per_bird(_grams(kg, birds)) if kg else "-", False]]
    notes = []
    if entries:
        shown = f"{formats.number(posted)} kg posted"
        if waiting:
            shown += f", {waiting} not posted"
        items.append(["Other feed this day", shown, False])
        notes = [{"text": f"Feed {e}: {formats.number(e.quantity_kg)} kg ({e.get_status_display()})",
                  "url": reverse("layer_feed_consumption_detail", args=[e.pk]), "problem": False} for e in entries]
    # the day against the standard: what is already posted plus what is being typed
    day_kg = posted + (kg or Decimal("0"))
    day_grams = _grams(day_kg, birds) if day_kg else None
    if posted:
        items.append(["Day with this entry", _per_bird(day_grams), False])
    items.append(["Breed standard", _per_bird(standard) if standard is not None else "not set", False])
    difference = variance_pct(day_grams, standard)
    if difference is not None:
        far = beyond_feed_tolerance(difference)
        items.append(["Day against standard", f"{difference:+}%", far])
        if far:
            notes.insert(0, {"text": f"The day's feed is more than {formats.number(FEED_TOLERANCE_PCT)}% "
                                     f"{'above' if difference > 0 else 'below'} the breed standard.",
                             "url": "", "problem": True})
    if planned is not None:
        name = planned.item.description or planned.item.item_code
        items.append(["Feeding schedule", f"{name}: {_per_bird(planned.grams_per_bird_day)}", False])
        if item is not None and item.pk != planned.item_id:
            notes.insert(0, {"text": f"The feeding schedule for this age is {name}, not the feed chosen.",
                             "url": "", "problem": False})

    if kg and not birds:
        notes.insert(0, {"text": "The flock has no birds in this shed on this date.", "url": "", "problem": True})
    if item is not None:
        store = shed.farm.feed_store
        if store is None:
            notes.insert(0, {"text": f"{shed.farm.name} has no feed store, so this entry cannot be posted.",
                             "url": "", "problem": True})
        else:
            held = stock.available_to(record, item.pk, store.pk, day)      # what posting will find
            short = bool(kg and kg > held)
            items.append(["In store", f"{formats.number(held)} kg at {store.name}", short])
            if short:
                notes.insert(0, {"text": f"Only {formats.number(held)} kg can be issued from {store.name} for this "
                                         f"date, so {formats.number(kg)} kg cannot be posted.",
                                 "url": "", "problem": True})
    return {"title": f"{flock.name} in {shed.name}, {shed.farm.name}", "items": items, "notes": notes}


def of_form(user, form):
    """For the entry form, after ``is_valid()``: ``None`` until the date, flock and shed are all sound."""
    data = form.cleaned_data
    if not all(data.get(name) for name in ("date", "flock", "shed")):
        return None
    record = form.instance
    rows = _other_rows(record)
    lost = (data.get("mortality") or 0) + (data.get("culls") or 0)
    removable, closing = _after(record, rows, lost)

    feed, feed_notes = _feed(user, record)
    notes = []
    if closing[2]:
        notes.append({"text": f"Only {formats.whole(removable)} birds can be taken off this shed for this date, "
                              f"so {formats.whole(lost)} dead and culled cannot be posted.",
                      "url": "", "problem": True})
    from user.access import user_can
    if user_can(user, DAILY_TAB, "view"):
        same = scope(user, LayerDailyRecord.objects
                     .filter(flock_id=record.flock_id, shed_id=record.shed_id, date=record.date)
                     .exclude(status=WorkflowDocument.CANCELLED)
                     .exclude(pk=record.pk)).first()
        if same is not None:
            notes.append({"text": f"{same} already covers this flock, shed and day "
                                  f"({same.get_status_display()}). Open it instead of adding another.",
                          "url": reverse("layer_daily_record_detail", args=[same.pk]), "problem": True})

    changes = _changes(rows, record.date)
    items = [_age(record),
             ["Opening birds", formats.whole(_total(rows.filter(date__lt=record.date))), False],
             ["Other bird changes this day", ", ".join(changes) or "none", False],
             closing]
    if feed:
        items.append(feed)
    return {"title": _heading(record), "items": items, "notes": notes + feed_notes}
