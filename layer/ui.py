"""Small helpers shared by the Layer views."""
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import render

from layer.registry import MODULE


def subnav(active_code, allowed_tabs):
    """Tabs of the section holding ``active_code``, limited to what the user
    may open. Returned as plain dicts for the shared subnav template."""
    from django.urls import reverse
    for section in MODULE["sections"]:
        codes = [t[0] for t in section["tabs"]]
        if active_code in codes:
            return [{"code": c, "label": label, "url": reverse(c), "active": c == active_code}
                    for c, label in (t[:2] for t in section["tabs"])
                    if allowed_tabs is None or c in allowed_tabs]
    return []


def page(request, template, active_code, context=None):
    """Render a Layer page with the module's navigation filled in."""
    from urllib.parse import urlencode

    from user.access import allowed_view_tabs, tab_action_perms
    keep = [(k, v) for k, v in request.GET.items() if k != "page" and v != ""]
    ctx = {"nav_active": "layer", "active_code": active_code,
           "layer_subnav": subnav(active_code, allowed_view_tabs(request.user)),
           # The tab's add/edit/delete/print rights, for hiding buttons. Resolved
           # here because detail pages are not url-names the context processor
           # maps back to a tab.
           "tp": tab_action_perms(request.user, active_code),
           "qs_keep": (urlencode(keep) + "&") if keep else ""}
    ctx.update(context or {})
    return render(request, template, ctx)


def flash_validation(request, error):
    """Show a ValidationError (or any message dict) as toasts, one per message."""
    if isinstance(error, ValidationError):
        for msg in error.messages:
            messages.error(request, msg)
    else:
        messages.error(request, str(error))


def parse_int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
