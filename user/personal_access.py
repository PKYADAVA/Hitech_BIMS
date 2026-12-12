"""Per-person Phone app and Dashboard access.

The same idea as the person's own Web matrix (``user_permissions``): groups
answer "what may this role do", and these two pages answer it for one person
who needs something different, without a group per person.

Each is switched on per person. While the switch is off, or on with nothing
saved, the groups answer exactly as before — which is what makes opening the
page on an existing account safe.
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group, User
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from .access import NAV_GROUPS


def parse_phone_form(post, modules, sections):
    """The phone form's answer, independent of who it is written to.

    Returns ``(module_state, screen_state)`` — the same shape the group form
    writes, so a group and a person are saved by one reading of the form."""
    from .services.mobile_access import MOBILE_ACTIONS

    module_state = {
        key: {"enabled": post.get(f"on_{key}") == "on",
              "position": int((post.get(f"pos_{key}") or "").strip() or 0)}
        for key, *_rest in modules
    }
    screen_state = {}
    for _key, _title, screens in sections:
        for screen in screens:
            # Only the actions the row offers; a report's Add/Edit/Delete are
            # never posted and must not be read as "off".
            screen_state[screen["tab"]] = {
                a: (a in screen["actions"]
                    and post.get(f"p_{screen['tab']}_{a}") == "on")
                for a in MOBILE_ACTIONS
            }
            if "upload" not in screen["actions"]:
                screen_state[screen["tab"]]["upload"] = None
    return module_state, screen_state


def _gate(request, user_id):
    """The subject, after the checks the web permissions page makes."""
    from .views import (OWN_ACCESS_REFUSAL, _holds_right, _is_administrator,
                        _superuser_refusal)

    if not _holds_right(request.user, "user_groups", "edit"):
        raise PermissionDenied(
            "Setting a person's access needs the right to edit User Access Groups.")
    subject = get_object_or_404(User, id=user_id)
    if request.method == "POST":
        if subject.pk == request.user.pk and not _is_administrator(request.user):
            raise PermissionDenied(OWN_ACCESS_REFUSAL)
        if _superuser_refusal(request, target=subject):
            raise PermissionDenied("Only a superuser can change a superuser or Admin account.")
    return subject


def _others(request, subject):
    """The other people a form was asked to copy to, and those refused."""
    from .views import _is_administrator, _superuser_refusal

    chosen, skipped = [], []
    ids = [i for i in request.POST.getlist("also") if str(i).isdigit()]
    for other in User.objects.filter(id__in=ids).exclude(pk=subject.pk):
        if _superuser_refusal(request, target=other) or (
                other.pk == request.user.pk and not _is_administrator(request.user)):
            skipped.append(other.username)
        else:
            chosen.append(other)
    return chosen, skipped


def _people_context(subject):
    return {
        "subject": subject,
        "other_users": User.objects.filter(is_active=True).exclude(pk=subject.pk)
                           .order_by("username"),
        "all_groups": Group.objects.order_by("name"),
        "group_names": list(subject.groups.values_list("name", flat=True)),
    }


# --------------------------------------------------------------------- phone

def _web_actions_for(subject):
    """``{tab: {action: bool}}`` the person's web access gives, for phone screens."""
    from .access import web_user_can
    from .services.mobile_access import MOBILE_ACTIONS, screens_by_module

    out = {}
    for _key, _title, screens in screens_by_module():
        for screen in screens:
            out[screen["tab"]] = {a: bool(web_user_can(subject, screen["tab"], a))
                                  for a in MOBILE_ACTIONS if a in screen["actions"]}
    return out


def _effective_phone(subject):
    """What this person can do on the phone today, as ``(positions, screens)``.

    ``positions`` is ``{module_key: position}`` for the modules shown (or
    ``None`` when no module switch is saved), ``screens`` is complete: every
    phone screen has an answer, taken from Mobile Access where it has one and
    from the web matrix where it has not."""
    from .services.mobile_access import MOBILE_ACTIONS, mobile_preferences, screen_perms

    web = _web_actions_for(subject)
    decided = screen_perms(subject) or {}
    screens = {}
    for tab, acts in web.items():
        row = decided.get(tab)
        screens[tab] = {a: bool(row[a] if row is not None else acts.get(a, False))
                        for a in MOBILE_ACTIONS}
    return mobile_preferences(subject), screens


def _phone_source(kind, ident, subject):
    """A person's or group's phone setup to start from.

    Returns ``(label, positions, screens)`` or ``(None, None, note)``."""
    from .models import GroupMobileAccess
    from .services.mobile_access import (MOBILE_ACTIONS, group_preferences,
                                         group_screen_perms)
    from .views import _group_web_actions

    if kind == "user":
        source = User.objects.filter(pk=ident).exclude(pk=subject.pk).first()
        if source is None:
            return None, None, "That person was not found."
        positions, screens = _effective_phone(source)
        return source.username, positions, screens
    source = Group.objects.filter(pk=ident).first()
    if source is None:
        return None, None, "That group was not found."
    saved = group_screen_perms(source)
    web = _group_web_actions(source)
    screens = {}
    for tab, acts in _web_actions_for(subject).items():
        row = (saved or {}).get(tab)
        screens[tab] = {a: bool(row[a] if row is not None else web.get(tab, {}).get(a, False))
                        for a in MOBILE_ACTIONS}
    return "group " + source.name, group_preferences(source), screens


def _phone_blocks(screens, positions, shown=None):
    """The module → section → screen rows the shared matrix table draws."""
    from .services.mobile_access import (MOBILE_ACTIONS, all_modules, rearranged,
                                         screen_tree, unbuilt_by_module)
    from .views import _screen_rows

    tree = {key: groups for key, _title, groups in screen_tree()}
    unbuilt = unbuilt_by_module()
    chosen = rearranged(positions or {})
    blocks = []
    for index, (key, title, nav, icon, colour) in enumerate(all_modules()):
        sections = []
        for gi, (label, rows) in enumerate(tree.get(key, [])):
            sections.append({"label": label, "sid": f"{index}-{gi}",
                             "screens": _screen_rows(rows, {}, screens, MOBILE_ACTIONS)})
        pending = [{**item, "granted": False} for item in unbuilt.get(key, [])]
        if positions is None:
            # No module switch saved: shown when the screens under it allow anything.
            enabled = any(r["actions"][0]["on"] for s in sections for r in s["screens"])
        else:
            enabled = key in (positions if shown is None else shown)
        blocks.append({
            "key": key, "title": title, "nav": nav, "icon": icon, "colour": colour,
            "enabled": enabled,
            "position": (positions or {}).get(key, index) if chosen else index,
            "sections": sections,
            "screen_count": sum(len(s["screens"]) for s in sections),
            "unbuilt": pending, "unbuilt_granted": 0,
        })
    blocks.sort(key=lambda b: b["position"])
    return blocks


def _write_user_phone(target, switch, module_state, screen_state):
    """Write one posted phone setup (and its switch) to one person.

    A row is written for every screen, all-off included, so "nothing ticked"
    is a real saved answer rather than looking like "never set up"."""
    from .models import UserMobileAccess, UserMobileTabPermission, UserProfile
    from .services.mobile_access import MOBILE_ACTIONS, invalidate

    profile, _ = UserProfile.objects.get_or_create(user=target)
    profile.individual_mobile = switch
    profile.save(update_fields=["individual_mobile"])

    UserMobileAccess.objects.filter(user=target).delete()
    UserMobileAccess.objects.bulk_create([
        UserMobileAccess(user=target, module_key=key,
                         enabled=state["enabled"], position=state["position"])
        for key, state in module_state.items()])
    UserMobileTabPermission.objects.filter(user=target).delete()
    UserMobileTabPermission.objects.bulk_create([
        UserMobileTabPermission(user=target, tab_code=tab,
                                **{f"can_{a}": ticks[a] for a in MOBILE_ACTIONS})
        for tab, ticks in screen_state.items()])
    invalidate()


@login_required
def user_phone_permissions(request, user_id):
    """User > Users > Permissions > Phone app — one person's own phone matrix."""
    from .models import UserMobileAccess, UserMobileTabPermission, UserProfile
    from .services.mobile_access import (MOBILE_ACTIONS, all_modules, screens_by_module)

    subject = _gate(request, user_id)
    profile, _ = UserProfile.objects.get_or_create(user=subject)

    if request.method == "POST":
        switch = request.POST.get("individual_mobile") == "on"
        module_state, screen_state = parse_phone_form(
            request.POST, all_modules(), screens_by_module())
        also, skipped = _others(request, subject)
        with transaction.atomic():
            for target in [subject, *also]:
                _write_user_phone(target, switch, module_state, screen_state)
        messages.success(
            request, "Phone access saved for %s — %s." % (
                subject.username,
                "their own phone setup now applies" if switch
                else "their groups still apply, this setup is switched off"))
        if also:
            messages.success(request, "The same phone setup was applied to %s."
                             % ", ".join(u.username for u in also))
        if skipped:
            messages.warning(request, "Not changed (not allowed for you): %s."
                             % ", ".join(skipped))
        return redirect(reverse("user_phone_permissions", args=[subject.id]))

    own_rows = list(UserMobileTabPermission.objects.filter(user=subject))
    saved = bool(own_rows)
    shown = None
    if saved:
        screens = {r.tab_code: {a: bool(getattr(r, f"can_{a}") if getattr(r, f"can_{a}") is not None
                                        else (r.can_add or r.can_edit))
                                for a in MOBILE_ACTIONS} for r in own_rows}
        module_rows = list(UserMobileAccess.objects.filter(user=subject))
        positions = {m.module_key: m.position for m in module_rows} or None
        shown = {m.module_key for m in module_rows if m.enabled}
        # A screen added to the app since the last save starts from the web.
        web = _web_actions_for(subject)
        for tab, acts in web.items():
            screens.setdefault(tab, {a: acts.get(a, False) for a in MOBILE_ACTIONS})
    else:
        positions, screens = _effective_phone(subject)

    copied_from, copy_note = None, ""
    spec = (request.GET.get("copy_from") or "").strip()
    kind, _sep, ident = spec.partition(":")
    if ident.isdigit() and kind in ("user", "group"):
        label, pos, data = _phone_source(kind, ident, subject)
        if label is None:
            copy_note = data
        else:
            positions, screens, copied_from = pos, data, label

    if copied_from:
        shown = None
    context = _people_context(subject)
    context.update({
        "blocks": _phone_blocks(screens, positions, shown),
        "actions": MOBILE_ACTIONS,
        "individual": profile.individual_mobile,
        "has_saved": saved,
        "copied_from": copied_from,
        "copy_note": copy_note,
        "from_current": not saved and not copied_from,
        "tab": "phone",
        "copy_kind": kind if ident.isdigit() else "",
        "copy_id": int(ident) if ident.isdigit() else 0,
    })
    return render(request, "user_phone_permissions.html", context)


# ----------------------------------------------------------------- dashboard

def _write_user_dashboard(target, switch, widget_state):
    from .models import UserDashboardWidget, UserProfile

    profile, _ = UserProfile.objects.get_or_create(user=target)
    profile.individual_dashboard = switch
    profile.save(update_fields=["individual_dashboard"])
    UserDashboardWidget.objects.filter(user=target).delete()
    UserDashboardWidget.objects.bulk_create([
        UserDashboardWidget(user=target, widget_key=key,
                            enabled=state["enabled"], position=state["position"])
        for key, state in widget_state.items()])


def _dashboard_start(subject):
    """What this person's dashboard shows today: ``{widget_key: position}`` or ``None``."""
    from .services.dashboard_widgets import widget_preferences

    return widget_preferences(subject)


@login_required
def user_dashboard_permissions(request, user_id):
    """User > Users > Permissions > Dashboard — which cards one person's dashboard shows."""
    from .models import GroupDashboardWidget, UserDashboardWidget, UserProfile
    from .services.dashboard_widgets import all_panels

    subject = _gate(request, user_id)
    profile, _ = UserProfile.objects.get_or_create(user=subject)
    panels = list(all_panels())

    if request.method == "POST":
        switch = request.POST.get("individual_dashboard") == "on"
        state = {key: {"enabled": request.POST.get(f"on_{key}") == "on",
                       "position": int((request.POST.get(f"pos_{key}") or "").strip() or 0)}
                 for key, *_rest in panels}
        also, skipped = _others(request, subject)
        with transaction.atomic():
            for target in [subject, *also]:
                _write_user_dashboard(target, switch, state)
        messages.success(
            request, "Dashboard access saved for %s — %s." % (
                subject.username,
                "their own cards now apply" if switch
                else "their groups still apply, this setup is switched off"))
        if also:
            messages.success(request, "The same cards were applied to %s."
                             % ", ".join(u.username for u in also))
        if skipped:
            messages.warning(request, "Not changed (not allowed for you): %s."
                             % ", ".join(skipped))
        return redirect(reverse("user_dashboard_permissions", args=[subject.id]))

    own = {r.widget_key: r for r in UserDashboardWidget.objects.filter(user=subject)}
    saved = bool(own)
    chosen = None                       # {key: (enabled, position)} when not the saved rows
    copied_from, copy_note = None, ""
    spec = (request.GET.get("copy_from") or "").strip()
    kind, _sep, ident = spec.partition(":")
    if ident.isdigit() and kind in ("user", "group"):
        if kind == "user":
            src = User.objects.filter(pk=ident).exclude(pk=subject.pk).first()
            rows = list(UserDashboardWidget.objects.filter(user=src)) if src else []
            label = src.username if src else ""
            if src and not rows:
                prefs = _dashboard_start(src)
                if prefs is not None:
                    chosen = {k: (k in prefs, prefs.get(k, 0)) for k, *_r in panels}
                    copied_from = label
        else:
            src = Group.objects.filter(pk=ident).first()
            rows = list(GroupDashboardWidget.objects.filter(group=src)) if src else []
            label = ("group " + src.name) if src else ""
        if src is None:
            copy_note = "That person or group was not found."
        elif rows:
            chosen = {r.widget_key: (r.enabled, r.position) for r in rows}
            copied_from = label
        elif chosen is None:
            copy_note = "%s has no dashboard cards saved, so there is nothing to copy." % label

    if chosen is None:
        if saved:
            chosen = {k: (r.enabled, r.position) for k, r in own.items()}
        else:
            prefs = _dashboard_start(subject)     # what they see today
            chosen = ({k: (k in prefs, prefs.get(k, 0)) for k, *_r in panels}
                      if prefs is not None else {})

    widgets = []
    for index, (key, title, tabs, icon, colour) in enumerate(panels):
        enabled, position = chosen.get(key, (True, index))
        widgets.append({"key": key, "title": title, "icon": icon, "colour": colour,
                        "tabs": ", ".join(tabs), "enabled": enabled, "position": position})
    widgets.sort(key=lambda w: w["position"])

    context = _people_context(subject)
    context.update({
        "widgets": widgets,
        "individual": profile.individual_dashboard,
        "has_saved": saved,
        "copied_from": copied_from,
        "copy_note": copy_note,
        "tab": "dashboard",
        "copy_kind": kind if ident.isdigit() else "",
        "copy_id": int(ident) if ident.isdigit() else 0,
    })
    return render(request, "user_dashboard_permissions.html", context)
