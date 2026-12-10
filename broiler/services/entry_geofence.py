"""Where a Daily Entry may be made from.

One company setting (``DailyEntryGeofenceSettings``) with a per-person override
(``DailyEntryGeofenceUserRule``). For a person it applies to, a farm's Daily
Entry needs

* the farm's own position to be on file — otherwise there is nothing to measure
  against, so the entry is refused whatever the mode; and
* the entry to be made within the radius of that position. Beyond it the mode
  decides: refuse, or save with the entry flagged.

The phone sends its position with every row. The website sends the browser's
when the person allows it. A row with no position at all is refused in Block
mode and saved flagged in Flag mode — it cannot be shown to be near the farm.
"""
from collections import namedtuple
from math import asin, cos, radians, sin, sqrt

from django.core.exceptions import ValidationError

#: What applies to one person right now.
Rule = namedtuple("Rule", "active radius_m mode")
#: ``distance_m`` is None when it could not be measured; ``away`` marks a row to
#: flag; ``refusal`` is the sentence to show when the save has to be refused.
Verdict = namedtuple("Verdict", "checked distance_m away refusal")

NOT_CHECKED = Verdict(False, None, False, "")

_EARTH_M = 6371008.8


def distance_m(lat1, lon1, lat2, lon2):
    """Great-circle distance in metres."""
    p1, p2 = radians(lat1), radians(lat2)
    dp, dl = p2 - p1, radians(lon2 - lon1)
    h = sin(dp / 2) ** 2 + cos(p1) * cos(p2) * sin(dl / 2) ** 2
    return 2 * _EARTH_M * asin(sqrt(h))


def rule_for(user):
    """The geofence rule for this person: their own, else the company's."""
    from broiler.models import DailyEntryGeofenceSettings, DailyEntryGeofenceUserRule

    company = DailyEntryGeofenceSettings.get_solo()
    own = None
    if user is not None and getattr(user, "pk", None):
        own = DailyEntryGeofenceUserRule.objects.filter(user_id=user.pk).first()
    if own is None or own.rule == DailyEntryGeofenceUserRule.RULE_FOLLOW:
        return Rule(company.enabled, company.radius_m, company.mode)
    return Rule(own.rule == DailyEntryGeofenceUserRule.RULE_ON,
                own.radius_m or company.radius_m, own.mode or company.mode)


def _number(value):
    try:
        return None if value in (None, "") else float(value)
    except (TypeError, ValueError):
        return None


def assess(user, farm, latitude, longitude):
    """Judge one entry about to be saved. Never raises; read ``refusal``."""
    rule = rule_for(user)
    if not rule.active:
        return NOT_CHECKED
    name = getattr(farm, "farm_name", "") or "this farm"
    farm_lat, farm_lon = _number(farm.farm_latitude), _number(farm.farm_longitude)
    if farm_lat is None or farm_lon is None:
        return Verdict(True, None, False, (
            "The position of %s is not on file yet, so its Daily Entry cannot be "
            "made. Record the farm's Geo Positioning first (Farm Geo Positioning "
            "& Photos)." % name))
    lat, lon = _number(latitude), _number(longitude)
    if lat is None or lon is None:
        if rule.mode == "block":
            return Verdict(True, None, False, (
                "Your position is needed for the Daily Entry of %s. Allow location "
                "access and try again." % name))
        return Verdict(True, None, True, "")
    metres = int(round(distance_m(lat, lon, farm_lat, farm_lon)))
    if metres <= rule.radius_m:
        return Verdict(True, metres, False, "")
    if rule.mode == "block":
        return Verdict(True, metres, False, (
            "You are %s from %s. A Daily Entry has to be made within %s of the farm."
            % (_far(metres), name, _far(rule.radius_m))))
    return Verdict(True, metres, True, "")


def _far(metres):
    return "%.1f km" % (metres / 1000) if metres >= 1000 else "%d m" % metres


def apply_to_entry(instance, user, farm, latitude, longitude):
    """Check, then record the outcome on the entry. Raises ValidationError."""
    verdict = assess(user, farm, latitude, longitude)
    if verdict.refusal:
        raise ValidationError(verdict.refusal)
    if verdict.checked:
        instance.distance_from_farm_m = verdict.distance_m
        instance.away_from_farm = verdict.away
    return verdict
