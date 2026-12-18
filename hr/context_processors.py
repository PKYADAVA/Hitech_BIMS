"""Template context for the navbar's check in/out status badge.

Mirrors alerthub.context_processors.alert_preferences: rendered into every
page via the navbar, so it must stay cheap, never run for an anonymous
request, and never be the reason a page fails to render.
"""
from __future__ import annotations


def self_attendance_status(request):
    """Expose the signed-in employee's today-status as ``nav_attendance``.

    None for anyone without a linked Employee record (most web-only users),
    so the navbar badge only shows for people who actually have an
    attendance record to show.
    """
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return {}

    employee = getattr(user, "employee", None)
    if employee is None:
        return {}

    try:
        from django.utils import timezone

        from tracking.models import EmployeeGpsAttendance, TrackingSettings

        from hr.views import blocking_forgotten_attendance, running_attendance

        today = timezone.localdate()
        running = running_attendance(employee)
        record = running or EmployeeGpsAttendance.objects.filter(employee=employee, date=today).first()
        # With the setting on, a prior day with no checkout blocks today's check-in (see
        # hr.views._self_attendance_punch) — the badge needs to know so it
        # can point at the problem instead of just refusing the click.
        open_prior_day = blocking_forgotten_attendance(employee, running)

        nav_status = None
        if record:
            from hr.views import _self_attendance_row
            nav_status = _self_attendance_row(record, today, employee)

        from tracking.services import app_tracking

        # Time worked so far today with breaks left out, for the bar's live clock.
        worked_ms = int(record.worked(timezone.now()).total_seconds() * 1000) if record else 0

        return {"nav_worked_ms": worked_ms, "nav_attendance": record, "nav_open_prior_day": open_prior_day, "nav_status": nav_status,
                "nav_selfie_mode": TrackingSettings.get_solo().selfie_mode,
                "nav_route_from_app": app_tracking.must_punch_in_on_phone(employee),
                "nav_route_out_from_app": app_tracking.must_punch_out_on_phone(employee)}
    except Exception:
        return {}
