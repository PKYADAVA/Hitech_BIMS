"""Closing a Punch In that was never punched out, when Tracking Settings says to.

Off by default. When on, a spell still running ``auto_punch_out_after_hours``
after it began (or after the person last said they were still working) is
closed at either the person's shift end or that many hours after the Punch In.

Before it is closed the person is told, ``auto_punch_out_warn_minutes`` ahead,
and can answer "still working", which starts the hours again. The record says
when a day was closed this way, so HR can tell a time the person gave from one
that was filled in, and can still correct it in GPS Attendance.

Run from the same outside clock as the alert scan (alerthub.trigger) and by
the ``auto_punch_out`` command. Nothing here guesses a location: the closing
punch has none.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from django.utils import timezone

from tracking.dtos import AttendanceEvent
from tracking.models import EmployeeGpsAttendance, TrackingSettings
from tracking.services.attendance_service import AttendanceIntegrationService

logger = logging.getLogger(__name__)

REMARK = "Auto Punch Out: no Punch Out was made"
PUSH_TITLE = "Still working?"


def spell_start(record):
    """When the running spell began, or when the person last confirmed they were working."""
    start = record.intervals()[-1][0]
    if record.still_working_at and record.still_working_at > start:
        return record.still_working_at
    return start


def due_at(record, rules):
    return spell_start(record) + timedelta(hours=rules.auto_punch_out_after_hours)


def warned(record):
    """Was the person told about this stretch of the day (not an earlier one)?"""
    return bool(record.auto_close_warned_at and record.auto_close_warned_at >= spell_start(record))


def closes_at(record, rules):
    """When the day will be closed, once the person has been told; else None."""
    if not warned(record):
        return None
    return max(due_at(record, rules),
               record.auto_close_warned_at + timedelta(minutes=rules.auto_punch_out_warn_minutes))


def closing_time(record, rules, now):
    """The Punch Out time written on the closed day; never later than ``now``."""
    start = record.intervals()[-1][0]
    chosen = spell_start(record) + timedelta(hours=rules.auto_punch_out_after_hours)
    if rules.auto_punch_out_time == TrackingSettings.AUTO_AT_SHIFT_END and not record.still_working_at:
        shift = getattr(record.employee, "shift", None)
        end, begin = getattr(shift, "end_time", None), getattr(shift, "start_time", None)
        if end:
            at = timezone.make_aware(datetime.combine(timezone.localtime(start).date(), end))
            # A shift that ends before it starts ends the next morning.
            if (begin and end <= begin) or at <= start:
                at += timedelta(days=1)
            if start < at <= chosen:
                chosen = at
    return min(chosen, now)


def _tell(record, at):
    """Push "your day will be closed at …" to the person's phones. Never raises."""
    from notification.models import DeviceToken
    from notification.push import send_push

    user = getattr(record.employee, "user", None)
    if user is None:
        return False
    try:
        tokens = list(DeviceToken.objects.filter(user=user).values_list("token", flat=True))
        body = (f"Your day is still open and will be closed automatically at "
                f"{timezone.localtime(at):%I:%M %p}. Open Hitech BIMS and tap Still working "
                f"if you are on duty.")
        return bool(send_push(tokens, PUSH_TITLE, body, data={"type": "still_working"}).get("sent"))
    except Exception:  # noqa: BLE001 — telling is best effort; the rule does not depend on it
        logger.exception("auto punch out warning failed for attendance %s", record.pk)
        return False


def still_working(record, now=None):
    """The person says they are still working: the hours start again from now."""
    record.still_working_at = now or timezone.now()
    record.auto_close_warned_at = None
    record.save(update_fields=["still_working_at", "auto_close_warned_at"])
    return record


def close_forgotten(now=None) -> int:
    """Warn, then close, every spell that has run past the limit. Returns how many were closed."""
    rules = TrackingSettings.get_solo()
    if not rules.auto_punch_out_enabled:
        return 0
    now = now or timezone.now()
    limit = timedelta(hours=rules.auto_punch_out_after_hours)
    warn = timedelta(minutes=rules.auto_punch_out_warn_minutes)
    # Whatever the day, a spell can only be this old if its Punch In is; a week is the furthest back.
    records = (EmployeeGpsAttendance.objects
               .filter(check_in_at__isnull=False, check_out_at__isnull=True,
                       check_in_at__lte=now - limit + warn, check_in_at__gte=now - timedelta(days=8))
               .select_related("employee", "employee__shift", "employee__user")
               .prefetch_related("breaks"))
    service, closed = AttendanceIntegrationService(), 0
    for record in records:
        due = due_at(record, rules)
        if now < due - warn:
            continue  # punched in again, or confirmed they are working; not near yet
        try:
            if rules.auto_punch_out_warn_minutes and not warned(record):
                # Told first, even if the clock only came round after the due time.
                record.auto_close_warned_at = now
                record.save(update_fields=["auto_close_warned_at"])
                _tell(record, max(due, now + warn))
                continue
            if now < max(due, (record.auto_close_warned_at or now) + warn):
                continue
            at = closing_time(record, rules, now)
            service.apply_event(
                record.employee, None,
                AttendanceEvent(external_employee_id=str(record.employee_id), event="check_out",
                                occurred_at=at, remarks=REMARK),
                own_punch=True, day=record.date)
            closed += 1
        except Exception:  # noqa: BLE001 — one person's record must not stop the rest
            logger.exception("auto punch out failed for attendance %s", record.pk)
    if closed:
        logger.info("auto punch out closed %s day(s)", closed)
    return closed
