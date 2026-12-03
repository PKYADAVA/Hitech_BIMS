"""Looking up the production standard that applied to a breed on a date.

Benchmarks are versioned data. A version is in force from its effective date (or,
failing that, the day it was activated, or created) until a later one takes over,
so a report for last March reads last March's numbers, not today's.
"""
from datetime import date as _date
from decimal import Decimal

from django.core.exceptions import PermissionDenied
from django.db import transaction

from layer import workflow
from layer.models import STANDARD_DOC, LayerDocumentLog, LayerProductionStandard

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


class StandardsInForce:
    """``standard_for`` for many breeds and days, reading each breed's standards from the database once.

    ``on(breed, day)`` gives what ``standard_for(breed, day)`` gives. A report that goes through hundreds of days
    asks for the same few standards again and again; this asks once per breed."""

    def __init__(self):
        self._by_breed = {}

    def on(self, breed, day):
        key = breed.pk if breed is not None else None
        if key not in self._by_breed:
            self._by_breed[key] = [(_in_force_from(s), s) for s in LayerProductionStandard.objects
                                   .filter(breed=breed).exclude(status=LayerProductionStandard.DRAFT)]
        day = day or _date.today()
        candidates = [(start, s) for start, s in self._by_breed[key] if start <= day]
        if not candidates:
            return None
        return max(candidates, key=lambda pair: (pair[0], pair[1].version))[1]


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


# How far a day's (or week's) feed may be from the standard or the plan before it is pointed out. The owner took
# 10% on 2026-12-02. Weights have their own tolerance, kept on each standard.
FEED_TOLERANCE_PCT = Decimal("10")


def beyond_feed_tolerance(difference):
    """True when a feed difference (percent, as ``variance_pct`` gives it) is past the tolerance either way."""
    return difference is not None and abs(difference) > FEED_TOLERANCE_PCT


def variance_pct(actual, target):
    """How far ``actual`` is from ``target``, in percent of target; None when it
    cannot be said."""
    if actual is None or not target:
        return None
    return ((Decimal(actual) - Decimal(target)) * 100 / Decimal(target)).quantize(Decimal("0.1"))


# ----------------------------------------------------------------------------
# changing or deleting a standard that is in use
#
# A draft is edited freely by whoever has the tab's rights. An Active or Retired version is what reports
# and alerts compare past dates against, so changing it needs a second right of its own (closed by default,
# like "Edit posted"), a reason, and a log entry that keeps what the version said before.
# ----------------------------------------------------------------------------
_HEADER = [("name", "Source"), ("effective_from", "Effective from"), ("brooding_weeks", "Brooding weeks"),
           ("laying_start_week", "Laying from week"), ("transfer_age_weeks", "Transfer age (weeks)"),
           ("min_uniformity_pct", "Minimum uniformity %"), ("weight_tolerance_pct", "Weight tolerance %"),
           ("remarks", "Remarks")]
_COLUMNS = ["age_weeks", "hen_day_pct", "hen_housed_eggs", "egg_weight_g", "body_weight_g", "feed_g_per_bird_day",
            "cum_mortality_pct", "lighting_hours"]


def may_change_in_use(user, action):
    """Whether ``user`` may ``"edit"`` or ``"delete"`` a standard that is in use (the tab right is checked as well,
    by the page or the API)."""
    return workflow.can(user, STANDARD_DOC, action)


def _text(value):
    if value in (None, ""):
        return "-"
    return format(value.normalize(), "f") if isinstance(value, Decimal) else str(value)


def snapshot(std):
    """Everything a version says, as text: what the change log keeps."""
    head = "; ".join(f"{label}: {_text(getattr(std, field))}" for field, label in _HEADER)
    rows = "\n".join(",".join(_text(getattr(line, c)) for c in _COLUMNS) for line in std.lines.all())
    return f"{head}\nRows ({', '.join(_COLUMNS)}):\n{rows or '-'}"


def in_use_warnings(std, action):
    """What changing or deleting this version will do, for the person about to do it."""
    if action == "edit":
        return [f"This version is {std.get_status_display().lower()}. Reports and alerts compare each date with the "
                "standard in force then, so after this change they use the new figures for past dates too.",
                "The previous figures are kept in the change history. To leave past results as they are, use "
                "New version instead."]
    others = [s for s in LayerProductionStandard.objects.filter(breed=std.breed).exclude(pk=std.pk)
              .exclude(status=LayerProductionStandard.DRAFT)]
    out = ["Reports and alerts will no longer have this version to compare against."]
    if std.status == LayerProductionStandard.ACTIVE:
        out.append("No other version is switched back to Active.")
    if others:
        names = ", ".join(f"v{s.version} ({s.get_status_display().lower()})" for s in sorted(others, key=lambda s: s.version))
        out.append(f"Dates it covered will be compared with another version where one had started by then: {names}.")
    else:
        out.append(f"{std.breed.name} has no other version, so its comparisons and its hen-day and feed alerts will stop.")
    out.append("What it said is kept in the change history.")
    return out


def _log(std, action, reason, user, detail, status_before):
    LayerDocumentLog.objects.create(doc_type=STANDARD_DOC, doc_id=std.pk, doc_no=str(std)[:40], action=action,
                                    status_before=status_before, reason=reason, detail=detail, user=user)


def change_in_use(pk, user, reason, save):
    """Apply ``save()`` to the in-use standard ``pk`` as one logged change. Returns False if nothing changed.
    All or nothing: if ``save`` raises, the version is as it was and nothing is logged."""
    if not may_change_in_use(user, "edit"):
        raise PermissionDenied("You do not have the right to edit a production standard that is in use.")
    reason = workflow._clean_reason(reason, "this change")
    with transaction.atomic():
        std = LayerProductionStandard.objects.select_for_update().get(pk=pk)
        before, status = snapshot(std), std.status
        save()
        after_row = LayerProductionStandard.objects.get(pk=pk)
        after = snapshot(after_row)
        if after == before:
            return False
        _log(after_row, LayerDocumentLog.EDITED, reason, user, f"BEFORE\n{before}\n\nAFTER\n{after}", status)
    return True


def remove_in_use(pk, user, reason):
    """Delete the in-use standard ``pk``, keeping what it said in the log."""
    if not may_change_in_use(user, "delete"):
        raise PermissionDenied("You do not have the right to delete a production standard that is in use.")
    reason = workflow._clean_reason(reason, "this deletion")
    with transaction.atomic():
        std = LayerProductionStandard.objects.select_for_update().get(pk=pk)
        _log(std, LayerDocumentLog.DELETED, reason, user, snapshot(std), std.status)
        std.delete()


def change_history(pk=None, limit=30):
    qs = LayerDocumentLog.objects.filter(doc_type=STANDARD_DOC).select_related("user")
    return list(qs.filter(doc_id=pk)[:limit] if pk else qs[:limit])
