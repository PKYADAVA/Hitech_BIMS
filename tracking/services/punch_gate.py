"""BIMS stays closed until the day's Punch In, for the people HR ticks.

Off for everyone until ticked on the App Tracking page. Never applies to admins,
to a login with no employee, or to someone who may not open My Attendance, since
they would have no way through.
"""
from __future__ import annotations

from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from tracking.models import AppTrackingSettings, EmployeeGpsAttendance

MESSAGE = "Punch in to use BIMS."
#: After a Punch Out, time to finish entries: a night shift ending in the morning.
AFTER_PUNCH_OUT = timedelta(hours=4)


def in_use() -> bool:
    """Whether anyone at all is ticked. Asked before the caller is even identified."""
    return AppTrackingSettings.gate_employees.through.objects.exists()


def must_punch_in(user) -> bool:
    """Whether *user* is to be kept out until they punch in."""
    from user.access import _user_is_unrestricted, user_can

    if not user or not user.is_authenticated:
        return False
    ticked = AppTrackingSettings.gate_employees.through.objects.filter(
        employee__user=user).select_related("employee")[:1]
    if not ticked:
        return False
    if _user_is_unrestricted(user) or not user_can(user, "self_attendance", "view"):
        return False
    return not day_started(ticked[0].employee)


def day_started(employee) -> bool:
    """A punch in today or still running, or a day HR has already accounted for."""
    from hr.models import Attendance, EmployeeLeave
    from hr.views import running_attendance

    today = timezone.localdate()
    if EmployeeGpsAttendance.objects.filter(
            Q(date=today, check_in_at__isnull=False)
            | Q(check_out_at__gte=timezone.now() - AFTER_PUNCH_OUT),
            employee=employee).exists():
        return True
    if running_attendance(employee) is not None:
        return True
    # HR's way in for a lost phone or failed GPS: mark the person's day by hand.
    if Attendance.objects.filter(employee=employee, date=today).exclude(status="Absent").exists():
        return True
    return EmployeeLeave.objects.filter(
        employee=employee, status="Approved", selected_dates__date=today).exists()
