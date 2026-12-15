# pylint: disable=no-member
"""Location and internet going off and on during a shift.

The phone sends each change with the time it happened. A gap is one "off" up to
the next "on" of the same kind, inside the spell of work it began in: punching
out ends it.
"""

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..models import EmployeeLocationHistory, EmployeeShiftEvent
from . import app_tracking

CHANNELS = {
    "gps": (EmployeeShiftEvent.GPS_OFF, EmployeeShiftEvent.GPS_ON),
    "net": (EmployeeShiftEvent.NET_OFF, EmployeeShiftEvent.NET_ON),
}
KINDS = {kind for pair in CHANNELS.values() for kind in pair}


def accept(employee, events):
    """Store a batch of changes, keeping only those made during a shift."""
    windows = app_tracking._shift_windows(employee, timezone.now())  # pylint: disable=protected-access
    rejected = {"invalid": 0, "outside_shift": 0}
    clean = {}
    for event in events:
        kind = event.get("event") if isinstance(event, dict) else None
        try:
            at = parse_datetime(str(event.get("recorded_at") or "")) if kind in KINDS else None
        except ValueError:
            at = None
        if at is None or timezone.is_naive(at):
            rejected["invalid"] += 1
            continue
        if not any(start <= at <= end for start, end in windows):
            rejected["outside_shift"] += 1
            continue
        clean[(kind, at)] = EmployeeShiftEvent(
            employee=employee, kind=kind, occurred_at=at,
            airplane=event.get("airplane") in (True, "true", 1),
        )
    before = EmployeeShiftEvent.objects.filter(employee=employee).count()
    EmployeeShiftEvent.objects.bulk_create(clean.values(), ignore_conflicts=True)
    stored = EmployeeShiftEvent.objects.filter(employee=employee).count() - before
    return {"accepted": stored, "rejected": rejected}


def _gap(channel, opened, start, end, ongoing):
    begins = max(opened.occurred_at, start)
    return {
        "channel": channel,
        "from": begins,
        "to": None if ongoing else end,
        "minutes": int((end - begins).total_seconds() // 60),
        "ongoing": ongoing,
        "airplane": opened.airplane,
    }


def shift_gaps(record, now=None):
    """The gaps of one attendance record, oldest first."""
    if record is None or not record.check_in_at:
        return []
    now = now or timezone.now()
    spells = []
    for start, end in record.intervals():
        limit = start + app_tracking.MAX_SHIFT
        closes = min(end or now, limit)
        spells.append((start, closes, end is None and now < limit))
    events = list(EmployeeShiftEvent.objects.filter(
        employee_id=record.employee_id,
        occurred_at__gte=spells[0][0] - app_tracking.EDGE,
        occurred_at__lte=spells[-1][1] + app_tracking.EDGE,
    ).order_by("occurred_at", "id"))

    gaps = []
    for start, closes, running in spells:
        inside = [e for e in events
                  if start - app_tracking.EDGE <= e.occurred_at <= closes + app_tracking.EDGE]
        for channel, (off, on) in CHANNELS.items():
            opened = None
            for event in inside:
                if event.kind == off:
                    opened = opened or event
                elif event.kind == on and opened:
                    end = min(event.occurred_at, closes)
                    if end > max(opened.occurred_at, start):
                        gaps.append(_gap(channel, opened, start, end, False))
                    opened = None
            if opened and closes > opened.occurred_at:
                gaps.append(_gap(channel, opened, start, closes, running))
    gaps.sort(key=lambda gap: gap["from"])
    return gaps


def gap_ends(employee_id, gap):
    """The last position before a gap and the first after it, for the map."""
    pings = EmployeeLocationHistory.objects.filter(employee_id=employee_id)
    before = (pings.filter(recorded_at__lte=gap["from"],
                           recorded_at__gte=gap["from"] - app_tracking.MAX_SHIFT)
              .order_by("-recorded_at").values_list("latitude", "longitude").first())
    after = None
    if gap["to"]:
        after = (pings.filter(recorded_at__gte=gap["to"],
                              recorded_at__lte=gap["to"] + app_tracking.MAX_SHIFT)
                 .order_by("recorded_at").values_list("latitude", "longitude").first())
    return tuple(None if point is None else [float(point[0]), float(point[1])]
                 for point in (before, after))
