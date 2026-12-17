"""Words for a location that arrived without a street address.

Taken from the farms and places already saved in BIMS, so nothing about where
somebody is leaves the server.
"""
from user.services.scoping import farms_for

from ..models import EmployeeGeofence
from .geo import haversine_km

#: Further than this, "nearest" says nothing about where somebody is.
MAX_KM = 25
#: Near enough to say the person is there.
AT_KM = 0.2


def describe(user, latitude, longitude) -> str:
    """"1.2 km from X", or "" when nothing saved is near.

    Only farms ``user`` may see are named.
    """
    places = list(
        farms_for(user)
        .filter(farm_latitude__isnull=False, farm_longitude__isnull=False)
        .values_list("farm_name", "farm_latitude", "farm_longitude")
    )
    places += EmployeeGeofence.objects.filter(is_active=True).values_list(
        "name", "center_latitude", "center_longitude")
    if not places:
        return ""
    km, name = min(
        (haversine_km(latitude, longitude, lat, lng), name) for name, lat, lng in places)
    if km > MAX_KM:
        return ""
    if km <= AT_KM:
        return f"At {name}"
    return f"{km:.1f} km from {name}"
