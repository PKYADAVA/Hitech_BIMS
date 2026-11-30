"""What a Daily Record needs to show about one flock's day in one shed: the flock's age, the birds before and
after, anything else that changed the count that day, and the feed already recorded (so that it is not entered
a second time).

Read-only: nothing here saves. The bird figures are sums of the bird ledger, with the entry's own rows left out:
a posted entry being corrected is then counted as posting will count it, after its old rows are reversed.
"""
from collections import defaultdict

from django.contrib.contenttypes.models import ContentType
from django.db.models import Sum
from django.urls import reverse

from layer import formats
from layer.models import LayerBirdLedger, LayerDailyRecord, LayerFeedConsumption, LayerFlock, WorkflowDocument
from layer.scoping import scope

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
