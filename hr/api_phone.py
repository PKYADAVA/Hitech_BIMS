"""The phone's My Attendance: the signed-in person's own check-in and check-out.

Both addresses use the web page's own figures and punch, so location, selfie,
geofence, late and approval rules are the ones the website has.  Marking one's
own attendance is using the page (``SELF_RULED_WRITES``): it asks for View, and
the selfie needs no Upload right.
"""
from __future__ import annotations

import json

from django.utils import timezone
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.viewsets import V1ViewMixin
from user.access import user_can

from . import views as web


class OwnAttendancePermission(BasePermission):
    message = "You do not have permission to use My Attendance."

    def has_permission(self, request, view) -> bool:
        return user_can(request.user, "self_attendance", "view")


def _clock(when) -> str:
    return timezone.localtime(when).strftime("%I:%M %p") if when else ""


def _exact(when):
    return when.isoformat() if when else None


class MyAttendanceView(V1ViewMixin, APIView):
    """GET /api/v1/hr/my-attendance — today, this month and the last seven days."""

    permission_classes = [IsAuthenticated, OwnAttendancePermission]

    def get(self, request):
        from tracking.models import EmployeeGpsAttendance, TrackingSettings
        from tracking.services import punch_gate

        employee = getattr(request.user, "employee", None)
        if employee is None:
            return Response({"no_employee": True})
        data = web.self_attendance_data(employee)
        record, status, open_day = data["todays_record"], data["todays_status"], data["open_prior_day"]
        shift = employee.shift
        now = timezone.now()
        punched_in = bool(record and record.check_in_at and not record.check_out_at)
        photos = []
        if record is not None:
            photos = [{"label": label, "url": url} for label, url in (
                ("Check In", record.check_in_photo_url), ("Check Out", record.check_out_photo_url)) if url]
        return Response({
            "no_employee": False,
            # The app shows only Punch In while this is true.
            "punch_required": punch_gate.must_punch_in(request.user),
            "name": employee.full_name or request.user.username,
            "branch": employee.branch_name or "",
            "designation": getattr(employee.designation, "title", "") or "",
            "shift": (f"{shift.name} ({shift.start_time:%I:%M %p} - {shift.end_time:%I:%M %p})"
                      if shift and shift.start_time and shift.end_time else getattr(shift, "name", "") or ""),
            "date": data["today"].isoformat(),
            # With the exact punch times, so the phone can count the seconds
            # without trusting its own clock.
            "now": _exact(now),
            "today": {
                "check_in": _clock(record.check_in_at) if record else "",
                "check_out": _clock(record.check_out_at) if record else "",
                "check_in_at": _exact(record.check_in_at) if record else None,
                "check_out_at": _exact(record.check_out_at) if record else None,
                # The punch in still running; later than the first after a break.
                "since": _clock(record.intervals()[-1][0]) if punched_in else "",
                # Time punched in as of "now", breaks left out.
                "worked_seconds": int(record.worked(now).total_seconds()) if record else 0,
                "status": status["status"] if status else "Not Checked In",
                "late": bool(record and record.is_late),
                "pending": bool(status and status["approval_pending"]),
                "pending_reason": data["todays_pending_reason"],
                "hours": status["hours_display"] if status else "",
                "remarks": record.remarks if record else "",
                # Chosen at check-in; the phone shows it as fixed until check-out.
                "attendance_type": record.attendance_type if record else "",
                "photos": photos,
            },
            "can_check_in": not punched_in and open_day is None,
            "can_check_out": punched_in,
            # Set when the day is about to be closed by itself; the app asks "still working?".
            "auto_punch_out": web.auto_punch_out_notice(employee),
            "blocked": (f"You never checked out on {open_day.date.strftime('%b %d')}. "
                        "Contact HR to fix that day before checking in again.") if open_day else "",
            "month": {
                "rate": data["attendance_rate"], "present": data["present_days"],
                "late": data["late_days"], "half_day": data["half_day_days"],
                "absent": data["absent_days"], "working_days": data["working_days_so_far"],
            },
            "week": [{key: row[key] for key in (
                "date_display", "check_in_display", "check_out_display", "hours_display", "status", "late")}
                for row in data["week_log"]],
            "types": [{"value": v, "label": label}
                      for v, label in EmployeeGpsAttendance.ATTENDANCE_TYPE_CHOICES],
            "selfie_mode": TrackingSettings.get_solo().selfie_mode,
            # For apps built before the three-way setting.
            "selfie_required": TrackingSettings.get_solo().selfie_required_for_attendance,
        })


class MyAttendancePunchView(V1ViewMixin, APIView):
    """POST /api/v1/hr/my-attendance/<check_in|check_out> (multipart:
    latitude, longitude, photo, attendance_type, remarks)."""

    permission_classes = [IsAuthenticated, OwnAttendancePermission]

    def post(self, request, event: str):
        if event not in ("check_in", "check_out", "still-working"):
            raise NotFound("Unknown action.")
        django_request = request._request
        django_request.user = request.user
        if event == "still-working":
            response = web._still_working(django_request)
        else:
            response = web._self_attendance_punch(django_request, event)
        payload = json.loads(response.content or b"{}")
        # As IdempotencyMiddleware reads it.
        ref = request.META.get("HTTP_IDEMPOTENCY_KEY", "").strip()[:100]
        if response.status_code >= 400:
            if event == "check_out":
                # The phone drops a punch out it kept only on a refusal that is
                # certainly ours and about the request it made.
                self.refusal = {"user": str(request.user.pk), "punch_ref": ref,
                                "place_refused": getattr(response, "place_refused", False)}
            raise ValidationError(payload.get("error") or "Could not record your attendance.")
        punched_out = getattr(response, "punch_out", None)
        if punched_out:
            # The phone deletes the punch out it kept only when the reply names
            # the person, the record and the request it made.
            record, at = punched_out
            payload.update(
                user=str(request.user.pk), employee_id=record.employee_id, attendance_id=record.pk,
                check_out_at=timezone.localtime(at).isoformat(), punch_ref=ref)
        return Response(payload)

    def finalize_response(self, request, response, *args, **kwargs):
        refusal = getattr(self, "refusal", None)
        if refusal and response.status_code == 400:
            response.data = {**response.data, **refusal}
        return super().finalize_response(request, response, *args, **kwargs)
