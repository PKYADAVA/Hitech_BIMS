"""Rearing figures: stage, mortality, feed, weight against standard, vaccination
due, transfer readiness and the egg-sale hold.

Everything here is read-only and derived from posted documents and the bird
ledger. Nothing is written, and nothing here ever changes a document - readiness
and due lists are advice for a person to act on.
"""
from datetime import date as _date
from datetime import timedelta
from decimal import Decimal

from django.db.models import Sum

from layer.models import (LayerBirdLedger, LayerBirdTransfer, LayerFeedConsumption, LayerFlock, LayerHealthEvent,
                          LayerVaccinationSchedule, LayerWeightRecord, WorkflowDocument)
from layer.services.standards import line_for, standard_for, variance_pct

DEFAULT_BROODING_WEEKS = 6
DEFAULT_LAYING_WEEK = 18
# Days past due before a vaccination is called overdue rather than due.
VACCINATION_GRACE_DAYS = 3
UPCOMING_DAYS = 7


def stage(flock, as_of=None):
    """Brooding, Growing or Laying by age, per the standard in force."""
    as_of = as_of or _date.today()
    weeks = flock.age_weeks(as_of)
    if weeks is None:
        return None
    std = standard_for(flock.breed, as_of)
    brooding = std.brooding_weeks if std else DEFAULT_BROODING_WEEKS
    laying = std.laying_start_week if std else DEFAULT_LAYING_WEEK
    if weeks < brooding:
        return "Brooding"
    return "Growing" if weeks < laying else "Laying"


def _lost(flock, movement, as_of):
    total = (flock.ledger.filter(movement_type=movement, date__lte=as_of)
             .aggregate(t=Sum("quantity"))["t"] or 0)
    return -total


def transit_moves():
    """Posted moves between farms on which birds died on the way. Those deaths are on no daily record, so
    every figure of a day's deaths adds them. They are counted where the bird ledger books them: against
    the receiving farm and shed."""
    return LayerBirdTransfer.objects.filter(status=WorkflowDocument.POSTED, dead_in_transit__gt=0)


#: What brings birds into a shed. The sign tells an arrival from a departure, and a reversal flips it.
ARRIVALS = (LayerBirdLedger.PLACEMENT, LayerBirdLedger.OPENING, LayerBirdLedger.TRANSFER, LayerBirdLedger.FLOCK_MOVE)


def period_loss_base(records):
    """The birds a period's overall loss is measured against: for every flock and shed with a daily record in
    ``records``, the birds there before its first record, plus the birds that arrived from that day to its
    last record. The owner chose this on 2026-12-02 over birds housed, because a period late in a flock's
    life would otherwise be measured against birds that were gone long before it began."""
    spans = {}
    for r in records:
        first = spans.setdefault((r.flock_id, r.shed_id), [r.date, r.date, r.opening_birds])
        if r.date < first[0]:
            first[0], first[2] = r.date, r.opening_birds
        first[1] = max(first[1], r.date)
    base = 0
    for (flock_id, shed_id), (start, end, opening) in spans.items():
        rows = LayerBirdLedger.objects.filter(flock_id=flock_id, shed_id=shed_id, movement_type__in=ARRIVALS,
                                              date__gte=start, date__lte=end)
        arrived = sum(q for q, reversal in rows.values_list("quantity", "is_reversal")
                      if (q > 0) != reversal)                      # an arrival, or the undoing of one
        base += opening + arrived
    return base


def mortality_totals(flock, as_of=None):
    """Cumulative dead and culled birds, and mortality as a share of birds housed."""
    as_of = as_of or _date.today()
    housed = flock.birds_housed()
    in_transit = _lost(flock, LayerBirdLedger.TRANSIT, as_of)          # died on the way between farms
    dead = _lost(flock, LayerBirdLedger.MORTALITY, as_of) + in_transit
    culled = _lost(flock, LayerBirdLedger.CULLING, as_of)
    pct = (Decimal(dead) * 100 / housed).quantize(Decimal("0.01")) if housed else None
    return {"mortality": dead, "culls": culled, "housed": housed, "mortality_pct": pct,
            "in_transit": in_transit}


def feed_kg(flock, start=None, end=None):
    qs = LayerFeedConsumption.objects.filter(flock=flock, status=WorkflowDocument.POSTED)
    if start:
        qs = qs.filter(date__gte=start)
    if end:
        qs = qs.filter(date__lte=end)
    return qs.aggregate(t=Sum("quantity_kg"))["t"] or Decimal("0")


def feed_g_per_bird_day(flock, as_of=None, days=7):
    """Average grams of feed per live bird per day over the last ``days`` days.

    Divides by the days that actually had feed recorded, not by ``days``: a farm
    that has not entered today yet has not eaten nothing today, and averaging in
    a blank day would understate the flock. None when no feed was recorded in the
    window or there are no birds to divide by.
    """
    as_of = as_of or _date.today()
    start = as_of - timedelta(days=days - 1)
    docs = LayerFeedConsumption.objects.filter(flock=flock, status=WorkflowDocument.POSTED,
                                               date__gte=start, date__lte=as_of)
    kg = docs.aggregate(t=Sum("quantity_kg"))["t"]
    recorded_days = docs.values("date").distinct().count()
    live = flock.live_birds(as_of)
    if not kg or not live or not recorded_days:
        return None
    return (kg * 1000 / live / recorded_days).quantize(Decimal("0.1"))


def latest_weight(flock, as_of=None):
    as_of = as_of or _date.today()
    return (LayerWeightRecord.objects.filter(flock=flock, status=WorkflowDocument.POSTED, date__lte=as_of)
            .order_by("-date", "-id").first())


def weight_vs_standard(record):
    """(standard line, variance %) for a weight record, using the standard that
    applied on its date and the flock's age on it."""
    std = standard_for(record.flock.breed, record.date)
    line = line_for(std, record.flock.age_weeks(record.date))
    target = line.body_weight_g if line else None
    return line, variance_pct(record.avg_weight_g, target)


def vaccinations_due(flock, as_of=None):
    """Scheduled vaccinations not yet given, as dicts ordered by due date.

    ``status`` is overdue (past its grace), due (on or just past its day) or
    upcoming (within the next week). Schedules that fell before the flock was
    housed are not its to catch up on.
    """
    as_of = as_of or _date.today()
    base = flock.age_base_date()
    age = flock.age_days(as_of)
    if base is None or age is None:
        return []
    first = flock.first_arrivals([flock.pk]).get(flock.pk)
    housed_age = (first - base).days if first else 0
    done = set(LayerHealthEvent.objects.filter(
        flock=flock, status=WorkflowDocument.POSTED, schedule__isnull=False, date__lte=as_of
    ).values_list("schedule_id", flat=True))
    rows = []
    schedules = LayerVaccinationSchedule.objects.filter(is_active=True).select_related("item", "breed")
    for sched in schedules:
        if sched.breed_id and sched.breed_id != flock.breed_id:
            continue
        if sched.pk in done or sched.age_days < housed_age or sched.age_days > age + UPCOMING_DAYS:
            continue
        due = base + timedelta(days=sched.age_days)
        late = (as_of - due).days
        status = "upcoming" if late < 0 else ("overdue" if late > VACCINATION_GRACE_DAYS else "due")
        rows.append({"schedule": sched, "due_date": due, "days_late": max(late, 0), "status": status})
    return sorted(rows, key=lambda r: (r["due_date"], r["schedule"].name))


def _withdrawal_events(flock_id, upto, by_then, seen=frozenset()):
    """Medicines with a withdrawal that bear on a flock's eggs: its own, and those of any flock whose birds
    joined it, given to that flock on or before the day they moved - through any chain of moves. Birds carry
    their withdrawal with them."""
    events = LayerHealthEvent.objects.filter(flock_id=flock_id, status=WorkflowDocument.POSTED,
                                             withdrawal_days__gt=0)
    if upto is not None:
        events = events.filter(date__lte=upto)
    yield from events
    moves = LayerBirdTransfer.objects.filter(to_flock_id=flock_id, status=WorkflowDocument.POSTED)
    if by_then and upto is not None:
        moves = moves.filter(date__lte=upto)
    for move in moves:
        if move.pk not in seen:
            before = move.date if upto is None else min(move.date, upto)
            yield from _withdrawal_events(move.flock_id, before, by_then, seen | {move.pk})


def egg_sale_blocked_until(flock, as_of=None, given_by_then=False, besides=None):
    """The last day of any medication withdrawal still running, else None.
    Eggs from a flock must not be sold until this date has passed.

    ``given_by_then`` is for looking back at a day: medicine given after it is left out. The sale hold does
    not ask for that, so it stays as strict as before. ``besides``: a health event to leave out, the one being
    typed or corrected."""
    as_of = as_of or _date.today()
    latest = None
    for ev in _withdrawal_events(flock.pk, as_of if given_by_then else None, given_by_then):
        if besides is not None and ev.pk == besides:
            continue
        end = ev.withdrawal_until
        if end and end >= as_of and (latest is None or end > latest):
            latest = end
    return latest


def readiness(flock, as_of=None):
    """Is the flock ready to move to a layer house? Advice only: each check says
    what it found, and nothing is changed by the answer."""
    as_of = as_of or _date.today()
    std = standard_for(flock.breed, as_of)
    if std is None:
        return {"ready": False, "checks": [{
            "label": "Production standard", "ok": False,
            "detail": f"No production standard is in force for {flock.breed.name}."}]}
    checks = []
    weeks = flock.age_weeks(as_of)
    checks.append({
        "label": "Age", "ok": weeks is not None and weeks >= std.transfer_age_weeks,
        "detail": (f"{weeks} weeks old; ready from {std.transfer_age_weeks}." if weeks is not None
                   else "Age unknown: add a hatch date or a placement.")})

    rec = latest_weight(flock, as_of)
    if rec is None:
        checks.append({"label": "Body weight", "ok": False, "detail": "No weight record yet."})
        checks.append({"label": "Uniformity", "ok": False, "detail": "No weight record yet."})
    else:
        line, var = weight_vs_standard(rec)
        if var is None:
            checks.append({"label": "Body weight", "ok": False,
                           "detail": f"{rec.avg_weight_g} g on {rec.date:%d-%b-%Y}; the standard has no weight for that age."})
        else:
            ok = var >= -std.weight_tolerance_pct
            checks.append({"label": "Body weight", "ok": ok,
                           "detail": f"{rec.avg_weight_g} g on {rec.date:%d-%b-%Y} is {var:+}% against "
                                     f"{line.body_weight_g} g (tolerance -{std.weight_tolerance_pct}%)."})
        if rec.uniformity_pct is None:
            checks.append({"label": "Uniformity", "ok": False,
                           "detail": f"Uniformity was not recorded on {rec.date:%d-%b-%Y}."})
        else:
            checks.append({"label": "Uniformity", "ok": rec.uniformity_pct >= std.min_uniformity_pct,
                           "detail": f"{rec.uniformity_pct}% on {rec.date:%d-%b-%Y}; needs {std.min_uniformity_pct}%."})

    overdue = [r for r in vaccinations_due(flock, as_of) if r["status"] == "overdue"]
    checks.append({"label": "Vaccinations", "ok": not overdue,
                   "detail": ("Up to date." if not overdue else
                              "Overdue: " + ", ".join(r["schedule"].name for r in overdue) + ".")})
    return {"ready": all(c["ok"] for c in checks), "checks": checks, "standard": std}


def summary(flock, as_of=None):
    """Everything the flock page shows about rearing, in one place."""
    as_of = as_of or _date.today()
    std = standard_for(flock.breed, as_of)
    weeks = flock.age_weeks(as_of)
    line = line_for(std, weeks)
    feed_now = feed_g_per_bird_day(flock, as_of)
    rec = latest_weight(flock, as_of)
    w_line, w_var = weight_vs_standard(rec) if rec else (None, None)
    totals = mortality_totals(flock, as_of)
    return {
        "stage": stage(flock, as_of), "age_weeks": weeks, "standard": std, "standard_line": line,
        "mortality": totals,
        "mortality_vs_standard": variance_pct(totals["mortality_pct"], line.cum_mortality_pct) if line else None,
        "feed_kg_total": feed_kg(flock), "feed_g_per_bird_day": feed_now,
        "feed_vs_standard": variance_pct(feed_now, line.feed_g_per_bird_day) if line else None,
        "weight": rec, "weight_line": w_line, "weight_variance": w_var,
        "vaccinations": vaccinations_due(flock, as_of),
        "egg_sale_blocked_until": egg_sale_blocked_until(flock, as_of),
        "readiness": readiness(flock, as_of),
    }
