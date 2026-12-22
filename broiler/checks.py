"""Deployment checks for the broiler app (``manage.py check --deploy``)."""
from __future__ import annotations

from django.core import checks

from broiler.services import geocoding
from broiler.services.routing import config_problems, is_public_service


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


@checks.register()
def routing_configuration(app_configs, **kwargs):
    """Refuse to start with routing settings that could spend money unlimited.

    An Error, not a warning, and run on every start (the deploy's migrate step
    runs the checks first), so a paid provider with no day's limit never serves
    a single request. Public demo servers are not an error here: they are
    development-only and cost nothing (see broiler.W001).
    """
    hint = "See broiler/ROUTING_PROVIDER.md, 'Mandatory daily limit'."
    return [checks.Error(problem, hint=hint, id="broiler.E001")
            for problem in config_problems() + geocoding.config_problems()]
