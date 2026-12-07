"""Where the phone's error reports land. See ``MobileEvent``.

The phone scrubs secrets before it sends (mobile/src/monitoring/scrub.ts), and
this module scrubs again, because the server must not depend on every phone,
and every old build, having got that right. Nothing here touches a
transaction: a report that is lost, refused or wrong only misleads the
administrator reading it.
"""
import re
from datetime import timedelta

from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import MobileEvent

REDACTED = "[redacted]"

#: Keys whose values are never kept. Same idea as the phone's list; a substring,
#: case-insensitive match, so variants are caught without being listed.
_SENSITIVE_KEY = re.compile(
    "pass|pwd|token|secret|authorization|cookie|session|otp|pin|credential|"
    "api[-_]?key|refresh|jwt|bearer|amount|balance|salary|wage|payable|"
    "receivable|price|rate|total|credit|debit|bank|account|ifsc|upi|gstin|"
    "pan|aadhaar|aadhar|mobile|phone|email", re.I)
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*")
_BEARER = re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}", re.I)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_LONG_DIGITS = re.compile(r"\b\d{10,}\b")

MAX_STRING = 500
MAX_DEPTH = 4
MAX_KEYS = 30
MAX_ITEMS = 20
MAX_EVENTS_PER_REQUEST = 20
#: A device that sends more than this in an hour is told to slow down.
MAX_EVENTS_PER_USER_PER_HOUR = 300


def scrub_text(text):
    text = _JWT.sub(REDACTED, str(text))
    text = _BEARER.sub("Bearer " + REDACTED, text)
    text = _EMAIL.sub(REDACTED, text)
    text = _LONG_DIGITS.sub(REDACTED, text)
    return text[:MAX_STRING]


def scrub_value(value, depth=0):
    """A bounded, secret-free copy of whatever the phone sent as ``detail``."""
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return scrub_text(value)
    if depth >= MAX_DEPTH:
        return "[truncated]"
    if isinstance(value, (list, tuple)):
        return [scrub_value(v, depth + 1) for v in value[:MAX_ITEMS]]
    if isinstance(value, dict):
        out = {}
        for i, (key, item) in enumerate(value.items()):
            if i >= MAX_KEYS:
                break
            key = str(key)[:100]
            out[key] = REDACTED if _SENSITIVE_KEY.search(key) else scrub_value(item, depth + 1)
        return out
    return REDACTED


class _ContextSerializer(serializers.Serializer):
    app_version = serializers.CharField(max_length=40, required=False, allow_blank=True)
    ota_update_id = serializers.CharField(max_length=80, required=False,
                                          allow_blank=True, allow_null=True)
    runtime_version = serializers.CharField(max_length=40, required=False,
                                            allow_blank=True, allow_null=True)
    os = serializers.CharField(max_length=20, required=False, allow_blank=True)
    os_version = serializers.CharField(max_length=40, required=False, allow_blank=True)
    device_model = serializers.CharField(max_length=120, required=False, allow_blank=True)


class _EventSerializer(serializers.Serializer):
    type = serializers.ChoiceField(choices=[c for c, _ in MobileEvent.EVENT_TYPES])
    message = serializers.CharField(max_length=2000, allow_blank=True, default="")
    detail = serializers.JSONField(required=False, allow_null=True)
    occurred_at = serializers.DateTimeField(required=False, allow_null=True)
    count = serializers.IntegerField(min_value=1, max_value=100000, default=1)


class MobileEventsSerializer(serializers.Serializer):
    device_id = serializers.CharField(max_length=120, required=False,
                                      allow_blank=True, allow_null=True)
    context = _ContextSerializer(required=False)
    events = _EventSerializer(many=True, allow_empty=False,
                              max_length=MAX_EVENTS_PER_REQUEST)


class MobileEventsView(APIView):
    """POST /api/v1/monitoring/events — a phone reporting what went wrong.

    Open to any signed-in user, like the heartbeat: it is the phone looking
    after itself, and it reads and changes nothing the user could not already
    reach. Held to a per-user hourly cap so a looping bug on one handset cannot
    fill the table.
    """

    permission_classes = [IsAuthenticated]

    @extend_schema(request=MobileEventsSerializer, responses={200: None})
    def post(self, request):
        form = MobileEventsSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data

        recent = MobileEvent.objects.filter(
            user=request.user,
            received_at__gte=timezone.now() - timedelta(hours=1)).count()
        if recent >= MAX_EVENTS_PER_USER_PER_HOUR:
            response = Response(
                {"error": {"code": "throttled",
                           "message": "Too many reports from this account. Try later.",
                           "fields": {}}},
                status=status.HTTP_429_TOO_MANY_REQUESTS)
            response["Retry-After"] = "3600"
            return response

        context = data.get("context") or {}

        def text(key, limit):
            return (context.get(key) or "")[:limit]

        MobileEvent.objects.bulk_create([
            MobileEvent(
                user=request.user,
                device_id=(data.get("device_id") or "")[:120],
                event_type=e["type"],
                message=scrub_text(e.get("message") or ""),
                detail=scrub_value(e.get("detail")),
                count=e.get("count", 1),
                app_version=text("app_version", 40),
                ota_update_id=text("ota_update_id", 80),
                runtime_version=text("runtime_version", 40),
                os=text("os", 20),
                os_version=text("os_version", 40),
                device_model=text("device_model", 120),
                occurred_at=e.get("occurred_at"),
            )
            for e in data["events"]
        ])
        return Response({"received": len(data["events"]),
                         "received_at": timezone.now()}, status=status.HTTP_200_OK)
