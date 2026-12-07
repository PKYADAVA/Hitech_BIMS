"""Alert Configuration on the phone API (read-only).

The web Alert Configuration page is where a rule's threshold, recipients and channels are changed,
and those choices decide who is woken at night, so the phone only lists the rules and shows how each
is set. The recipient pick-lists (groups, branches, centres, farms, warehouses) are many-to-many
sets that the web form validates together; they stay on that page.

Registered under ``/api/v1/alerts/rules/`` by :func:`register`.
"""
from __future__ import annotations

from api.serializers import serializer_factory
from api.viewsets import register_model

from .models import AlertRule

#: Many-to-many recipient sets: bare id lists mean nothing on a phone card.
_RECIPIENT_SETS = ["notify_groups", "notify_branches", "notify_org_centres", "notify_farms",
                   "notify_warehouses"]


def register(router) -> None:
    register_model(router, "alerts/rules", AlertRule, read_only=True,
                   serializer=serializer_factory(AlertRule, exclude=_RECIPIENT_SETS),
                   search_fields=["name", "rule_key", "module", "priority"],
                   ordering=["module", "name"])
