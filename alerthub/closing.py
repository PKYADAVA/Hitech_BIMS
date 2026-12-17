"""Alerts that close by themselves once the problem has gone.

Detectors only ever say what is wrong *now*. So for an alert about a situation
("stock is low", "a voucher is still in Draft"), an open one whose subject a
scan no longer reports has been solved, and the scan marks it Resolved.

That reading is only true for some rules, and only they are listed here. An
alert about something that *happened* — a death spike on a day, a duplicate
invoice, a failed login, a poor hatch — stays until a person closes it.

A detector that could not judge says so (:func:`cannot_judge`, or :func:`hold`
for one subject), so that "I did not look" is never read as "it is fine".
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar

from django.utils import timezone

from .constants import AlertStatus, OPEN_STATUSES
from .models import AlertAction, Notification, NotificationRecipient

CLOSES_ITSELF = frozenset({
    "inventory.low_stock", "health.medicine_stock_low", "inventory.negative_stock",
    "inventory.item_not_priced", "inventory.item_expired", "inventory.item_near_expiry",
    "health.medicine_expired", "health.medicine_expiring",
    "feed.low_feed_stock", "feed.stock_coverage_days",
    "sales.credit_limit_exceeded", "sales.overdue_customer", "sales.payment_pending",
    "finance.receivable_overdue", "finance.payment_due", "finance.journal_approval_pending",
    "hr.leave_approval_pending",
    "production.bird_age", "production.harvest_due", "production.placement_pending",
    "production.dispatch_pending", "production.daily_entry_missing",
    "production.batch_not_started",
    "hatchery.egg_setting_due", "hatchery.transfer_due", "hatchery.hatching_due",
    "system.storage_low", "system.backup_failed",
})

#: Rules whose key ends in the day, so a continuing problem is raised afresh.
#: Yesterday's untouched one is replaced by today's; one somebody has taken up
#: stays with them until the problem itself has gone.
DATED = frozenset({
    "production.daily_entry_missing", "production.batch_not_started", "system.backup_failed",
})

NOTE = "Closed by itself: the check no longer finds this problem."
#: The rule was narrowed since, so nothing is known about the problem itself.
NOTE_NOT_WATCHED = "Closed by itself: the rule no longer covers this branch or place."


class Run:
    """What one detector reported during one scan of one rule."""

    def __init__(self):
        self.keys = set()
        self.unsure = False
        self.started = timezone.now()


_run: ContextVar = ContextVar("alerthub_run", default=None)


@contextmanager
def watching():
    run = Run()
    token = _run.set(run)
    try:
        yield run
    finally:
        _run.reset(token)


def hold(dedupe_key) -> None:
    """This subject is still a problem, or cannot be told: leave its alert open."""
    run = _run.get()
    if run is not None and dedupe_key:
        run.keys.add(str(dedupe_key)[:255])


def cannot_judge() -> None:
    """The detector could not look at all this time: close nothing."""
    run = _run.get()
    if run is not None:
        run.unsure = True


def open_alerts(rule):
    return Notification.objects.filter(rule=rule, status__in=OPEN_STATUSES).exclude(dedupe_key="")


def _not_watched(rule, ids) -> set:
    """Those of these alerts that are about a place the rule no longer covers."""
    from .scoping import rule_applies_to

    return {
        n.pk for n in Notification.objects.filter(pk__in=ids).select_related("farm")
        if not rule_applies_to(rule, branch=n.branch_id, farm=n.farm,
                               warehouse=n.warehouse_id, org_centre=n.org_centre_id)
    }


def close_solved(rule, run: Run) -> int:
    """Resolve this rule's open alerts that the run no longer reports."""
    if rule.rule_key not in CLOSES_ITSELF or run.unsure:
        return 0

    subjects = {key.rsplit(":", 1)[0] for key in run.keys}
    gone = []
    # Only alerts older than the run: one raised meanwhile was not looked for.
    for pk, key, status in (open_alerts(rule).filter(created_at__lt=run.started)
                            .values_list("pk", "dedupe_key", "status")):
        if key in run.keys:
            continue
        if (rule.rule_key in DATED and status != AlertStatus.OPEN
                and key.rsplit(":", 1)[0] in subjects):
            continue
        gone.append((pk, status))
    if not gone:
        return 0

    now = timezone.now()
    ids = [pk for pk, _status in gone]
    unwatched = _not_watched(rule, ids)
    AlertAction.objects.bulk_create([
        AlertAction(notification_id=pk, action=AlertAction.RESOLVED,
                    note=NOTE_NOT_WATCHED if pk in unwatched else NOTE,
                    from_status=status, to_status=AlertStatus.RESOLVED)
        for pk, status in gone
    ])
    # update() on purpose: nothing a person did, so nothing for the audit trail.
    Notification.objects.filter(pk__in=ids).update(
        status=AlertStatus.RESOLVED, status_changed_at=now, status_changed_by=None)
    # Nothing left to do about it, so it stops counting and ages off the bell.
    NotificationRecipient.objects.filter(notification_id__in=ids, is_read=False).update(
        is_read=True, read_at=now)
    return len(ids)
