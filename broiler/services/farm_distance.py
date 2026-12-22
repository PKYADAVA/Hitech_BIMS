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
from broiler.services.routing import (CACHE_SECONDS, RoutingError, StraightLineProvider,
                                      fingerprint, get_provider, haversine_km)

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
        }

    answer, _cached = control.remembered(key, _seconds, work, keep=_is_road, busy=work)
    return answer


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
    """
    if not origins or not destinations:
        return {"distance_km": [], "minutes": [], "straight_km": [], "basis": "road",
                "provider": "", "calculated_at": timezone.now().isoformat(),
                "estimate_reason": ""}
    key = _key("table", list(origins) + list(destinations), str(len(origins)))

    def work(refused=None):
        def ask(provider):
            km = [[] for _ in origins]
            minutes = [[] for _ in origins]
            for batch in _batches(provider, origins, destinations):
                part_km, part_min = provider.table(origins, batch)
                if len(part_km) != len(origins) or len(part_min) != len(origins):
                    raise RoutingError("The routing service sent an incomplete table.")
                for i in range(len(origins)):
                    if len(part_km[i]) != len(batch) or len(part_min[i]) != len(batch):
                        raise RoutingError("The routing service sent an incomplete table.")
                    km[i] += part_km[i]
                    minutes[i] += part_min[i]
            return km, minutes

        (km, minutes), provider, why = _with_fallback(ask, refused)
        return {
            "distance_km": km,
            "minutes": minutes,
            "straight_km": [[round(haversine_km(o, d), 2) for d in destinations]
                            for o in origins],
            "basis": provider.basis,
            "provider": provider.name,
            "calculated_at": timezone.now().isoformat(),
            "estimate_reason": why,
        }

    answer, _cached = control.remembered(key, _seconds, work, keep=_is_road, busy=work)
    return answer
