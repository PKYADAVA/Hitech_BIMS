"""Deployment checks for the broiler app (``manage.py check --deploy``)."""
from __future__ import annotations

from django.core import checks

from broiler.services.routing import is_public_service


@checks.register(checks.Tags.security, deploy=True)
def public_routing_service(app_configs, **kwargs):
    if not is_public_service():
        return []
    return [checks.Warning(
        "Road routing uses the OSRM project's public demo server, which is for "
        "development and testing only.",
        hint="Set ROUTING_PROVIDER and its key (see broiler/ROUTING_PROVIDER.md), "
             "then ROUTING_ALLOW_PUBLIC_SERVICE=False.",
        id="broiler.W001")]
