# pylint: disable=no-member
"""Route recording from our own phone app.

The shift is the attendance the app already records: points are accepted only
between a check-in and its check-out. They land in the same tables a vendor's
do (``provider`` left empty), so the dashboard, route history and reports show
them without change.

Anyone an active vendor is mapped to is left entirely to that vendor: two
devices reporting one person would interleave into a route neither travelled.
"""

import logging
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..models import (
    AppTrackingSettings,
    EmployeeGeofence,
    EmployeeGpsAttendance,
    EmployeeLiveLocation,
    EmployeeLocationHistory,
    EmployeeProviderMapping,
    TrackingSettings,
)
from .geo import haversine_km
from .route_service import RouteBuilder
from .sync_service import SyncService

logger = logging.getLogger(__name__)

INTERVAL_SECONDS = 30
MAX_BATCH = 200
MAX_ACCURACY_M = 100
#: A check-in left open longer than this is forgotten, not a shift.
MAX_SHIFT = timedelta(hours=16)
#: How late a phone may send what it recorded while without signal.
LATE_LIMIT = timedelta(days=7)
#: Phone and server clocks differ by a little.
EDGE = timedelta(minutes=2)
CLOCK_SKEW = timedelta(minutes=5)
#: A phone at rest wanders by a few metres; counted, it becomes distance.
STATIONARY_M = 25
STATIONARY_SPEED_KMH = 3


def vendor_held_ids():
    """Employees an active vendor integration already tracks."""
    return set(
        EmployeeProviderMapping.objects
        .filter(is_active=True, provider__is_active=True)
        .values_list("employee_id", flat=True)
    )


def eligibility(employee):
    """(may this person be recorded, why not)."""
    if employee is None:
        return False, "no_employee"
    if not TrackingSettings.get_solo().enabled:
        return False, "module_off"
    config = AppTrackingSettings.get_solo()
    if not config.enabled or not config.employees.filter(pk=employee.pk).exists():
        return False, "not_selected"
    if employee.relieve:
        return False, "relieved"
    if employee.pk in vendor_held_ids():
        return False, "vendor"
    return True, ""


def open_shift(employee):
    """The check-in still waiting for its check-out, if the latest punch in
    is recent enough. The first one of the day may be older."""
    oldest = timezone.now() - MAX_SHIFT
    records = (
        EmployeeGpsAttendance.objects
        .filter(employee=employee, check_out_at__isnull=True,
                check_in_at__gte=oldest - timedelta(days=1))
        .prefetch_related("breaks")
        .order_by("-check_in_at")
    )
    return next((r for r in records if r.intervals()[-1][0] >= oldest), None)


def offline_checkout_shift(employee, at):
    """The open record a punch out made at ``at``, and sent later, belongs to."""
    records = (
        EmployeeGpsAttendance.objects
        .filter(employee=employee, check_out_at__isnull=True,
                check_in_at__gte=at - MAX_SHIFT - timedelta(days=1))
        .prefetch_related("breaks")
        .order_by("-check_in_at")
    )
    for record in records:
        start = record.intervals()[-1][0]
        if start < at <= start + MAX_SHIFT:
            return record
    return None


def already_checked_out(employee, at):
    """Was this punch out received before, its answer lost on the way back?"""
    near = (at - CLOCK_SKEW, at + CLOCK_SKEW)
    return (
        EmployeeGpsAttendance.objects.filter(employee=employee, check_out_at__range=near).exists()
        or EmployeeGpsAttendance.objects.filter(employee=employee, breaks__out_at__range=near).exists()
    )


def _send_in_background(tokens, title, body, data):
    """The push is a call over the internet: the punch must not wait for it."""
    import threading

    from notification.push import send_push

    def send():
        try:
            send_push(tokens, title, body, data=data)
        except Exception:  # pylint: disable=broad-except
            logger.exception("tracking: the website punch message was not sent")

    threading.Thread(target=send, daemon=True).start()


def tell_phone_of_website_punch(employee, event_type):
    """A punch made on the website: let the person's phone know.

    The phone learns of a shift only when its app is opened, so a Punch In made
    on the website would leave the route unrecorded until then. The message
    shows on the phone, and with the app open it starts or stops recording at
    once; tapped, it opens the app, which does the same. Only people whose
    route is recorded are told, and a failure never touches the punch itself.
    Returns how many phones were messaged.
    """
    try:
        allowed, _reason = eligibility(employee)
        if not allowed or getattr(employee, "user", None) is None:
            return 0
        from alerthub.push import device_tokens_for

        tokens = device_tokens_for([employee.user])
        if not tokens:
            return 0
        if event_type == "check_in":
            title, body = "Punched in on the website", "Open the app to start recording your route."
        else:
            title, body = "Punched out on the website", "Route recording stops."
        _send_in_background(tokens, title, body, {"type": "attendance", "event": event_type})
        return len(tokens)
    except Exception:  # pylint: disable=broad-except
        logger.exception("tracking: could not tell the phone of a website punch")
        return 0


def status(employee):
    """What the phone should be doing right now."""
    allowed, reason = eligibility(employee)
    shift = open_shift(employee) if allowed else None
    if allowed and shift is None:
        reason = "not_checked_in"
    return {
        "track": shift is not None,
        "selected": allowed,
        "reason": reason,
        "since": shift.intervals()[-1][0].isoformat() if shift else None,
        "interval_seconds": INTERVAL_SECONDS,
    }


def _number(value, low, high):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if low <= number <= high else None


def _shift_windows(employee, now):
    """[start, end] of every shift a late-arriving point could belong to."""
    windows = []
    records = EmployeeGpsAttendance.objects.filter(
        employee=employee, check_in_at__gte=now - LATE_LIMIT).prefetch_related("breaks")
    for record in records:
        # One window per spell, so nothing from a break is kept.
        for start, end in record.intervals():
            # HR can close a forgotten check-in days later: the cap still holds.
            closes = end + EDGE if end else now + CLOCK_SKEW
            windows.append((start - EDGE, min(closes, start + MAX_SHIFT)))
    return windows


def _screen(points, windows):
    """Clean the phone's points and count why any were refused."""
    rejected = {"mock": 0, "accuracy": 0, "invalid": 0, "outside_shift": 0}
    clean = {}
    for point in points:
        if not isinstance(point, dict):
            rejected["invalid"] += 1
            continue
        if point.get("is_mock") in (True, "true", 1):
            rejected["mock"] += 1
            continue
        try:
            at = parse_datetime(str(point.get("recorded_at") or ""))
        except ValueError:
            at = None
        lat = _number(point.get("latitude"), -90, 90)
        lng = _number(point.get("longitude"), -180, 180)
        if at is None or timezone.is_naive(at) or lat is None or lng is None:
            rejected["invalid"] += 1
            continue
        if not any(start <= at <= end for start, end in windows):
            rejected["outside_shift"] += 1
            continue
        accuracy = _number(point.get("accuracy_m"), 0, 100000)
        if accuracy is None or accuracy > MAX_ACCURACY_M:
            rejected["accuracy"] += 1
            continue
        battery = _number(point.get("battery_pct"), 0, 100)
        clean[at] = SimpleNamespace(
            recorded_at=at, latitude=lat, longitude=lng, accuracy_m=accuracy,
            speed_kmh=_number(point.get("speed_kmh"), 0, 300),
            battery_pct=None if battery is None else int(round(battery)),
        )
    return [clean[at] for at in sorted(clean)], rejected


def _hold_still(employee, points):
    """Pin a resting phone's wander to where it came to rest.

    The points are still stored, so the person stays "online" and the stop is
    timed, but they add no distance.
    """
    anchor = (
        EmployeeLocationHistory.objects
        .filter(employee=employee, recorded_at__lt=points[0].recorded_at,
                recorded_at__gte=points[0].recorded_at - MAX_SHIFT)
        .order_by("-recorded_at")
        .values_list("latitude", "longitude")
        .first()
    )
    for point in points:
        if anchor is not None:
            moved_m = haversine_km(anchor[0], anchor[1], point.latitude, point.longitude) * 1000
            resting = point.speed_kmh is None or point.speed_kmh < STATIONARY_SPEED_KMH
            if resting and moved_m <= max(STATIONARY_M, point.accuracy_m or 0):
                point.latitude, point.longitude = float(anchor[0]), float(anchor[1])
                continue
        anchor = (point.latitude, point.longitude)


def _coordinate(value):
    return Decimal(str(round(value, 6)))


def _movement(point):
    if point.speed_kmh is not None and point.speed_kmh >= STATIONARY_SPEED_KMH:
        return "moving"
    return "idle"


def _geofence_alerts(employee, row, points):
    """The vendor sync's entry and exit alerts, for every fix since the last one.

    A batch sent after a dead signal can go into a fence and out again, so
    comparing only its last point would miss both. Arriving late is not
    "going offline", so that alert is never raised from here.
    """
    fences = EmployeeGeofence.objects.filter(is_active=True)
    fences = [f for f in fences if f.alert_on_entry or f.alert_on_exit]
    if not fences:
        return
    engine = SyncService()
    prior = {"latitude": row.latitude, "longitude": row.longitude,
             "status": row.status, "gps_enabled": row.gps_enabled}
    for point in points:
        if point.recorded_at <= row.recorded_at:
            continue
        here = SimpleNamespace(latitude=point.latitude, longitude=point.longitude,
                               gps_enabled=True, network="")
        engine._live_transition_alerts(  # pylint: disable=protected-access
            None, employee.pk, prior, here, _movement(point), fences)
        prior = {"latitude": point.latitude, "longitude": point.longitude,
                 "status": _movement(point), "gps_enabled": True}


def _update_live(employee, points, checked_in):
    """Move the person's pin, raising the same alerts a vendor position would."""
    point = points[-1]
    row = EmployeeLiveLocation.objects.select_for_update().filter(employee=employee).first()
    if row is not None and row.recorded_at >= point.recorded_at:
        return
    settings_row = TrackingSettings.get_solo()
    if timezone.now() - point.recorded_at > timedelta(minutes=settings_row.offline_after_minutes):
        state = "offline"
    else:
        state = _movement(point)

    if settings_row.alerts_enabled and row is not None:
        _geofence_alerts(employee, row, points)

    values = {
        "provider": None,
        "latitude": _coordinate(point.latitude),
        "longitude": _coordinate(point.longitude),
        "accuracy_m": point.accuracy_m,
        "speed_kmh": point.speed_kmh,
        "gps_enabled": True,
        "status": state,
        "is_checked_in": checked_in,
        "recorded_at": point.recorded_at,
        "heartbeat_at": point.recorded_at,
    }
    if point.battery_pct is not None:
        values["battery_pct"] = point.battery_pct
    EmployeeLiveLocation.objects.update_or_create(employee=employee, defaults=values)


def accept_points(employee, points):
    """Store a batch from the phone. Returns None when the person is not tracked."""
    allowed, _reason = eligibility(employee)
    if not allowed:
        return None

    now = timezone.now()
    clean, rejected = _screen(points, _shift_windows(employee, now))
    created = 0
    with transaction.atomic():
        if clean:
            stored = set(
                EmployeeLocationHistory.objects
                .filter(employee=employee, recorded_at__in=[p.recorded_at for p in clean])
                .values_list("recorded_at", flat=True)
            )
            fresh = [p for p in clean if p.recorded_at not in stored]
            if fresh:
                _hold_still(employee, fresh)
                EmployeeLocationHistory.objects.bulk_create([
                    EmployeeLocationHistory(
                        employee=employee, provider=None,
                        latitude=_coordinate(p.latitude), longitude=_coordinate(p.longitude),
                        accuracy_m=p.accuracy_m, speed_kmh=p.speed_kmh,
                        battery_pct=p.battery_pct, recorded_at=p.recorded_at,
                    )
                    for p in fresh
                ], ignore_conflicts=True)
                created = len(fresh)
                builder = RouteBuilder()
                for day in sorted({timezone.localtime(p.recorded_at).date() for p in fresh}):
                    builder.rebuild(employee, day)
                _update_live(employee, fresh, checked_in=open_shift(employee) is not None)

    return {
        "accepted": created,
        "duplicates": len(clean) - created,
        "rejected": rejected,
        "track": open_shift(employee) is not None,
    }
