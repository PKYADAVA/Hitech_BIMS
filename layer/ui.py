"""Small helpers shared by the Layer views."""
from datetime import date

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


#: The way an egg goes from the shed to the store, for the line drawn on each of these pages: the screen's code
#: (also its url name), what it is called, and in a few words what happens there.
EGG_FLOW = [("layer_egg_collection_list", "Collection", "Eggs come in from the shed"),
            ("layer_egg_grading_list", "Grading", "Sorted into grades"),
            ("layer_egg_packing_list", "Packing", "Put into packs"),
            ("layer_egg_stock_report", "Stock", "What is held in the store")]


def egg_flow(active_code, allowed_tabs):
    """The egg flow line for a page on it, with this page marked; ``None`` for any other page. A step the user
    may not open is shown, but is not a link."""
    if active_code not in [code for code, _, _ in EGG_FLOW]:
        return None
    from django.urls import reverse
    return [{"label": label, "hint": hint, "here": code == active_code,
             "url": reverse(code) if code != active_code and (allowed_tabs is None or code in allowed_tabs) else ""}
            for code, label, hint in EGG_FLOW]


#: The most rows a register shows at once. Its search, sorting and export work on what is shown, so all matching
#: rows go together, not a page at a time; beyond this the page says so and the filters narrow it.
LIST_LIMIT = 500


#: The most rows a report sends together for its search box and sortable headings. Beyond it the report keeps to
#: pages, and says that narrowing the filters brings both back.
REPORT_LIMIT = 1000


def listed(queryset):
    """``(rows, total)`` for a register: the matching rows in their order, up to ``LIST_LIMIT``, and the full
    count when there are more than that (0 when everything is shown)."""
    rows = list(queryset[:LIST_LIMIT + 1])
    if len(rows) <= LIST_LIMIT:
        return rows, 0
    return rows[:LIST_LIMIT], queryset.count()


def page(request, template, active_code, context=None):
    """Render a Layer page with the module's navigation filled in."""
    from urllib.parse import urlencode

    from user.access import allowed_view_tabs, tab_action_perms
    keep = [(k, v) for k, v in request.GET.items() if k != "page" and v != ""]
    allowed = allowed_view_tabs(request.user)
    ctx = {"nav_active": "layer", "active_code": active_code,
           "layer_subnav": subnav(active_code, allowed), "egg_flow": egg_flow(active_code, allowed),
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


def parse_day(value):
    """A date typed into a filter or an address, as YYYY-MM-DD, or ``None``. A wrong one is left out of the
    filter; it must never become an error page."""
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        return None


def parse_int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
