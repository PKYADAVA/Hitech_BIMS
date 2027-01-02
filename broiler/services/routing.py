"""Road distances and travel times, from whichever provider is configured.

Everything in the Farm Map & Route Planner that needs to know how far apart
two farms are asks this module, and nothing outside it knows which provider
answered. That is the whole point: routing is bought, providers change, and a
`requests.get("https://router.project-osrm.org/...")` scattered through six
views is how a project ends up unable to change one.

**Never a straight line, unless it says so.** The great-circle distance
between two pins understates a hill road by half and a river crossing by
whatever the bridge is worth; settling a travel claim on it would be wrong in
the company's favour or the supervisor's, and nobody could tell which. So the
providers here speak to a real road network, and the one fallback that does
not — :class:`StraightLineProvider` — stamps every answer ``basis="straight"``
so the screen above can label it an estimate. A silent fallback would be worse
than an error.

Configuration, all through the environment (see settings.ROUTING):

    ROUTING_PROVIDER      osrm | openrouteservice | google | straight
    ROUTING_API_KEY       the provider's key, where one is needed
    ROUTING_BASE_URL      override for a self-hosted OSRM/ORS
    ROUTING_TIMEOUT       seconds to wait for an answer, default 8
    ROUTING_DAILY_LIMIT   units (table cells count one each) a day for everyone.
                          Required, above 0, for a paid provider
    ROUTING_CACHE_SECONDS how long an identical question is not asked again
    ROUTING_ALLOW_PUBLIC_SERVICE
                          False refuses the OSRM project's public demo server

See broiler/ROUTING_PROVIDER.md before pointing production at a provider.

No error raised here carries the request's address: it holds the API key and
the coordinates, and errors are logged.

``osrm`` needs no key and is the default, pointed at the public demo server.
That server is rate-limited and explicitly not for production use — for real
traffic either self-host OSRM and set ROUTING_BASE_URL, or set a key and use
openrouteservice or google.
"""
from __future__ import annotations

import logging
import math
import re
import time
from dataclasses import dataclass, field

from django.conf import settings
from django.utils import timezone

from broiler.services import routing_control as control
from broiler.services.routing_errors import (RoutingBusyError, RoutingConfigError,  # noqa: F401
                                              RoutingError, RoutingLimitError,
                                              RoutingNoSegmentError, RoutingPointError,
                                              RoutingQuotaError, RoutingRequestTooLargeError,
                                              RoutingUnavailableError)

logger = logging.getLogger(__name__)

#: Providers charge per call and a filter bar invites re-planning the same day
#: over and over, so an identical question inside this window is answered from
#: the cache. Keyed on the exact coordinate list and mode, so it can only ever
#: return the answer to the question actually asked.
CACHE_SECONDS = 60 * 60


#: The host of the OSRM project's demo server: for development and testing.
PUBLIC_OSRM_HOST = "router.project-osrm.org"
#: How long to leave a provider alone after it says it has had enough.
COOL_OFF_SECONDS = 60
#: openrouteservice's hosted service. The old address (api.openrouteservice.org) was switched off
#: in 2026 and now answers "410 Deprecated HeiGIT API URL"; the same API lives at the new one.
#: Both count as the hosted, metered service, so the daily limit is still demanded for either.
ORS_HOSTED_URL = "https://api.heigit.org/openrouteservice"
ORS_HOSTED_HOSTS = ("api.heigit.org", "api.openrouteservice.org")


def _conf():
    return getattr(settings, "ROUTING", {}) or {}


def is_public_service(conf=None):
    """Whether these settings send requests to a public demo server."""
    conf = _conf() if conf is None else conf
    name = (conf.get("PROVIDER") or "osrm").strip().lower()
    base = (conf.get("BASE_URL") or "").strip().lower()
    return name == "osrm" and (not base or PUBLIC_OSRM_HOST in base)


#: Providers that bill, or hard-limit, by the call. Asking one of them needs a day's
#: limit above zero, set on purpose.
PAID_PROVIDERS = ("google", "openrouteservice")


def is_paid(conf=None):
    """Whether these settings point at a provider that bills or hard-limits by the call.

    Google always does. openrouteservice does unless ROUTING_BASE_URL points at a
    server of your own. OSRM and the ruler are not metered by anyone else.
    """
    conf = _conf() if conf is None else conf
    name = (conf.get("PROVIDER") or "osrm").strip().lower()
    if name not in PAID_PROVIDERS:
        return False
    base = (conf.get("BASE_URL") or "").strip().lower()
    return not (name == "openrouteservice" and base
                and not any(host in base for host in ORS_HOSTED_HOSTS))


def config_problems(conf=None):
    """Sentences naming what is wrong with the routing settings; empty when all is well.

    Run at start-up (broiler.E001) and again before every provider is built, so
    a paid provider can never be used without a day's limit set on purpose.
    """
    conf = _conf() if conf is None else conf
    name = (conf.get("PROVIDER") or "osrm").strip().lower()
    problems = []
    if name not in PROVIDERS:
        return [f"ROUTING_PROVIDER {name!r} is not one of: {', '.join(sorted(PROVIDERS))}."]
    base = (conf.get("BASE_URL") or "").strip()
    if base and not base.lower().startswith(("http://", "https://")):
        problems.append("ROUTING_BASE_URL (or OSRM_BASE_URL) must start with http:// or https://.")
    if is_paid(conf):
        if not conf.get("API_KEY"):
            problems.append(f"ROUTING_PROVIDER={name} needs an API key: set ROUTING_API_KEY.")
        specific = (conf.get("PROVIDER_LIMITS") or {}).get(name)
        limit = int(specific if specific is not None else (conf.get("DAILY_LIMIT") or 0))
        if limit <= 0:
            problems.append(
                f"ROUTING_PROVIDER={name} is a paid service, so ROUTING_DAILY_LIMIT must be "
                f"set above 0. Zero means unlimited, and a paid provider is never run "
                f"without a limit.")
        own = conf.get("USER_DAILY_UNITS")
        if own is not None and int(own) <= 0 and limit <= 0:
            problems.append("ROUTING_USER_DAILY_UNITS must be above 0 for a paid provider.")
    return problems


def _over_quota(provider):
    """The provider itself said it has had enough: leave it alone for a minute."""
    control.cache_set(control.cache_key("cooling", provider), {"cooling": True},
                      COOL_OFF_SECONDS)
    return RoutingQuotaError("The routing service's usage limit has been reached.")


def _cache_seconds():
    return int(_conf().get("CACHE_SECONDS") or CACHE_SECONDS)


def fingerprint():
    """Which provider answers, and from where, so a change of provider is never
    served the old one's answers. The key is not part of it."""
    conf = _conf()
    name = (conf.get("PROVIDER") or "osrm").strip().lower()
    base = (conf.get("BASE_URL") or "").strip().lower().rstrip("/")
    return f"{name}@{base or 'default'}"


def _timeout():
    """Seconds to wait for an answer (8 unless ROUTING_TIMEOUT says otherwise)."""
    return float(_conf().get("TIMEOUT") or control.DEFAULTS["TIMEOUT"])


def _send(provider, method, url, units=1, timeout=None, **kwargs):
    """Make one provider call, safely. Every provider goes through here.

    Order: provider paused? -> a routing slot on this worker -> units reserved
    (the login's, and the day's) -> the call, with a connect timeout, a read
    timeout and at most one retry of a connection failure, a 404 or a 502-504 -> the
    units handed back if no answer ever came.

    Returns the ``requests`` response; the caller reads what it means. Quota and
    validation answers (429 and other 4xx) are never retried, and are not refunded: the
    provider did answer.
    """
    import requests

    if control.cache_get(control.cache_key("cooling", provider)):
        raise RoutingQuotaError("The routing service asked us to wait. Try again shortly.")
    control.check_breaker(provider)
    timeout = float(timeout or _timeout())
    connect = min(float(_conf().get("CONNECT_TIMEOUT") or control.DEFAULTS["CONNECT_TIMEOUT"]),
                  timeout)
    retries = int(_conf().get("RETRIES") if _conf().get("RETRIES") is not None
                  else control.DEFAULTS["RETRIES"])
    send = requests.post if method == "POST" else requests.get
    with control.slot():
        reservation = control.reserve(provider, units)
        failure = None
        try:
            for attempt in range(retries + 1):
                control.within_budget()
                try:
                    response = send(url, timeout=(connect, timeout), **kwargs)
                except (requests.ConnectTimeout, requests.ConnectionError):
                    failure = "The routing service could not be reached."
                except requests.Timeout:
                    # It was given the whole wait and used it; asking again doubles that.
                    failure = f"The routing service did not answer within {timeout:g} seconds."
                    break
                except requests.RequestException:
                    failure = "The routing service could not be reached."
                    break
                else:
                    if response.status_code in (502, 503, 504):
                        failure = "The routing service is having trouble right now."
                    elif response.status_code == 404:
                        # OSRM itself never answers 404 to a route request, so this is the
                        # server or proxy in front of it not being ready (a restart, a
                        # deploy): worth one more try before the answer becomes an estimate.
                        failure = "The routing service refused the request (404)."
                    else:
                        control.record_success(provider)
                        return response
                if attempt < retries:
                    time.sleep(control.backoff(attempt))
        except RoutingError:
            reservation.refund()
            raise
        reservation.refund()
        control.record_failure(provider)
        raise RoutingUnavailableError(failure or "The routing service could not be reached.")


def _decoded(response):
    try:
        return response.json()
    except ValueError:
        raise RoutingError("The routing service sent an unreadable reply.") from None


# ---- positions and snapping ---------------------------------------------------
#
# A router answers "Ok" for a point that is nowhere near a road: it moves the point
# to the closest road however far away that is (a Mumbai destination was "found" on
# a road 805 km from where it was asked about). So neither HTTP 200 nor code "Ok" is
# trusted. Every position is checked before it is sent, and the distance each one
# was moved by is checked in the answer.

def _bbox():
    """(south, west, north, east) of the country served, or None when switched off."""
    try:
        south, west, north, east = (float(v) for v in str(control.conf("BBOX")).split(","))
    except (TypeError, ValueError):
        return None
    return south, west, north, east


def coverage_box():
    """``[south, west, north, east]`` of the area the router serves, or None.

    Read-only: the same BBOX setting ``validate_point`` enforces, offered to the
    map screens so they can leave a position the router would refuse (a swapped or
    wildly wrong pin) out of the view they frame, instead of zooming out to it.
    """
    box = _bbox()
    return list(box) if box else None


def point_name(index, count):
    """How a position is named in a sentence: the start, a stop, the destination."""
    if index == 0:
        return "The start point"
    if index == count - 1:
        return "The destination"
    return f"Stop {index}"


def validate_point(point, name="This position"):
    """``(lat, lng)`` as floats, or RoutingPointError saying what is wrong with it.

    Latitude comes first everywhere in this ERP and longitude first in OSRM, so a
    swap is the commonest mistake: a pair that is only valid the other way round is
    named as swapped, not just refused.
    """
    try:
        lat, lng = float(point[0]), float(point[1])
    except (TypeError, ValueError, IndexError):
        raise RoutingPointError(f"{name} is not a usable position.") from None
    if not (math.isfinite(lat) and math.isfinite(lng)
            and -90 <= lat <= 90 and -180 <= lng <= 180):
        raise RoutingPointError(f"{name} is not a valid latitude and longitude.")
    if lat == 0 and lng == 0:
        raise RoutingPointError(f"{name} is not a usable position (0, 0).")
    box = _bbox()
    if box:
        south, west, north, east = box
        if not (south <= lat <= north and west <= lng <= east):
            if south <= lng <= north and west <= lat <= east:
                raise RoutingPointError(
                    f"{name} looks like latitude and longitude the wrong way round.")
            raise RoutingPointError(f"{name} is outside the area the routing service covers.")
    return lat, lng


def validate_points(points):
    """Every position checked; the list as ``[(lat, lng), ...]``."""
    points = list(points)
    return [validate_point(p, point_name(i, len(points))) for i, p in enumerate(points)]


def snap_status(metres):
    """ok / warning / review / rejected for a position moved ``metres`` to reach a road."""
    if metres is None:
        return "unknown"
    if metres > control.conf("SNAP_REJECT_M"):
        return "rejected"
    if metres > control.conf("SNAP_REVIEW_M"):
        return "review"
    if metres > control.conf("SNAP_WARN_M"):
        return "warning"
    return "ok"


def _snaps(points, waypoints):
    """What the router did to each position, from the waypoints it sent back.

    ``[{"snap_m": int, "status": str, "snapped": [lat, lng]}]``, one per position.
    The distance is measured here, between the position asked about and the one the
    router returned, and not simply taken from the reply. Empty if the reply carried
    no waypoints (a real OSRM always does).
    """
    if not isinstance(waypoints, list) or len(waypoints) != len(points):
        if waypoints is not None:
            logger.warning("routing reply had %s waypoints for %s positions",
                           len(waypoints) if isinstance(waypoints, list) else "no", len(points))
        return []
    out = []
    for point, waypoint in zip(points, waypoints):
        waypoint = waypoint if isinstance(waypoint, dict) else {}
        snapped, metres = None, None
        try:
            lng, lat = waypoint["location"]
            snapped = (float(lat), float(lng))
            metres = haversine_km(point, snapped) * 1000.0
        except (KeyError, TypeError, ValueError):
            try:
                metres = float(waypoint["distance"])
            except (KeyError, TypeError, ValueError):
                metres = None
        out.append({"snap_m": None if metres is None else int(round(metres)),
                    "status": snap_status(metres),
                    "snapped": None if snapped is None else [round(snapped[0], 6),
                                                              round(snapped[1], 6)]})
    return out


def snap_note(snap, name="This position"):
    """A sentence fit for the screen for a position that was moved noticeably; else ''."""
    if not snap:
        return ""
    metres, status = snap.get("snap_m"), snap.get("status")
    if status == "warning":
        return (f"{name} is {metres} m from the nearest road, so the road distance "
                f"may be a little off.")
    if status == "review":
        return (f"{name} is {metres} m from the nearest road. Check its position, or "
                f"whether the road to it is missing from the map: this distance is "
                f"not verified.")
    if status == "rejected" and metres is None:
        return (f"{name} is not near any road the routing map knows, so it is wrongly placed "
                f"or outside the map. No road distance was given.")
    if status == "rejected":
        far = f"{metres / 1000:.0f} km" if metres >= 10000 else f"{metres} m"
        return (f"{name} is {far} from the nearest road the routing map knows, so it is "
                f"wrongly placed or outside the map. No road distance was given.")
    return ""


def _refuse_far(snaps, count):
    """Raise for the first position the router moved too far to be believed."""
    for index, snap in enumerate(snaps):
        if snap["status"] == "rejected":
            raise RoutingPointError(snap_note(snap, point_name(index, count)))


@dataclass
class Leg:
    """One hop, from one stop to the next."""

    distance_km: float = 0.0
    minutes: int = 0


@dataclass
class RouteResult:
    """What a provider came back with.

    ``order`` is the sequence the stops should be visited in, as indices into
    the waypoint list that was asked about — the optimiser's answer, or simply
    0..n when the caller asked for the order it gave.
    """

    legs: list = field(default_factory=list)
    order: list = field(default_factory=list)
    geometry: object = None
    provider: str = ""
    basis: str = "road"
    #: The main roads taken, where the provider names them.
    summary: str = ""
    #: When the figures were worked out, which a cached answer keeps.
    calculated_at: str = ""
    #: None of the providers here is asked for live traffic.
    traffic: str = "none"
    #: Why the answer is an estimate, when it is one: a sentence for the screen.
    note: str = ""
    #: What the router did to each position (see _snaps); empty for an estimate.
    snaps: list = field(default_factory=list)

    def to_json(self) -> dict:
        """A form that can be kept in the shared cache and rebuilt exactly."""
        return {"legs": [{"distance_km": l.distance_km, "minutes": l.minutes}
                         for l in self.legs],
                "order": list(self.order), "geometry": self.geometry,
                "provider": self.provider, "basis": self.basis, "summary": self.summary,
                "calculated_at": self.calculated_at, "traffic": self.traffic,
                "note": self.note, "snaps": list(self.snaps)}

    @classmethod
    def from_json(cls, data: dict) -> "RouteResult":
        legs = [Leg(distance_km=l["distance_km"], minutes=l["minutes"])
                for l in data.get("legs", [])]
        return cls(legs=legs, order=list(data.get("order", [])), geometry=data.get("geometry"),
                   provider=data.get("provider", ""), basis=data.get("basis", "road"),
                   summary=data.get("summary", ""),
                   calculated_at=data.get("calculated_at", ""),
                   traffic=data.get("traffic", "none"), note=data.get("note", ""),
                   snaps=list(data.get("snaps") or []))

    @property
    def distance_km(self) -> float:
        return round(sum(leg.distance_km for leg in self.legs), 2)

    @property
    def minutes(self) -> int:
        return int(sum(leg.minutes for leg in self.legs))


#: Stands in for "no road" where a distance table has to be sorted or added up.
UNREACHABLE = 1_000_000


def haversine_km(a, b) -> float:
    """Great-circle kilometres between two (lat, lng) pairs.

    Used for the fallback and for sanity checks, never presented as a driving
    distance without the accompanying ``basis`` saying what it is.
    """
    lat1, lng1 = float(a[0]), float(a[1])
    lat2, lng2 = float(b[0]), float(b[1])
    radius = 6371.0088
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    h = (math.sin(dlat / 2) ** 2
         + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2))
         * math.sin(dlng / 2) ** 2)
    return round(2 * radius * math.asin(math.sqrt(h)), 3)


def _cells(raw, divisor, places):
    """A provider's table in our units, keeping "no road" as None rather than 0."""
    out = []
    for row in raw or []:
        values = [None if v is None else round(v / divisor, places) for v in row]
        out.append(values if places else [None if v is None else int(v) for v in values])
    return out


class BaseProvider:
    """What every provider has to be able to do.

    Two questions, because route optimisation needs both: "how long is this
    exact round" and "how far is everything from everything", the second being
    what an ordering algorithm works over.
    """

    name = "base"
    basis = "road"
    #: The route choices this provider can really honour. A screen offers these
    #: and no others.
    preferences = ("fastest",)
    #: The most origins and destinations one ``table`` call may carry between
    #: them, and the most cells.
    table_points = 100
    table_cells = 2500

    def route(self, points, mode="distance"):
        raise NotImplementedError

    def route_with(self, points, preference="fastest"):
        """``route`` honouring one of :attr:`preferences`."""
        if preference not in self.preferences:
            raise RoutingError(f"This routing provider cannot do {preference!r}.")
        return self.route(points)

    def table(self, origins, destinations):
        """``(km, minutes)``, each ``[origin][destination]``, None where there is no road."""
        raise NotImplementedError

    def table_detail(self, origins, destinations):
        """``table`` plus what the router did to each position.

        ``{"km", "minutes", "origin_snaps", "destination_snaps"}``; the snap lists
        are empty for a provider that does not report them.
        """
        km, minutes = self.table(origins, destinations)
        return {"km": km, "minutes": minutes, "origin_snaps": [], "destination_snaps": []}

    def matrix(self, points, mode="distance"):
        raise NotImplementedError


class StraightLineProvider(BaseProvider):
    """No network, no provider, no road: pins joined by ruler.

    Here so the module still works when routing is unconfigured or the
    provider is down — a planner that shows nothing at all is less useful than
    one that shows an order and admits its kilometres are estimates. Every
    answer is stamped ``basis="straight"`` and the UI is expected to say so.

    The road factor is the usual rule of thumb: real roads run about a fifth
    longer than the crow flies. It makes the estimate less wrong, not right.
    """

    name = "straight"
    basis = "straight"
    preferences = ()
    ROAD_FACTOR = 1.2
    AVERAGE_KMPH = 40.0

    def _leg(self, a, b) -> Leg:
        km = round(haversine_km(a, b) * self.ROAD_FACTOR, 2)
        return Leg(distance_km=km, minutes=int(round(km / self.AVERAGE_KMPH * 60)))

    def route(self, points, mode="distance"):
        legs = [self._leg(points[i], points[i + 1]) for i in range(len(points) - 1)]
        return RouteResult(legs=legs, order=list(range(len(points))),
                           geometry={"type": "points",
                                     "coordinates": [[p[0], p[1]] for p in points]},
                           provider=self.name, basis=self.basis)

    def route_with(self, points, preference="fastest"):
        return self.route(points)

    def table(self, origins, destinations):
        legs = [[self._leg(a, b) for b in destinations] for a in origins]
        return ([[leg.distance_km for leg in row] for row in legs],
                [[leg.minutes for leg in row] for row in legs])

    def matrix(self, points, mode="distance"):
        return [[self._leg(a, b).distance_km if mode == "distance"
                 else self._leg(a, b).minutes
                 for b in points] for a in points]


class OSRMProvider(BaseProvider):
    """Open Source Routing Machine — the default, and free of keys.

    The public demo server is rate limited and the project asks that it not be
    used for production traffic; point ROUTING_BASE_URL at your own instance
    when this stops being a pilot.
    """

    name = "osrm"

    def __init__(self, base_url=None, timeout=None):
        self.base_url = (base_url or "https://router.project-osrm.org").rstrip("/")
        self.timeout = timeout or _timeout()

    def _coords(self, points):
        # OSRM takes lng,lat — the opposite order to everything else here,
        # which is the single most common way to end up routing through the
        # Indian Ocean. Every position is checked first, so a swapped or absurd
        # pair is refused here and never reaches the router.
        points = validate_points(points)
        return ";".join(f"{lng:.6f},{lat:.6f}" for lat, lng in points)

    #: OSRM's own error codes, in a sentence for the screen. A position that cannot be
    #: used is the data's fault (RoutingPointError: no estimate is shown in its place);
    #: anything else is the service's.
    _POINT_CODES = {
        "NoSegment": "A position is not near any road the routing map knows. "
                     "Check it, or move it nearer a road.",
        "NoRoute": "The routing map has no road route between these points.",
        "InvalidValue": "A position is not a valid coordinate.",
    }

    @staticmethod
    def _coordinate_index(message):
        """The position OSRM named ("... for coordinate 3"), or None if it did not say."""
        found = re.search(r"coordinate (\d+)", message or "")
        return int(found.group(1)) if found else None

    def _error(self, code, status, message=None):
        if code == "NoSegment":
            return RoutingNoSegmentError(self._POINT_CODES[code],
                                         self._coordinate_index(message))
        if code in self._POINT_CODES:
            return RoutingPointError(self._POINT_CODES[code])
        logger.warning("OSRM answered http %s code %s: %s", status, code, message)
        if code == "TooBig":
            return RoutingError("That is more points than the routing service takes at once.")
        if code in ("InvalidQuery", "InvalidOptions", "InvalidUrl"):
            return RoutingError("The routing service did not understand the request.")
        return RoutingError(message or "The routing service could not build a route.")

    def _get(self, url, params, units=1):
        response = _send(self.name, "GET", url, units, self.timeout, params=params)
        if response.status_code == 429:
            raise _over_quota(self.name)
        if response.status_code != 200:
            # OSRM reports a bad query as http 400 with {"code": ..., "message": ...}.
            try:
                body = response.json()
            except ValueError:
                body = None
            if response.status_code == 400 and isinstance(body, dict) and body.get("code"):
                raise self._error(body["code"], 400, body.get("message"))
            raise RoutingError(
                f"The routing service refused the request ({response.status_code}).")
        data = _decoded(response)
        if not isinstance(data, dict):
            raise RoutingError("The routing service sent an unreadable reply.")
        if data.get("code") != "Ok":
            raise self._error(data.get("code"), 200, data.get("message"))
        return data

    def _route(self, points, params):
        data = self._get(f"{self.base_url}/route/v1/driving/{self._coords(points)}", params)
        snaps = _snaps(points, data.get("waypoints"))
        _refuse_far(snaps, len(points))
        route = data["routes"][0]
        legs = [Leg(distance_km=round(leg["distance"] / 1000.0, 2),
                    minutes=int(round(leg["duration"] / 60.0)))
                for leg in route.get("legs", [])]
        return route, legs, snaps

    def route(self, points, mode="distance"):
        route, legs, snaps = self._route(points, {"overview": "full", "geometries": "polyline",
                                                  "steps": "false", "annotations": "false"})
        return RouteResult(legs=legs, order=list(range(len(points))),
                           geometry={"type": "polyline",
                                     "encoded": route.get("geometry")},
                           provider=self.name, basis=self.basis, snaps=snaps)

    def matrix(self, points, mode="distance"):
        annotation = "duration" if mode == "time" else "distance"
        data = self._get(f"{self.base_url}/table/v1/driving/{self._coords(points)}",
                         {"annotations": annotation}, units=len(points) ** 2)
        raw = data.get("distances" if annotation == "distance" else "durations") or []
        # A pair with no road is a very long way, not a free one: 0 here would make
        # the ordering think an unreachable farm is the closest.
        if annotation == "distance":
            return [[UNREACHABLE if v is None else round(v / 1000.0, 3) for v in row]
                    for row in raw]
        return [[UNREACHABLE if v is None else int(round(v / 60.0)) for v in row]
                for row in raw]

    def route_with(self, points, preference="fastest"):
        if preference not in self.preferences:
            raise RoutingError(f"This routing provider cannot do {preference!r}.")
        route, legs, snaps = self._route(points, {"overview": "full", "geometries": "polyline",
                                                  "steps": "true"})
        return RouteResult(
            legs=legs, order=list(range(len(points))),
            geometry={"type": "polyline", "encoded": route.get("geometry")},
            provider=self.name, basis=self.basis, snaps=snaps,
            summary="; ".join(leg["summary"] for leg in route.get("legs", [])
                              if leg.get("summary")))

    #: How many destinations one table may drop for having no road segment before giving up.
    MAX_UNSNAPPABLE = 5

    def table_detail(self, origins, destinations):
        """One table, in which a destination the router cannot place does not sink the rest.

        OSRM answers "NoSegment" for the whole request and names the first position it
        could not place. A destination is left out and asked about no more: its column
        reads "no road" with a rejected snap, so the screen names that farm, and every
        other farm keeps the figure the router measured. A pickup point it cannot place
        is still an error, named. Each retry is a real call and is charged as one.
        """
        live = list(range(len(destinations)))
        dropped = []
        while True:
            try:
                detail = (self._table_once(origins, [destinations[j] for j in live])
                          if live else None)
                break
            except RoutingNoSegmentError as exc:
                at = exc.index
                if at is None or len(dropped) >= self.MAX_UNSNAPPABLE:
                    raise
                if at < len(origins):
                    raise RoutingNoSegmentError(
                        "A pickup point is not near any road the routing map knows. "
                        "Check it, or move it nearer a road." if len(origins) == 1 else
                        f"Pickup point {at + 1} is not near any road the routing map knows. "
                        f"Check it, or move it nearer a road.", at) from None
                if at - len(origins) >= len(live):
                    raise
                dropped.append(live.pop(at - len(origins)))
        if not dropped:
            return detail
        gap = {"snap_m": None, "status": "rejected", "snapped": None, "name": ""}
        km = [[None] * len(destinations) for _ in origins]
        minutes = [[None] * len(destinations) for _ in origins]
        snaps = [dict(gap) for _ in destinations]
        if detail:
            for row, (part_km, part_min) in enumerate(zip(detail["km"], detail["minutes"])):
                for place, j in enumerate(live):
                    km[row][j], minutes[row][j] = part_km[place], part_min[place]
            for place, j in enumerate(live):
                if place < len(detail["destination_snaps"]):
                    snaps[j] = detail["destination_snaps"][place]
        return {"km": km, "minutes": minutes,
                "origin_snaps": detail["origin_snaps"] if detail else [],
                "destination_snaps": snaps}

    def _table_once(self, origins, destinations):
        points = list(origins) + list(destinations)
        first = len(origins)
        data = self._get(
            f"{self.base_url}/table/v1/driving/{self._coords(points)}",
            {"annotations": "distance,duration",
             "sources": ";".join(str(i) for i in range(first)),
             "destinations": ";".join(str(i) for i in range(first, len(points)))},
            units=len(origins) * len(destinations))
        km = _cells(data.get("distances"), 1000.0, 3)
        minutes = _cells(data.get("durations"), 60.0, 0)
        origin_snaps = _snaps(origins, data.get("sources"))
        destination_snaps = _snaps(destinations, data.get("destinations"))
        # A position moved too far to be believed has no usable road distance: its
        # row or column reads "no road" instead of a figure measured from somewhere else.
        for i, snap in enumerate(origin_snaps):
            if snap["status"] == "rejected" and i < len(km):
                km[i] = [None] * len(km[i])
                minutes[i] = [None] * len(minutes[i])
        for j, snap in enumerate(destination_snaps):
            if snap["status"] == "rejected":
                for row_km, row_min in zip(km, minutes):
                    if j < len(row_km):
                        row_km[j] = row_min[j] = None
        return {"km": km, "minutes": minutes,
                "origin_snaps": origin_snaps, "destination_snaps": destination_snaps}

    def table(self, origins, destinations):
        detail = self.table_detail(origins, destinations)
        return detail["km"], detail["minutes"]

    def nearest(self, point):
        """The road OSRM would put one position on, for checking a position (not a route).

        ``{"snap_m", "status", "snapped", "name"}``. Does not refuse a far snap: the
        caller is asking how far it is.
        """
        data = self._get(f"{self.base_url}/nearest/v1/driving/{self._coords([point])}",
                         {"number": 1})
        found = (data.get("waypoints") or [{}])[0]
        snap = (_snaps([validate_point(point)], [found]) or [{"snap_m": None,
                                                              "status": "unknown",
                                                              "snapped": None}])[0]
        return {**snap, "name": found.get("name") or ""}

    def trip(self, points, mode="distance", roundtrip=True):
        """OSRM's own travelling-salesman endpoint.

        This is a heuristic (nearest-neighbour insertion with improvement), not a
        proof of the shortest tour, so a screen must not call its order "the
        shortest" or "optimal". ``source`` is pinned to the first point: the day
        starts at the office, not wherever the solver finds convenient.
        """
        if not roundtrip:
            # OSRM can only do a one-way trip by pinning the last point as the
            # end, which here is just whichever farm was ticked last. Refused,
            # so the order is worked out over the distance matrix instead.
            raise RoutingError("A one-way order is worked out from the distance table.")
        data = self._get(f"{self.base_url}/trip/v1/driving/{self._coords(points)}",
                         {"source": "first", "roundtrip": "true" if roundtrip else "false",
                          "destination": "last" if not roundtrip else None,
                          "overview": "full", "geometries": "polyline"})
        trip = data["trips"][0]
        # The waypoints come back in the order they were asked about, each saying
        # where in the tour it was put, so the snaps line up with ``points``.
        snaps = _snaps(points, data.get("waypoints"))
        _refuse_far(snaps, len(points))
        # waypoint_index is the position in the optimised tour; invert it so the
        # caller gets "visit these original points in this order".
        ordered = [None] * len(data["waypoints"])
        for original, position in enumerate(w["waypoint_index"] for w in data["waypoints"]):
            ordered[position] = original
        legs = [Leg(distance_km=round(leg["distance"] / 1000.0, 2),
                    minutes=int(round(leg["duration"] / 60.0)))
                for leg in trip.get("legs", [])]
        return RouteResult(legs=legs, order=[i for i in ordered if i is not None],
                           geometry={"type": "polyline", "encoded": trip.get("geometry")},
                           provider=self.name, basis=self.basis, snaps=snaps)


class OpenRouteServiceProvider(BaseProvider):
    """openrouteservice.org — needs ROUTING_API_KEY; generous free tier."""

    name = "openrouteservice"
    preferences = ("fastest", "shortest", "avoid_tolls", "avoid_highways")

    def __init__(self, api_key, base_url=None, timeout=None):
        self.api_key = api_key
        self.base_url = (base_url or ORS_HOSTED_URL).rstrip("/")
        self.timeout = timeout or _timeout()

    def _post(self, path, payload, units=1):
        response = _send(self.name, "POST", f"{self.base_url}{path}", units, self.timeout,
                         json=payload,
                         headers={"Authorization": self.api_key,
                                  "Content-Type": "application/json"})
        if response.status_code == 401:
            raise RoutingError("The routing service rejected the API key.")
        if response.status_code == 429:
            raise _over_quota(self.name)
        if response.status_code != 200:
            raise RoutingError(
                f"The routing service refused the request ({response.status_code}).")
        return _decoded(response)

    def route_with(self, points, preference="fastest"):
        options = {"fastest": {},
                   "shortest": {"preference": "shortest"},
                   "avoid_tolls": {"options": {"avoid_features": ["tollways"]}},
                   "avoid_highways": {"options": {"avoid_features": ["highways"]}}}
        if preference not in options:
            raise RoutingError(f"This routing provider cannot do {preference!r}.")
        return self.route(points, extra=options[preference])

    def table(self, origins, destinations):
        points = list(origins) + list(destinations)
        first = len(origins)
        data = self._post("/v2/matrix/driving-car",
                          {"locations": [[float(p[1]), float(p[0])] for p in points],
                           "sources": list(range(first)),
                           "destinations": list(range(first, len(points))),
                           "metrics": ["distance", "duration"], "units": "km"},
                          units=len(origins) * len(destinations))
        return (_cells(data.get("distances"), 1.0, 3),
                _cells(data.get("durations"), 60.0, 0))

    def route(self, points, mode="distance", extra=None):
        data = self._post("/v2/directions/driving-car/geojson",
                          {"coordinates": [[float(p[1]), float(p[0])] for p in points],
                           **(extra or {})})
        feature = data["features"][0]
        segments = feature["properties"].get("segments", [])
        legs = [Leg(distance_km=round(s["distance"] / 1000.0, 2),
                    minutes=int(round(s["duration"] / 60.0))) for s in segments]
        return RouteResult(legs=legs, order=list(range(len(points))),
                           geometry={"type": "geojson",
                                     "coordinates": feature["geometry"]["coordinates"]},
                           provider=self.name, basis=self.basis)

    def matrix(self, points, mode="distance"):
        metric = "duration" if mode == "time" else "distance"
        data = self._post("/v2/matrix/driving-car",
                          {"locations": [[float(p[1]), float(p[0])] for p in points],
                           "metrics": [metric], "units": "km"},
                          units=len(points) ** 2)
        raw = data.get("distances" if metric == "distance" else "durations") or []
        # null is "no route found", which is not 0: a real zero stays 0.
        if metric == "distance":
            return [[UNREACHABLE if v is None else round(v, 3) for v in row] for row in raw]
        return [[UNREACHABLE if v is None else int(round(v / 60.0)) for v in row]
                for row in raw]


class GoogleProvider(BaseProvider):
    """Google Directions / Distance Matrix — needs ROUTING_API_KEY.

    The key is used server-side only. It must never reach the browser: a key
    in page source is a key on somebody else's bill.
    """

    name = "google"
    preferences = ("fastest", "avoid_tolls", "avoid_highways")
    table_points = 26
    table_cells = 100

    def __init__(self, api_key, base_url=None, timeout=None):
        self.api_key = api_key
        self.base_url = (base_url or "https://maps.googleapis.com/maps/api").rstrip("/")
        self.timeout = timeout or _timeout()

    def _get(self, path, params, units=1):
        params = {**params, "key": self.api_key}
        response = _send(self.name, "GET", f"{self.base_url}{path}", units, self.timeout,
                         params=params)
        if response.status_code == 429:
            raise _over_quota(self.name)
        data = _decoded(response) if response.content else {}
        status = data.get("status")
        if status in ("OVER_QUERY_LIMIT", "OVER_DAILY_LIMIT"):
            raise _over_quota(self.name)
        if status == "REQUEST_DENIED":
            raise RoutingError("The routing service rejected the API key.")
        if status not in ("OK", "ZERO_RESULTS"):
            raise RoutingError(data.get("error_message")
                               or "The routing service could not build a route.")
        return data

    @staticmethod
    def _point(p):
        return f"{float(p[0])},{float(p[1])}"

    def route_with(self, points, preference="fastest"):
        avoid = {"fastest": None, "avoid_tolls": "tolls", "avoid_highways": "highways"}
        if preference not in avoid:
            raise RoutingError(f"This routing provider cannot do {preference!r}.")
        return self.route(points, avoid=avoid[preference])

    def table(self, origins, destinations):
        data = self._get("/distancematrix/json",
                         {"origins": "|".join(self._point(p) for p in origins),
                          "destinations": "|".join(self._point(p) for p in destinations)},
                         units=len(origins) * len(destinations))
        km, minutes = [], []
        for row in data.get("rows", []):
            cells = [e if e.get("status") == "OK" else None for e in row.get("elements", [])]
            km.append([None if e is None else round(e["distance"]["value"] / 1000.0, 3)
                       for e in cells])
            minutes.append([None if e is None else int(round(e["duration"]["value"] / 60.0))
                            for e in cells])
        return km, minutes

    def route(self, points, mode="distance", avoid=None):
        waypoints = points[1:-1]
        params = {"origin": self._point(points[0]),
                  "destination": self._point(points[-1])}
        if avoid:
            params["avoid"] = avoid
        if waypoints:
            params["waypoints"] = "|".join(self._point(p) for p in waypoints)
        data = self._get("/directions/json", params)
        routes = data.get("routes") or []
        if not routes:
            # ZERO_RESULTS: Google answered, and there is no road route. That is the
            # positions, not the service, so no estimate may stand in for it.
            raise RoutingPointError("The routing map has no road route between these points.")
        legs = [Leg(distance_km=round(leg["distance"]["value"] / 1000.0, 2),
                    minutes=int(round(leg["duration"]["value"] / 60.0)))
                for leg in routes[0].get("legs", [])]
        return RouteResult(legs=legs, order=list(range(len(points))),
                           geometry={"type": "polyline",
                                     "encoded": routes[0]["overview_polyline"]["points"]},
                           provider=self.name, basis=self.basis,
                           summary=routes[0].get("summary") or "")

    def matrix(self, points, mode="distance"):
        # One request takes 25 origins, 25 destinations and 100 cells, so the
        # square is asked for in pieces.
        wide = min(25, len(points))
        deep = max(1, 100 // wide)
        out = []
        for top in range(0, len(points), deep):
            rows = points[top:top + deep]
            joined = [[] for _ in rows]
            for left in range(0, len(points), wide):
                km, minutes = self.table(rows, points[left:left + wide])
                part = minutes if mode == "time" else km
                if len(part) != len(rows):
                    raise RoutingError("The routing service sent an incomplete table.")
                for i, values in enumerate(part):
                    # No road is a very long way, never a free one (0 would sort it first).
                    joined[i] += [UNREACHABLE if v is None else v for v in values]
            out += joined
        return out


PROVIDERS = {
    "osrm": OSRMProvider,
    "openrouteservice": OpenRouteServiceProvider,
    "google": GoogleProvider,
    "straight": StraightLineProvider,
}


def get_provider(name=None):
    """The configured provider, built from settings.

    An unknown name is a configuration mistake worth failing loudly on rather
    than quietly routing by ruler for a year.
    """
    conf = getattr(settings, "ROUTING", {}) or {}
    name = (name or conf.get("PROVIDER") or "osrm").strip().lower()
    if name not in PROVIDERS:
        raise RoutingError(f"Unknown routing provider {name!r}. "
                           f"Set ROUTING_PROVIDER to one of: "
                           f"{', '.join(sorted(PROVIDERS))}.")
    problems = config_problems({**conf, "PROVIDER": name})
    if problems:
        raise RoutingConfigError(
            "Routing is switched off because of its settings: " + " ".join(problems))
    timeout = float(conf.get("TIMEOUT") or control.DEFAULTS["TIMEOUT"])
    key = conf.get("API_KEY") or ""
    base = conf.get("BASE_URL") or None
    if name == "straight":
        return StraightLineProvider()
    if (not conf.get("ALLOW_PUBLIC_SERVICE", True)
            and is_public_service({**conf, "PROVIDER": name})):
        # Read by the people using the Finder, on the website and the phone, so no setting names here:
        # the deployment check (broiler/checks.py) tells the administrator exactly what to set.
        raise RoutingError("The public routing service is switched off on this server, so road routes "
                           "are not available yet. Ask your administrator to set up road routing.")
    if name == "osrm":
        return OSRMProvider(base_url=base, timeout=timeout)
    if not key:
        raise RoutingError(f"{name} needs an API key. Set ROUTING_API_KEY.")
    return PROVIDERS[name](api_key=key, base_url=base, timeout=timeout)


class RouteService:
    """The one way anything in this ERP asks about roads.

    ``calculate`` is the whole interface: give it an ordered list of points
    and it measures that round; ask it to optimise and it also decides the
    order. Callers never see a provider, a URL or a key.
    """

    def __init__(self, provider=None, allow_fallback=None):
        self._provider = provider
        conf = getattr(settings, "ROUTING", {}) or {}
        self.allow_fallback = (conf.get("ALLOW_STRAIGHT_LINE_FALLBACK", True)
                               if allow_fallback is None else allow_fallback)

    @property
    def provider(self):
        if self._provider is None:
            self._provider = get_provider()
        return self._provider

    # ---- caching ------------------------------------------------------------

    @staticmethod
    def _cache_key(kind, points, mode, extra=""):
        pins = "|".join(f"{float(p[0]):.5f},{float(p[1]):.5f}" for p in points)
        return control.cache_key("route", fingerprint(), kind, mode, extra, pins)

    # ---- the interface ------------------------------------------------------

    def calculate(self, points, mode="distance", optimise=False, roundtrip=True):
        """Measure a round, and order it if asked.

        ``points`` is [(lat, lng), ...] with the start first. Returns a
        :class:`RouteResult` whose ``basis`` says whether the kilometres came
        off a road network or a ruler.
        """
        if len(list(points)) < 2:
            raise RoutingError("A route needs at least a start and one stop.")
        # A swapped, impossible or out-of-area position is refused here, before any
        # provider is asked and before a ruler could be used in its place.
        points = validate_points(points)
        limit = int((getattr(settings, "ROUTING", {}) or {}).get("MAX_WAYPOINTS") or 25)
        # The drive back to the start is not another stop.
        stops = len(points) - (1 if len(points) > 2 and points[-1] == points[0] else 0)
        if stops > limit:
            raise RoutingError(
                f"A route can take {limit} stops at a time; this one has "
                f"{stops}. Plan it as two rounds.")

        key = self._cache_key("route", points, mode, f"{optimise}:{roundtrip}")

        def work(refused=None):
            try:
                if refused is not None:
                    raise refused     # no routing place to spare: go straight to the estimate
                result = (self._optimised(points, mode, roundtrip) if optimise
                          else self.provider.route(points, mode))
            except RoutingPointError:
                raise                 # the data is wrong: an estimate would only hide it
            except (RoutingError, KeyError, IndexError, ValueError) as exc:
                if not self.allow_fallback:
                    if isinstance(exc, RoutingError):
                        raise
                    raise RoutingError("The routing service sent an unreadable reply.") from None
                # Estimated, and labelled as such all the way up to the screen.
                logger.warning("routing provider failed; falling back to straight line",
                               exc_info=True)
                fallback = StraightLineProvider()
                result = (self._optimised(points, mode, roundtrip, provider=fallback)
                          if optimise else fallback.route(points, mode))
                result.note = (str(exc) if isinstance(exc, RoutingError)
                               else "The routing service sent an unreadable reply.")
            result.calculated_at = timezone.now().isoformat()
            return result

        # Only a road answer is kept. An estimate is not: the next ask should try
        # the roads again, and must never be handed this one as if it were a road.
        result, _cached = control.remembered(
            key, lambda r: (control.conf("TRAFFIC_CACHE_SECONDS") if r.traffic != "none"
                            else _cache_seconds()),
            work, keep=lambda r: r.basis == "road",
            dump=RouteResult.to_json, load=RouteResult.from_json, busy=work)
        return result

    # ---- ordering -----------------------------------------------------------

    def _optimised(self, points, mode, roundtrip, provider=None):
        """Decide the visiting order, then measure the round it implies.

        The provider's own solver is asked first — OSRM has one and it beats
        anything approximated here. Otherwise the order is worked out over the
        provider's distance *matrix*, which is still road distance: the
        approximation is in the ordering, never in the kilometres.
        """
        provider = provider or self.provider
        if hasattr(provider, "trip"):
            try:
                result = provider.trip(points, mode=mode, roundtrip=roundtrip)
                if result.order:
                    return result
            except RoutingError:
                logger.info("provider trip endpoint unavailable; ordering locally")

        matrix = provider.matrix(points, mode)
        order = _nearest_neighbour(matrix)
        order = _two_opt(order, matrix)
        ordered_points = [points[i] for i in order]
        if roundtrip:
            ordered_points = ordered_points + [points[0]]
        result = provider.route(ordered_points, mode)
        result.order = order + ([0] if roundtrip else [])
        # The provider reported its snaps in the order driven; hand them back in the
        # order the points were asked about, as the trip endpoint does.
        if len(result.snaps) == len(ordered_points):
            aligned = [None] * len(points)
            for position, point_index in enumerate(order):
                aligned[point_index] = result.snaps[position]
            result.snaps = [snap for snap in aligned if snap is not None] \
                if None not in aligned else []
        return result


def _nearest_neighbour(matrix):
    """A first order: always go to the closest place not yet visited.

    Starts at 0 and stays there — the first point is the office, and a tour
    that begins wherever the arithmetic prefers is not a working day.
    """
    n = len(matrix)
    unvisited = set(range(1, n))
    order = [0]
    current = 0
    while unvisited:
        nxt = min(unvisited, key=lambda j: matrix[current][j])
        order.append(nxt)
        unvisited.discard(nxt)
        current = nxt
    return order


def _two_opt(order, matrix, rounds=60):
    """Untangle the nearest-neighbour order by reversing crossing segments.

    Nearest-neighbour reliably paints itself into a corner and then drives
    back across the district to collect what it skipped. Two-opt fixes exactly
    that, cheaply, and the loop is bounded because a planner must answer while
    somebody is waiting for it.
    """
    n = len(order)
    if n < 4:
        return order
    best = order[:]
    improved = True
    guard = 0
    while improved and guard < rounds:
        improved = False
        guard += 1
        for i in range(1, n - 2):
            for j in range(i + 1, n - 1):
                a, b = best[i - 1], best[i]
                c, d = best[j], best[j + 1]
                if matrix[a][c] + matrix[b][d] < matrix[a][b] + matrix[c][d]:
                    best[i:j + 1] = reversed(best[i:j + 1])
                    improved = True
    return best
