"""Where a saved record was entered from: the website or the phone app.

Read from the audit log's "create" row, which keeps the browser or app that sent
the request, so no model needs a column and records already saved are covered.
"""
from __future__ import annotations

from .models import Action, AuditLog
from .utils import model_label

WEB = "Web"
MOBILE = "Mobile"

#: How the app's own requests sign themselves: React Native sends the platform
#: library's name (Android, then iOS), never a browser's.
_APP_AGENTS = ("okhttp/", "CFNetwork")


def source_of(user_agent: str) -> str:
    """``"Web"``, ``"Mobile"``, or ``""`` when it cannot be told.

    The website opened in a phone's browser is still the website."""
    agent = user_agent or ""
    if any(mark in agent for mark in _APP_AGENTS):
        return MOBILE
    if agent.startswith("Mozilla/"):
        return WEB
    return ""


def entry_sources(model, ids) -> dict:
    """``{pk: "Web" | "Mobile"}`` for the records of *model* that can be told.

    One query for the whole list."""
    wanted = {str(pk) for pk in ids}
    if not wanted:
        return {}
    rows = (AuditLog.objects
            .filter(model_name=model_label(model), action=Action.CREATE, object_id__in=wanted)
            .values_list("object_id", "user_agent"))
    found = {}
    for object_id, agent in rows:
        source = source_of(agent)
        if source:
            found[int(object_id)] = source
    return found
