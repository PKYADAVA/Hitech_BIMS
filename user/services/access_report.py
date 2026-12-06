"""What each user can do and see, written down so that it can be compared.

Taken before a change and again after it, the two answer the question a change
to permissions has to answer: who gained or lost what. Nothing here writes to
the database.

Every answer comes from the functions the ERP itself asks, so the report cannot
drift from the rules it is describing. It records what those rules *say*; a
screen that fails to ask them is not something a report of this kind can see,
and the tests have to.
"""
from django.contrib.auth.models import User

from user.access import (ACTIONS, ALL_TAB_CODES, SEND_COLUMNS, UPLOAD_TABS,
                         _user_is_unrestricted, uses_individual_permissions,
                         user_can, user_sees_dashboard)
from user.services.mobile_access import MOBILE_ACTIONS, governed_tabs, mobile_can
from user.services.scoping import (SCOPES, allowed_ids, employee_profile_for,
                                   farm_ids_for, is_unscoped)

#: What a limit is called in the report.
SCOPE_NAMES = {"branches": "branch", "lines": "line", "farms": "farm",
               "sectors": "warehouse", "customer_groups": "customer group",
               "supplier_groups": "supplier group"}


def _offered(tab, action):
    """Whether the action means anything on this screen."""
    if action in SEND_COLUMNS:
        return tab in SEND_COLUMNS[action]["screens"]
    if action == "upload":
        return tab in UPLOAD_TABS
    return action != "favorite"


def _limit(ids):
    return "all" if ids is None else sorted(ids)


def web_access(user):
    """``{screen: [actions]}`` for every screen the user may do anything on."""
    out = {}
    for tab in sorted(ALL_TAB_CODES):
        held = [a for a in ACTIONS if _offered(tab, a) and user_can(user, tab, a)]
        if held:
            out[tab] = held
    return out


def phone_access(user, web=None):
    """The same for the phone: what Mobile Access gives, asked the way the phone's requests ask it.

    A group set up on that page decides alone, whatever Web Access says; one that is not follows the
    web.  *web* is kept for callers that still pass it."""
    from user.services.phone_mode import phone_mode

    out = {}
    with phone_mode():
        for tab in sorted(governed_tabs()):
            held = [a for a in MOBILE_ACTIONS
                    if user_can(user, tab, a) and mobile_can(user, tab, a)]
            if held:
                out[tab] = held
    return out


def dashboard_access(user):
    from user.services.dashboard_widgets import widget_preferences

    preferences = widget_preferences(user)
    return {
        "home": bool(user_sees_dashboard(user)),
        "cards": ("every card the screens allow" if preferences is None
                  else sorted(preferences, key=lambda key: (preferences[key], key))),
    }


def record_limits(user):
    """Which records: the limits the ERP works out, not the boxes as saved."""
    limits = {SCOPE_NAMES[scope]: _limit(allowed_ids(user, scope)) for scope in SCOPES}
    limits["farms after the branch limit"] = _limit(
        None if is_unscoped(user) else farm_ids_for(user))
    profile = employee_profile_for(user)
    limits["personal limits"] = profile is not None
    if profile is not None:
        limits["batch visibility"] = profile.batch_visibility
    return limits


def describe_user(user):
    web = web_access(user)
    return {
        "active": user.is_active,
        "superuser": user.is_superuser,
        "full access": bool(_user_is_unrestricted(user)),
        "roles": sorted(user.groups.values_list("name", flat=True)),
        "own permission matrix": bool(uses_individual_permissions(user)),
        "web": web,
        "phone": phone_access(user, web),
        "dashboard": dashboard_access(user),
        "records": record_limits(user),
    }


def snapshot(usernames=None):
    """``{username: access}`` for active users, or for the names given."""
    users = User.objects.order_by("username")
    users = (users.filter(username__in=usernames) if usernames
             else users.filter(is_active=True))
    return {user.username: describe_user(user) for user in users}


def _screen_changes(label, before, after):
    lines = []
    for screen in sorted(set(before) | set(after)):
        old, new = set(before.get(screen, ())), set(after.get(screen, ()))
        for word, actions in (("lost", old - new), ("gained", new - old)):
            if actions:
                lines.append("%s %s on %s: %s" % (label, word, screen,
                                                  ", ".join(sorted(actions))))
    return lines


def _limit_change(name, old, new):
    if old == new:
        return None
    if isinstance(old, list) and isinstance(new, list):
        parts = []
        if set(old) - set(new):
            parts.append("loses %d" % len(set(old) - set(new)))
        if set(new) - set(old):
            parts.append("gains %d" % len(set(new) - set(old)))
        return "%s records: %s (ids %s -> %s)" % (name, ", ".join(parts), old, new)
    if old == "all":
        return "%s records: was all, now limited to ids %s" % (name, new)
    if new == "all":
        return "%s records: was limited to ids %s, now ALL" % (name, old)
    return "%s: %s -> %s" % (name, old, new)


def differences(before, after):
    """``{username: [what changed]}``; a user with no change is left out."""
    out = {}
    for name in sorted(set(before) | set(after)):
        old, new = before.get(name), after.get(name)
        if old is None or new is None:
            out[name] = ["only in the %s report" % ("second" if old is None else "first")]
            continue
        lines = []
        for key in ("active", "superuser", "full access", "roles",
                    "own permission matrix", "dashboard"):
            if old.get(key) != new.get(key):
                lines.append("%s: %s -> %s" % (key, old.get(key), new.get(key)))
        lines += _screen_changes("web", old["web"], new["web"])
        lines += _screen_changes("phone", old["phone"], new["phone"])
        for key in sorted(set(old["records"]) | set(new["records"])):
            change = _limit_change(key, old["records"].get(key), new["records"].get(key))
            if change:
                lines.append(change)
        if lines:
            out[name] = lines
    return out
