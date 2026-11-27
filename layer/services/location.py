"""Where a field entry was made, as the phone read it when the entry was typed.

Optional by design: a phone with no fix, a refused permission or a bad figure must never stop an entry
being saved, so anything unreadable is simply not recorded. It is written once, when the entry is
created, and never changed by later edits - it says where the entry was made, not where it was fixed.
"""
from django.contrib.contenttypes.models import ContentType
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from layer.models import LayerEntryLocation
from tracking.services.geo import haversine_km

#: What the phone sends alongside the entry's own fields.
LATITUDE, LONGITUDE, ACCURACY, LOCATED_AT = ("entry_latitude", "entry_longitude", "entry_accuracy",
                                             "entry_located_at")


def _number(value, low, high):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if low <= number <= high else None      # also drops "nan"


def record_from(obj, data, user):
    """Store the position in ``data`` against the new entry ``obj``. Returns the row, or ``None``."""
    latitude = _number(data.get(LATITUDE), -90, 90)
    longitude = _number(data.get(LONGITUDE), -180, 180)
    if latitude is None or longitude is None or (latitude == 0 and longitude == 0):
        return None
    try:
        when = parse_datetime(str(data.get(LOCATED_AT) or ""))
    except ValueError:
        when = None
    if when is not None and timezone.is_naive(when):
        when = timezone.make_aware(when)
    row, _created = LayerEntryLocation.objects.get_or_create(
        content_type=ContentType.objects.get_for_model(obj), object_id=obj.pk,
        defaults={"latitude": latitude, "longitude": longitude, "captured_by": user,
                  "accuracy_m": _number(data.get(ACCURACY), 0, 100000), "captured_at": when})
    return row


def _farm_of(obj):
    """The farm an entry was made on: its shed's, else the farm it names, else its flock's."""
    if getattr(obj, "shed_id", None):
        return obj.shed.farm
    if getattr(obj, "from_shed_id", None):
        return obj.from_shed.farm
    if getattr(obj, "flock_id", None):
        return obj.flock.farm
    for name in ("farm", "from_farm"):
        if getattr(obj, f"{name}_id", None):
            return getattr(obj, name)
    sale = getattr(obj, "sale", None)
    return sale.farm if sale is not None else None


def _distance(km):
    return f"{round(km * 1000):,} m" if km < 1 else f"{km:,.1f} km"


def describe(obj):
    """What the record pages show about where ``obj`` was entered, or ``None``."""
    row = obj.entry_locations.select_related("captured_by").first() if obj.pk else None
    if row is None:
        return None
    pin = f"{row.latitude:.6f},{row.longitude:.6f}"
    text = f"{row.latitude:.5f}, {row.longitude:.5f}"
    if row.accuracy_m is not None:
        text += f" (within {round(row.accuracy_m):,} m)"
    farm = _farm_of(obj)
    distance = None
    if farm is not None and farm.latitude is not None and farm.longitude is not None:
        distance = haversine_km(row.latitude, row.longitude, farm.latitude, farm.longitude)
        text += f" - {_distance(distance)} from {farm.name}"
    return {"latitude": row.latitude, "longitude": row.longitude, "accuracy_m": row.accuracy_m,
            "distance_km": None if distance is None else round(distance, 3), "text": text,
            "map_url": f"https://www.google.com/maps?q={pin}",
            "by": row.captured_by.get_username() if row.captured_by else "", "captured_at": row.captured_at}
