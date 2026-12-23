"""Distances from a pickup point to farms, for the Farm Distance Finder.

Roads are :mod:`broiler.services.routing`'s business. This module batches a long
list of farms into the calls a provider will accept, remembers answers for an
hour with the time they were worked out, and, where the provider cannot be
reached, falls back to a ruler and says so on every figure.

A road distance and a straight-line distance are always separate keys, so no
screen or export can pass one off as the other.
"""
from __future__ import annotations

import logging

from django.conf import settings
from django.utils import timezone

from broiler.services import routing_control as control
from broiler.services.routing import (CACHE_SECONDS, RoutingError, RoutingPointError,
                                      StraightLineProvider, fingerprint, get_provider,
                                      haversine_km, snap_note, validate_point, validate_points)

logger = logging.getLogger(__name__)

#: Origins one matrix may carry, and destinations asked for in one call.
MAX_ORIGINS = 10
BATCH_DESTINATIONS = 90

PREFERENCE_LABELS = {
    "fastest": "Fastest Route",
    "shortest": "Shortest Distance",
    "avoid_tolls": "Avoid Tolls",
    "avoid_highways": "Avoid Highways",
}


def preferences():
    """``[(key, label), …]`` the configured provider can honour. Empty when it
    can honour none: unconfigured, or measuring by ruler."""
    try:
        provider = get_provider()
    except RoutingError:
        return []
    return [(key, PREFERENCE_LABELS[key]) for key in provider.preferences]


def _may_estimate():
    return (getattr(settings, "ROUTING", {}) or {}).get("ALLOW_STRAIGHT_LINE_FALLBACK", True)


def _with_fallback(ask, refused=None):
    """``(answer, provider, why)`` from the configured provider, else the ruler.

    ``why`` is a sentence saying what went wrong when the answer is an estimate,
    and empty when it is not.
    """
    try:
        if refused is not None:
            raise refused         # no routing place to spare: go straight to the estimate
        provider = get_provider()
        return ask(provider), provider, ""
    except RoutingPointError:
        raise                     # the position is wrong: an estimate would only hide it
    except (RoutingError, KeyError, IndexError, ValueError) as exc:
        if not _may_estimate():
            if isinstance(exc, RoutingError):
                raise
            raise RoutingError("The routing service sent an unreadable reply.") from exc
        logger.warning("farm distance: routing failed; estimating", exc_info=True)
        ruler = StraightLineProvider()
        why = (str(exc) if isinstance(exc, RoutingError)
               else "The routing service sent an unreadable reply.")
        return ask(ruler), ruler, why


def _key(kind, points, extra=""):
    pins = "|".join(f"{p[0]:.5f},{p[1]:.5f}" for p in points)
    return control.cache_key("farm_distance", fingerprint(), kind, extra, pins)


def _seconds(_answer=None):
    return int((getattr(settings, "ROUTING", {}) or {}).get("CACHE_SECONDS") or CACHE_SECONDS)


def _is_road(answer):
    """Only a road answer is kept; an estimate must be asked for again."""
    return answer["basis"] == "road"


def single(origin, destination, preference="fastest"):
    """One pickup point to one farm, with the line to draw."""
    origin, destination = validate_points([origin, destination])
    offered = [key for key, _label in preferences()]
    if offered and preference not in offered:
        raise RoutingError("The routing service in use does not offer that route choice.")
    key = _key("route", [origin, destination], preference)

    def work(refused=None):
        result, _provider, why = _with_fallback(
            lambda p: p.route_with([origin, destination], preference), refused)
        return {
            "distance_km": result.distance_km,
            "straight_km": round(haversine_km(origin, destination), 2),
            "minutes": result.minutes,
            "geometry": result.geometry,
            "summary": result.summary,
            "provider": result.provider,
            "basis": result.basis,
            "preference": preference,
            "calculated_at": timezone.now().isoformat(),
            "estimate_reason": why,
            "snap": _snap_summary(result.snaps),
        }

    answer, _cached = control.remembered(key, _seconds, work, keep=_is_road, busy=work)
    return answer


def _snap_summary(snaps):
    """What the screen needs about a pickup-to-farm answer's two ends.

    ``status`` is the worse of the two: ok, warning (moved over the first limit),
    review (the figure is not verified). Empty snaps (an estimate) say "unknown".
    """
    if not snaps or len(snaps) != 2:
        return {"status": "unknown", "pickup": None, "farm": None, "warnings": []}
    order = ("ok", "unknown", "warning", "review", "rejected")
    pickup, farm = snaps
    warnings = [w for w in (snap_note(pickup, "The pickup point"),
                            snap_note(farm, "The farm's recorded position")) if w]
    return {"status": max((pickup["status"], farm["status"]), key=order.index),
            "pickup": pickup, "farm": farm, "warnings": warnings}


def _batches(provider, origins, destinations):
    per_call = max(1, min(BATCH_DESTINATIONS,
                          provider.table_points - len(origins),
                          provider.table_cells // len(origins)))
    for start in range(0, len(destinations), per_call):
        yield destinations[start:start + per_call]


def table(origins, destinations):
    """Every origin to every destination.

    ``distance_km`` and ``minutes`` are ``[origin][destination]`` by road, None
    where the provider found no road; ``straight_km`` is the ruler's answer.

    A pickup point that cannot be used raises RoutingPointError. A destination
    that cannot be used (a farm whose recorded position is impossible, swapped or
    outside the map) is left out of the request, reads "no road", and is named in
    ``invalid_destinations`` as ``{index: sentence}``: one bad pin must not take the
    other farms' answers with it. ``origin_snaps`` and ``destination_snaps`` say how
    far each position was moved to reach a road (the farms asked about, in order).
    """
    if not origins or not destinations:
        return {"distance_km": [], "minutes": [], "straight_km": [], "basis": "road",
                "provider": "", "calculated_at": timezone.now().isoformat(),
                "estimate_reason": "", "origin_snaps": [], "destination_snaps": []}
    origins = validate_points(origins)
    invalid, usable = {}, []
    for index, destination in enumerate(destinations):
        try:
            validate_point(destination, "This farm's recorded position")
            usable.append(index)
        except RoutingPointError as exc:
            invalid[index] = str(exc)
    if invalid:
        answer = (table(origins, [destinations[i] for i in usable]) if usable
                  else table_without_destinations(origins, len(destinations)))
        return _with_invalid(answer, destinations, usable, invalid)
    destinations = [(float(d[0]), float(d[1])) for d in destinations]
    key = _key("table", list(origins) + list(destinations), str(len(origins)))

    def work(refused=None):
        def ask(provider):
            if isinstance(provider, StraightLineProvider):
                return ask_in_batches(provider)        # a ruler costs nothing
            # The whole table is taken from the login's minute once, up front, so a big
            # request is not let in call by call and then refused halfway.
            with control.admit_request(provider.name, len(origins), len(destinations)):
                return ask_in_batches(provider)

        def ask_in_batches(provider):
            km = [[] for _ in origins]
            minutes = [[] for _ in origins]
            origin_snaps, destination_snaps = [], []
            for batch in _batches(provider, origins, destinations):
                detail = provider.table_detail(origins, batch)
                part_km, part_min = detail["km"], detail["minutes"]
                origin_snaps = detail["origin_snaps"]
                destination_snaps += detail["destination_snaps"]
                if len(part_km) != len(origins) or len(part_min) != len(origins):
                    raise RoutingError("The routing service sent an incomplete table.")
                for i in range(len(origins)):
                    if len(part_km[i]) != len(batch) or len(part_min[i]) != len(batch):
                        raise RoutingError("The routing service sent an incomplete table.")
                    km[i] += part_km[i]
                    minutes[i] += part_min[i]
            return km, minutes, origin_snaps, destination_snaps

        (km, minutes, origin_snaps, destination_snaps), provider, why = _with_fallback(
            ask, refused)
        return {
            "distance_km": km,
            "minutes": minutes,
            "straight_km": [[round(haversine_km(o, d), 2) for d in destinations]
                            for o in origins],
            "basis": provider.basis,
            "provider": provider.name,
            "calculated_at": timezone.now().isoformat(),
            "estimate_reason": why,
            "origin_snaps": origin_snaps,
            "destination_snaps": destination_snaps,
            "invalid_destinations": {},
        }

    answer, _cached = control.remembered(key, _seconds, work, keep=_is_road, busy=work)
    return answer


def table_without_destinations(origins, count):
    """The answer when no destination could be used: nothing was asked of anyone."""
    return {"distance_km": [[] for _ in origins], "minutes": [[] for _ in origins],
            "straight_km": [[] for _ in origins], "basis": "road", "provider": "",
            "calculated_at": timezone.now().isoformat(), "estimate_reason": "",
            "origin_snaps": [], "destination_snaps": [], "invalid_destinations": {}}


def _with_invalid(answer, destinations, usable, invalid):
    """Put the unusable destinations back as "no road" in their own places."""
    full = dict(answer)
    count = len(destinations)

    def spread(rows, empty):
        out = []
        for row in rows:
            cells, it = [empty] * count, iter(row)
            for index in usable:
                cells[index] = next(it)
            out.append(cells)
        return out

    full["distance_km"] = spread(answer["distance_km"], None)
    full["minutes"] = spread(answer["minutes"], None)
    full["straight_km"] = spread(answer["straight_km"], None)
    snaps = answer.get("destination_snaps") or []
    if snaps:
        cells = [None] * count
        for index, snap in zip(usable, snaps):
            cells[index] = snap
        full["destination_snaps"] = cells
    full["invalid_destinations"] = {str(i): m for i, m in invalid.items()}
    return full
