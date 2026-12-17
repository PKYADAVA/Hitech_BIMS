"""Where each person may Punch In and Punch Out.

Set per person on App Tracking (``PunchPlaceRule``): their own places (from
Geofences), an optional radius of their own, what happens from too far away,
and which of the two punches it covers. No rule, no check. Only a person's own
button press is checked; the tracking provider's records are never touched.
"""

from django.db.models import Value
from django.db.models.functions import Concat
from django.utils import timezone

from ..models import EmployeeGpsAttendance, PunchPlaceRule
from .geo import haversine_km

PUNCH_WORDS = {"check_in": "Punch In", "check_out": "Punch Out"}


def _length(metres: float) -> str:
    return f"{metres:.0f} m" if metres < 1000 else f"{metres / 1000:.1f} km"


class Outside:
    """A punch made away from every place the person may punch from."""

    def __init__(self, event_type, place, distance_m, radius_m, refuse):
        self.event_type = event_type
        self.place = place
        self.distance_m = distance_m
        self.radius_m = radius_m
        self.refuse = refuse

    @property
    def refusal(self) -> str:
        return (f"You are {_length(self.distance_m)} from {self.place.name}. "
                f"{PUNCH_WORDS[self.event_type]} within {_length(self.radius_m)} of it.")

    def note(self, at) -> str:
        return (f"{PUNCH_WORDS[self.event_type]} {timezone.localtime(at):%I:%M %p}: "
                f"{_length(self.distance_m)} from {self.place.name}")


def check(employee, event_type: str, latitude, longitude):
    """``Outside`` when this punch is too far from every one of the person's
    places; None when it is near enough or nothing applies to them."""
    rule = PunchPlaceRule.objects.filter(employee=employee).first()
    if rule is None or not (rule.on_punch_in if event_type == "check_in" else rule.on_punch_out):
        return None

    nearest = None  # (metres past the edge, place, distance, radius)
    for place in rule.places.filter(is_active=True):
        distance = haversine_km(latitude, longitude,
                                place.center_latitude, place.center_longitude) * 1000
        radius = rule.radius_m or place.radius_m
        if distance <= radius:
            return None
        if nearest is None or distance - radius < nearest[0]:
            nearest = (distance - radius, place, distance, radius)
    if nearest is None:  # every place switched off or deleted
        return None
    _past, place, distance, radius = nearest
    return Outside(event_type, place, distance, radius,
                   refuse=rule.when_outside == PunchPlaceRule.REFUSE)


def mark(record, outside: Outside, at):
    """Add the note HR reads to the day's record. Earlier notes of the day stay."""
    EmployeeGpsAttendance.objects.filter(pk=record.pk).update(
        punch_outside=Concat("punch_outside", Value(outside.note(at) + "\n")))
