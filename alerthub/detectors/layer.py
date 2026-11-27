"""Layer farming detectors - mortality, hen-day against the standard, and feed against the standard.

Layer has its own unit and farm masters, which are not the broiler branch and farm the alert
scope columns point at, so these alerts carry none. The rule's groups decide who is told; a user
whose Layer access (units, farms or sheds) does not reach the flock is dropped from the audience
here, so an alert about a flock they cannot open never reaches them.

Every figure is read from posted documents through the same services the Layer reports use, so an
alert and the report it links to cannot disagree.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.db.models import Sum
from django.urls import NoReverseMatch, reverse
from django.utils import timezone

from alerthub.constants import compare
from alerthub.engine import raise_alert

from . import detector

#: Documents are often keyed a day late, so a scan reads the last couple of days, not just today.
LOOKBACK_DAYS = 2


def _may_see(flock_id):
    """A user filter: only those whose Layer access reaches this flock."""
    from layer.models import LayerFlock
    from layer.scoping import scope

    def check(user):
        return scope(user, LayerFlock.objects.filter(pk=flock_id)).exists()

    return check


def _flock_url(flock):
    try:
        return reverse("layer_flock_detail", args=[flock.pk])
    except NoReverseMatch:
        return ""


def _common(flock):
    return dict(
        object_label="layer.LayerFlock", object_id=flock.pk, object_display=flock.name,
        action_url=_flock_url(flock), user_filter=_may_see(flock.pk),
    )


@detector("layer.high_mortality")
def high_mortality(rule):
    """One day's deaths, those on the way between farms included, as a share of the birds the flock had that
    morning."""
    from layer.models import LayerDailyRecord, LayerFlock, WorkflowDocument
    from layer.services import rearing

    today = timezone.localdate()
    window = {"date__gte": today - timedelta(days=LOOKBACK_DAYS), "date__lte": today}
    deaths, on_the_way = {}, {}                               # both keyed by (flock id, day)
    for row in (LayerDailyRecord.objects.filter(status=WorkflowDocument.POSTED, mortality__gt=0, **window)
                .values("flock", "date").annotate(dead=Sum("mortality"))):
        deaths[row["flock"], row["date"]] = row["dead"]
    for row in (rearing.transit_moves().filter(**window)
                .values("flock", "date").annotate(dead=Sum("dead_in_transit"))):
        key = row["flock"], row["date"]
        on_the_way[key] = row["dead"]
        deaths[key] = deaths.get(key, 0) + row["dead"]
    for (flock_id, day), dead in sorted(deaths.items(), key=lambda item: (item[0][1], item[0][0])):
        flock = LayerFlock.objects.select_related("farm").get(pk=flock_id)
        alive = flock.live_birds(as_of=day - timedelta(days=1))
        if alive <= 0:
            continue
        share = (Decimal(dead) * 100 / Decimal(alive)).quantize(Decimal("0.001"))
        if not compare(share, rule.operator, rule.threshold):
            continue
        road = on_the_way.get((flock_id, day), 0)
        part = f", {road} of them on the way between farms" if road else ""
        raise_alert(
            rule, title="Layer: High Mortality",
            message=(f"{dead} bird(s) died on {day:%d %b %Y} in {flock.name} ({flock.farm_label()}){part}: "
                     f"{share}% of the {alive:,} alive that morning (limit {rule.threshold}%)."),
            dedupe_key=f"{rule.pk}:layer_mortality:{flock.pk}:{day}",
            measured_value=share, threshold_value=rule.threshold,
            metadata={"deaths": dead, "on_the_way": road, "alive": alive, "date": str(day)},
            **_common(flock))


@detector("layer.low_hen_day")
def low_hen_day(rule):
    """The day's hen-day against the breed standard for the flock's age, in percentage points."""
    from layer.models import LayerEggCollection, LayerFlock, WorkflowDocument
    from layer.services import eggs
    from layer.services.standards import line_for, standard_for

    today = timezone.localdate()
    days = (LayerEggCollection.objects
            .filter(status=WorkflowDocument.POSTED, date__gte=today - timedelta(days=LOOKBACK_DAYS), date__lte=today)
            .values_list("flock", "date").distinct())
    for flock_id, day in days:
        flock = LayerFlock.objects.select_related("farm", "breed").get(pk=flock_id)
        actual = eggs.hen_day_pct(flock, day)
        line = line_for(standard_for(flock.breed, day), flock.age_weeks(day))
        if actual is None or line is None or line.hen_day_pct is None:
            continue                                   # nothing to compare against: say nothing
        gap = (Decimal(line.hen_day_pct) - Decimal(actual)).quantize(Decimal("0.01"))
        if not compare(gap, rule.operator, rule.threshold):
            continue
        raise_alert(
            rule, title="Layer: Hen-Day Below Standard",
            message=(f"{flock.name} ({flock.farm_label()}) laid at {actual}% hen-day on {day:%d %b %Y}, "
                     f"{gap} points under the standard's {line.hen_day_pct}% for week {flock.age_weeks(day)} "
                     f"(limit {rule.threshold} points)."),
            dedupe_key=f"{rule.pk}:layer_hen_day:{flock.pk}:{day}",
            measured_value=gap, threshold_value=rule.threshold,
            metadata={"hen_day": str(actual), "standard": str(line.hen_day_pct), "date": str(day)},
            **_common(flock))


@detector("layer.feed_off_standard")
def feed_off_standard(rule):
    """The last week's feed per bird against the standard's, above or below."""
    from layer.models import LayerFlock
    from layer.services import rearing
    from layer.services.standards import line_for, standard_for, variance_pct

    today = timezone.localdate()
    year, week, _ = today.isocalendar()
    for flock in LayerFlock.objects.filter(status=LayerFlock.ACTIVE).select_related("farm", "breed"):
        actual = rearing.feed_g_per_bird_day(flock, as_of=today)
        line = line_for(standard_for(flock.breed, today), flock.age_weeks(today))
        if actual is None or line is None or not line.feed_g_per_bird_day:
            continue
        off = variance_pct(actual, line.feed_g_per_bird_day)
        if off is None or not compare(abs(off), rule.operator, rule.threshold):
            continue
        raise_alert(
            rule, title="Layer: Feed Off Standard",
            message=(f"{flock.name} ({flock.farm_label()}) ate {actual} g per bird per day over the last week, "
                     f"{abs(off)}% {'above' if off > 0 else 'below'} the standard's {line.feed_g_per_bird_day} g "
                     f"(limit {rule.threshold}%)."),
            dedupe_key=f"{rule.pk}:layer_feed:{flock.pk}:{year}-{week}",
            measured_value=abs(off), threshold_value=rule.threshold,
            metadata={"actual_g": str(actual), "standard_g": str(line.feed_g_per_bird_day), "direction": "above" if off > 0 else "below"},
            **_common(flock))
