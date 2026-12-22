"""The phone's own route recording: ask whether to record, then send points.

Both act only on the signed-in person, and ask for the same right as My
Attendance, whose check-in and check-out decide when recording happens.
"""

from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.viewsets import V1ViewMixin
from hr.api_phone import OwnAttendancePermission

from .services import app_tracking, shift_events


class OtherPersonsPoints(APIException):
    """409, not 403: the phone keeps the points for the person who recorded them."""

    status_code = 409
    default_code = "conflict"
    default_detail = "These points were recorded by another login."


class AppTrackingStatusView(V1ViewMixin, APIView):
    """GET /api/v1/tracking/app-status

    POST {"phone": {...}}: battery, network, location and permissions.
    """

    permission_classes = [IsAuthenticated, OwnAttendancePermission]

    def get(self, request):
        state = app_tracking.status(getattr(request.user, "employee", None))
        # Whose answer this is: the phone syncs by itself only for that login.
        return Response({**state, "user": str(request.user.pk)})

    def post(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        phone = body.get("phone")
        if not isinstance(phone, dict):
            raise ValidationError("Send the phone's details.")
        app_tracking.note_phone(getattr(request.user, "employee", None), phone)
        return Response({})


class AppTrackingPointsView(V1ViewMixin, APIView):
    """POST /api/v1/tracking/app-points
    {"user": "<login id>", "points": [...], "events": [...]}

    Either list may be empty, not both.
    """

    permission_classes = [IsAuthenticated, OwnAttendancePermission]

    def post(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        points, events = body.get("points"), body.get("events") or []
        most = app_tracking.MAX_BATCH
        if not isinstance(points, list) or not isinstance(events, list) \
                or not 0 < len(points) + len(events) <= most:
            raise ValidationError(f"Send 1 to {most} points and events.")
        if str(request.data.get("user")) != str(request.user.pk):
            raise OtherPersonsPoints()
        employee = getattr(request.user, "employee", None)
        result = app_tracking.accept_points(employee, points)
        if result is None:
            raise PermissionDenied("App tracking is not switched on for you.")
        if events:
            result["events"] = shift_events.accept(employee, events)
        return Response(result)
