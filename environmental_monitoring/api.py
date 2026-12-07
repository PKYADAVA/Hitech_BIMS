"""Environmental monitoring — mobile API v1 resources.

Read-only: the web registers (Hubs, Sensors, Alerts) are where hardware is added, re-mapped and
acknowledged, and those pages carry device addresses and tokens. The phone lists them so a hatchery
supervisor can see a room's state from the shed; changing a hub or acknowledging an alert stays on
the web page, which enforces its own rules.

A hub's ``api_token`` is the collector's password for posting readings, so it is never serialized.

Registered under ``/api/v1/environmental/…`` by :func:`register`.
"""
from __future__ import annotations

from api.serializers import serializer_factory
from api.viewsets import register_model

from .models import Alert, Hub, Sensor


def register(router) -> None:
    register_model(router, "environmental/hubs", Hub, read_only=True,
                   serializer=serializer_factory(Hub, exclude=["api_token"]),
                   search_fields=["name", "alias", "ip_address", "device_id"], ordering=["name"])
    register_model(router, "environmental/sensors", Sensor, read_only=True,
                   search_fields=["alias", "device_id", "serial_number", "hub__name", "setter__setter_no"],
                   ordering=["hub__name", "alias"])
    # The web page shows the latest 500; the phone pages through the same newest-first feed.
    register_model(router, "environmental/alerts", Alert, read_only=True,
                   search_fields=["message", "alert_type", "sensor__alias", "hub__name"],
                   ordering=["-triggered_at"], cursor=True)
