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

import hashlib
import time

from django.conf import settings
from django.core.cache import cache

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
    if name == "google" and not _conf().get("API_KEY"):
        raise GeocodingError("Google address search needs GEOCODING_API_KEY.")
    return name


def _get(url, params, headers=None):
    import requests

    try:
        response = requests.get(url, params=params, headers=headers,
                                timeout=int(_conf().get("TIMEOUT") or 10))
    except requests.RequestException as exc:
        raise GeocodingError("The address service could not be reached.") from exc
    if response.status_code != 200:
        raise GeocodingError(
            f"The address service refused the request ({response.status_code}).")
    try:
        return response.json()
    except ValueError as exc:
        raise GeocodingError("The address service sent an unreadable reply.") from exc


def _take_turn():
    """Wait for this process's turn at the public server's one call a second."""
    for _attempt in range(30):
        if cache.add("geocoding:turn", 1, 1):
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
    base = (_conf().get("BASE_URL") or "https://maps.googleapis.com/maps/api").rstrip("/")
    data = _get(f"{base}/geocode/json", {**params, "key": _conf()["API_KEY"]})
    if data.get("status") not in ("OK", "ZERO_RESULTS"):
        raise GeocodingError(data.get("error_message") or "The address search failed.")
    return data.get("results") or []


def _cached(kind, ident, build):
    key = f"geocoding:{kind}:{hashlib.sha1(ident.encode()).hexdigest()}"
    hit = cache.get(key)
    if hit is None:
        hit = build()
        cache.set(key, hit, CACHE_SECONDS)
    return hit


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
