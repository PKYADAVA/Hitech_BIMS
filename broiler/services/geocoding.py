"""Turning a typed place into a position, and a position back into an address.

The same arrangement as :mod:`broiler.services.routing`: one module that knows
who is answering, configured in settings, so no view or template touches a
provider or a key.

    GEOCODING_PROVIDER    nominatim | google | off
    GEOCODING_API_KEY     for google
    GEOCODING_BASE_URL    override, for a self-hosted Nominatim
    GEOCODING_COUNTRY     two-letter code searches are limited to ("in")

``nominatim`` is the default and needs no key. Its public server is for light
use only: no search-as-you-type, and no more than one request a second. So the
screen searches when a button is pressed, answers are cached, and calls are
spaced out here.
"""
from __future__ import annotations

import time

from django.conf import settings

from broiler.services import routing_control as control
from broiler.services.routing_errors import RoutingError

CACHE_SECONDS = 24 * 60 * 60


class GeocodingError(Exception):
    """Message fit to show a user."""


def _conf():
    return getattr(settings, "GEOCODING", {}) or {}


def _provider():
    name = (_conf().get("PROVIDER") or "nominatim").strip().lower()
    if name == "off":
        raise GeocodingError("Address search is switched off. Pick the point on the map.")
    if name not in ("nominatim", "google"):
        raise GeocodingError(f"Unknown geocoding provider {name!r}.")
    problems = config_problems(name)
    if problems:
        raise GeocodingError(" ".join(problems))
    return name


def config_problems(name=None, conf=None):
    """What is wrong with the address-search settings; empty when all is well.

    Google bills by the request, so it is never used without a key and a daily
    limit set on purpose, exactly as for routing.
    """
    conf = _conf() if conf is None else conf
    name = (name or conf.get("PROVIDER") or "nominatim").strip().lower()
    problems = []
    if name == "google":
        if not conf.get("API_KEY"):
            problems.append("Google address search needs GEOCODING_API_KEY.")
        if int(conf.get("DAILY_LIMIT") or 0) <= 0:
            problems.append("Google address search is a paid service, so "
                            "GEOCODING_DAILY_LIMIT must be set above 0.")
    return problems


def _get(url, params, headers=None):
    import requests

    wait = float(_conf().get("TIMEOUT") or 8)
    try:
        response = requests.get(url, params=params, headers=headers,
                                timeout=(min(4.0, wait), wait))
    except requests.Timeout:
        raise GeocodingError(
            f"The address service did not answer within {wait:g} seconds.") from None
    except requests.RequestException:
        # Not chained: the error text can carry the request address, and with it the key.
        raise GeocodingError("The address service could not be reached.") from None
    if response.status_code != 200:
        raise GeocodingError(
            f"The address service refused the request ({response.status_code}).")
    try:
        return response.json()
    except ValueError:
        raise GeocodingError("The address service sent an unreadable reply.") from None


def _take_turn():
    """Wait for a turn at the public server's one call a second.

    The turn is kept in the shared table, so the second is shared by every web
    worker, not allowed to each of them.
    """
    key = control.cache_key("geocoding-turn")
    for _attempt in range(30):
        if control.cache_add(key, {"turn": True}, 1):
            return
        time.sleep(0.1)
    raise GeocodingError("The address search is busy. Try again in a moment.")


def _nominatim(path, params):
    base = (_conf().get("BASE_URL") or "https://nominatim.openstreetmap.org").rstrip("/")
    _take_turn()
    return _get(f"{base}{path}", {**params, "format": "jsonv2"},
                headers={"User-Agent": _conf().get("USER_AGENT") or "erp-farm-distance/1.0",
                         "Accept-Language": "en"})


def _google(params):
    try:
        control.reserve("geocoding-google", 1)
    except RoutingError as exc:
        raise GeocodingError(str(exc)) from None
    base = (_conf().get("BASE_URL") or "https://maps.googleapis.com/maps/api").rstrip("/")
    data = _get(f"{base}/geocode/json", {**params, "key": _conf()["API_KEY"]})
    if data.get("status") not in ("OK", "ZERO_RESULTS"):
        raise GeocodingError(data.get("error_message") or "The address search failed.")
    return data.get("results") or []


def _cached(kind, ident, build):
    """The answer for ``ident``, kept for a day in the table every worker reads."""
    name = (_conf().get("PROVIDER") or "nominatim").strip().lower()
    base = (_conf().get("BASE_URL") or "").strip().lower()
    key = control.cache_key("geocoding", kind, name, base, ident)
    value, _hit = control.remembered(key, CACHE_SECONDS, build, keep=lambda v: True)
    return value


def search(text, limit=6):
    """``[{"label", "latitude", "longitude"}, …]`` for a typed place."""
    text = " ".join((text or "").split())
    if len(text) < 3:
        raise GeocodingError("Type at least three letters of the place.")
    name = _provider()
    country = (_conf().get("COUNTRY") or "").strip().lower()

    def build():
        if name == "google":
            params = {"address": text}
            if country:
                params["region"] = country
            return [{"label": r["formatted_address"],
                     "latitude": round(r["geometry"]["location"]["lat"], 6),
                     "longitude": round(r["geometry"]["location"]["lng"], 6)}
                    for r in _google(params)[:limit]]
        params = {"q": text, "limit": limit}
        if country:
            params["countrycodes"] = country
        return [{"label": r.get("display_name") or text,
                 "latitude": round(float(r["lat"]), 6),
                 "longitude": round(float(r["lon"]), 6)}
                for r in _nominatim("/search", params)]

    return _cached("search", f"{name}:{country}:{text.lower()}", build)


def reverse(latitude, longitude):
    """The address at a position, or "" when the provider knows none."""
    name = _provider()
    pin = f"{latitude:.5f},{longitude:.5f}"

    def build():
        if name == "google":
            found = _google({"latlng": pin})
            return found[0]["formatted_address"] if found else ""
        data = _nominatim("/reverse", {"lat": f"{latitude:.6f}", "lon": f"{longitude:.6f}"})
        return data.get("display_name") or ""

    return _cached("reverse", f"{name}:{pin}", build)
