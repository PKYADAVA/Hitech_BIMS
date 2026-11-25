"""Looking up the production standard that applied to a breed on a date.

Benchmarks are versioned data. A version is in force from its effective date (or,
failing that, the day it was activated, or created) until a later one takes over,
so a report for last March reads last March's numbers, not today's.
"""
from datetime import date as _date
from decimal import Decimal

from layer.models import LayerProductionStandard

# How far back a standard may reach for a week it has no row for.
MAX_WEEK_GAP = 3


def _in_force_from(std):
    if std.effective_from:
        return std.effective_from
    if std.activated_at:
        return std.activated_at.date()
    return std.created_at.date()


def standard_for(breed, as_of=None):
    """The non-draft standard of ``breed`` in force on ``as_of`` (default: today),
    or None when none had started by then."""
    as_of = as_of or _date.today()
    candidates = [s for s in LayerProductionStandard.objects.filter(breed=breed)
                  .exclude(status=LayerProductionStandard.DRAFT) if _in_force_from(s) <= as_of]
    if not candidates:
        return None
    return max(candidates, key=lambda s: (_in_force_from(s), s.version))


def line_for(standard, age_weeks):
    """The standard's row for ``age_weeks``, or the nearest earlier one within
    ``MAX_WEEK_GAP`` weeks. None when there is nothing close enough."""
    if standard is None or age_weeks is None:
        return None
    lines = list(standard.lines.all())
    exact = [l for l in lines if l.age_weeks == age_weeks]
    if exact:
        return exact[0]
    earlier = [l for l in lines if age_weeks - MAX_WEEK_GAP <= l.age_weeks < age_weeks]
    return max(earlier, key=lambda l: l.age_weeks) if earlier else None


def variance_pct(actual, target):
    """How far ``actual`` is from ``target``, in percent of target; None when it
    cannot be said."""
    if actual is None or not target:
        return None
    return ((Decimal(actual) - Decimal(target)) * 100 / Decimal(target)).quantize(Decimal("0.1"))
