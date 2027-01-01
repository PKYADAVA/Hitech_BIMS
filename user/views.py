# user/views.py
from collections import defaultdict
from datetime import datetime
from django.http import JsonResponse
from django.shortcuts import render, redirect
from django.db import transaction
from django.db.models import Count, ProtectedError, Q
from django.contrib.auth.models import User
from django.utils.timezone import localtime
import datetime
from django.contrib.auth import authenticate, login
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.contrib.auth.models import Group, Permission
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.views.decorators.clickjacking import xframe_options_sameorigin

from hr.models import Designation, Employee
from security import services as device_services
from security.middleware import FROM_APP_KEY, SESSION_KEY
from hr.models import Group as HrGroup
from inventory.models import Warehouse
from .models import (UserProfile, GroupTabPermission, GroupAccessProfile,
                     ImpersonationSettings)
from .access import (MODULE_REGISTRY, ACTIONS, ALL_TAB_CODES,
                     UNENFORCED_ACTIONS, iter_tabs, row_grants,
                     ACTION_LABELS, action_applies, matrix_columns,
                     admin_role_ids, is_admin_role, is_protected_account,
                     clean_menu_keys, menu_key, section_key, section_title, HIDDEN_COLUMNS)


from django.contrib.auth import login as auth_login, logout as auth_logout
from django.utils.http import url_has_allowed_host_and_scheme

import logging

logger = logging.getLogger(__name__)


def _safe_next(request):
    """The ``?next=`` target, but only when it is a path on this site.

    An open redirect is a phishing primitive, so anything with a host or scheme
    is discarded rather than followed.
    """
    nxt = (request.POST.get("next") or request.GET.get("next") or "").strip()
    if not nxt:
        return ""
    if url_has_allowed_host_and_scheme(
        nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return nxt
    return ""


def login(request):
    # Someone who is already signed in has no business being shown the form
    # again: following a stale /login/ link, or a bookmark of it, used to serve
    # a fresh login page to a perfectly valid session, which is indistinguishable
    # from having been logged out.
    if request.user.is_authenticated:
        return redirect(_safe_next(request) or "dashboard")

    if request.method == "POST":
        # .get, not []: a POST without the fields (a bot, a broken client) is a failed
        # sign-in, not a server error.
        username = request.POST.get("username", "")
        password = request.POST.get("password", "")
        user = authenticate(request, username=username, password=password)

        if user is not None:
            auth_login(request, user)
            # "Remember Me", honoured rather than decorative: unchecked, the
            # session dies with the browser, which is what a supervisor on a
            # shared office machine is asking for when they clear it.
            if not request.POST.get("remember"):
                request.session.set_expiry(0)
            # Honour ?next= so @login_required sends them on to the page they
            # actually asked for instead of dropping everyone on the dashboard.
            return redirect(_safe_next(request) or "dashboard")
        else:
            messages.error(request, "Invalid username or password.")
            # Handed back to the form: a mistyped password used to cost the
            # username as well, which on a phone is the longer of the two.
            # The password is not returned, ever.
            return render(request, "login.html", {"username": username})

    return render(request, "login.html")


def logout(request):
    # Signing out while viewing as someone else returns the administrator to
    # their own account rather than ending the session: otherwise the obvious
    # way out of impersonation logs them out of the ERP entirely, and the
    # audit log would show the *viewed* user signing out.
    if request.session.get(IMPERSONATE_SESSION_KEY):
        return _end_impersonation(request)
    auth_logout(request)
    return redirect("login")


def _preview_group(request):
    """The group a Dashboard Access preview is being rendered for, if any.

    Rendering someone else's dashboard is a permission of its own: only a user
    who may open Dashboard Access can do it, and only ever read-only.
    """
    from .access import user_can

    raw = (request.GET.get("preview_group") or "").strip()
    if not raw.isdigit():
        return None
    if not user_can(getattr(request, "user", None), "dashboard_access", "view"):
        return None
    return Group.objects.filter(id=raw).first()


def _preview_prefs(request):
    """Unsaved switches from the editor, when it is previewing its own form.

    Present-but-empty is meaningful ("nothing enabled"), so absence is what
    falls back to the saved rows — not emptiness.
    """
    from .services.dashboard_widgets import parse_panel_override

    if "panels" not in request.GET or not _preview_group(request):
        return None
    return parse_panel_override(request.GET.get("panels"))


def _home_context(request):
    """Filter-option lists for the Field Team widget and the widget filter bar
    (cheap; harmless to compute even for users without access — both are
    permission-gated in the template)."""
    from broiler.models import BroilerFarm
    from .services.dashboard_widgets import (SERVER_PANELS, dashboard_panels,
                                              withheld_panels)
    from .services.scoping import (branches_for, farms_for, supervisors_for,
                                   warehouses_for)

    user = getattr(request, "user", None)
    preview = _preview_group(request)
    panels = dashboard_panels(getattr(request, "user", None), as_group=preview,
                              prefs_override=_preview_prefs(request))
    # The widget grid sits wherever its earliest card sits, so ordering one
    # card to the top brings the row with it.
    card_positions = [v for k, v in panels.items() if k not in SERVER_PANELS]
    widgets_order = min(card_positions) if card_positions else 99
    # The alert panels are counted above although they are not data cards, so
    # the card grid can sit ahead of a block that was placed before every card.
    # The Farm Distance widget then borrows the grid's position and comes first.
    distance_order = panels.get("farm_distance")
    first_card = min((v for k, v in panels.items()
                      if k not in SERVER_PANELS + ("action_required", "alerts_widget")),
                     default=99)
    if distance_order is not None and distance_order < first_card:
        distance_order = min(distance_order, widgets_order)

    return {
        "dash_panels": panels,
        "preview_group": preview,
        "preview_withheld": (withheld_panels(preview, _preview_prefs(request))
                             if preview else []),
        # The widget cards are fetched by JS, so the override has to travel to
        # that request too or the cards show the saved state while the
        # server-rendered panels show the live one.
        "preview_panels": (request.GET.get("panels")
                           if _preview_prefs(request) is not None else None),
        # Chrome off inside the preview iframe: it is a picture of the page, not
        # a place to navigate from.
        "preview_mode": bool(preview) and request.GET.get("preview") == "1",
        "dash_widgets_order": widgets_order,
        "farm_distance_order": distance_order,
        "trk_warehouses": warehouses_for(user, Warehouse.objects.all().order_by("name")),
        "trk_groups": HrGroup.objects.all().order_by("name"),
        "trk_designations": Designation.objects.all().order_by("title"),
        # Scoped: a user limited to one branch is offered that branch only.
        "dash_branches": branches_for(user).order_by("branch_name"),
        # BroilerFarm.line is free text, not a foreign key, so the options are
        # the values actually in use — same source as the Day Record report,
        # which guarantees every option can match something. Taken from the
        # farms the user may see, so the line list narrows with them.
        "dash_lines": (farms_for(user).exclude(line="").order_by("line")
                       .values_list("line", flat=True).distinct()),
        "dash_supervisors": supervisors_for(user).order_by("name"),
        "dash_farms": farms_for(user).order_by("farm_name"),
    }


@login_required
def dashboard_access(request):
    """User > Dashboard Access — one row per group, with the usual actions.

    Only groups that have been configured appear here. A group with no row is
    unconfigured and sees whatever its tabs allow, which is how the system
    behaved before this page existed.
    """
    from .models import GroupDashboardWidget
    from .services.dashboard_widgets import all_panels

    titles = {key: title for key, title, *_ in all_panels()}
    total = len(titles)

    rows = []
    for group in Group.objects.order_by("name"):
        saved = list(GroupDashboardWidget.objects.filter(group=group))
        if not saved:
            continue
        on = [r for r in sorted(saved, key=lambda r: r.position) if r.enabled]
        rows.append({
            "group": group,
            "enabled_count": len(on),
            "total": total,
            "names": ", ".join(titles.get(r.widget_key, r.widget_key) for r in on) or "None",
        })

    return render(request, "dashboard_access_list.html", {
        "rows": rows,
        "unconfigured": Group.objects.exclude(
            id__in=[r["group"].id for r in rows]).order_by("name"),
    })


def _save_show_dashboard(request, group, wanted):
    """Switch the role's dashboard on or off.  Returns why not, or None."""
    from .models import GroupAccessProfile

    profile = GroupAccessProfile.objects.filter(group=group).first()
    if (profile.dashboard if profile else True) == wanted:
        return None                          # nothing to write
    refusal = _role_setting_refusal(request, group)
    if refusal is None and not _role_is_set_up(group):
        refusal = SET_UP_FIRST
    if refusal:
        return refusal
    profile, _ = GroupAccessProfile.objects.get_or_create(group=group)
    profile.dashboard = wanted
    profile.save(update_fields=["dashboard"])
    return None


@login_required
def dashboard_access_form(request):
    """Add or edit one group's dashboard access."""
    from .models import GroupDashboardWidget
    from .services.dashboard_widgets import all_panels

    panels = list(all_panels())

    if request.method == "POST":
        group = get_object_or_404(Group, id=request.POST.get("group") or 0)
        GroupDashboardWidget.objects.filter(group=group).delete()
        GroupDashboardWidget.objects.bulk_create([
            GroupDashboardWidget(
                group=group, widget_key=key,
                enabled=request.POST.get(f"on_{key}") == "on",
                position=int((request.POST.get(f"pos_{key}") or "").strip() or 0))
            for key, _title, _tabs, _icon, _colour in panels
        ])

        messages.success(request, f"Dashboard access saved for “{group.name}”.")
        if "show_dashboard" in request.POST:
            problem = _save_show_dashboard(
                request, group, request.POST["show_dashboard"] == "yes")
            if problem:
                messages.warning(
                    request, f"“Show the dashboard” was not changed. {problem}")
        return redirect("dashboard_access")

    group_id = (request.GET.get("group") or "").strip()
    selected = Group.objects.filter(id=group_id).first() if group_id.isdigit() else None

    saved = {}
    if selected:
        saved = {r.widget_key: r for r in
                 GroupDashboardWidget.objects.filter(group=selected)}

    widgets = []
    for index, (key, title, tabs, icon, colour) in enumerate(panels):
        row = saved.get(key)
        widgets.append({
            "key": key, "title": title, "icon": icon, "colour": colour,
            "tabs": ", ".join(tabs),
            # A group being configured for the first time starts with everything
            # on, in registry order — the same as its current behaviour.
            "enabled": row.enabled if row else True,
            "position": row.position if row else index,
        })
    widgets.sort(key=lambda w: w["position"])

    profile = getattr(selected, "access_profile", None) if selected else None
    return render(request, "dashboard_access_form.html", {
        "show_dashboard": profile.dashboard if profile else True,
        "role_set_up": bool(selected) and _role_is_set_up(selected),
        "set_up_first": SET_UP_FIRST,
        "groups": Group.objects.order_by("name"),
        "selected_group": selected,
        "widgets": widgets,
        "editing": bool(saved),
    })


@login_required
def dashboard_access_preview(request, group_id):
    """What this group's dashboard would look like — JSON for the modal.

    Computed for the group rather than by impersonating a member, and it says
    *why* a panel is missing: switched off here, or not permitted by the tab
    matrix at all.
    """
    from .services.dashboard_widgets import panels_for_group

    group = get_object_or_404(Group, id=group_id)
    return JsonResponse({"group": group.name,
                         "panels": panels_for_group(group)})


@login_required
def dashboard_access_delete(request, group_id):
    """Clear a group's dashboard access, returning it to the default."""
    from .models import GroupDashboardWidget

    group = get_object_or_404(Group, id=group_id)
    GroupDashboardWidget.objects.filter(group=group).delete()
    messages.success(
        request,
        f"Dashboard access cleared for “{group.name}” — it now sees every "
        "widget its permissions allow.")
    return redirect("dashboard_access")





@login_required
def mobile_access(request):
    """User > Mobile Access — one row per configured group.

    Only groups that have been configured appear. A group with no row is
    unconfigured and gets every module its tabs allow, which is how the phone
    behaved before this page existed.
    """
    from .models import GroupMobileAccess, GroupMobileTabPermission
    from .services.mobile_access import (all_modules, governed_tabs,
                                         rearranged, superuser_only_members)

    titles = {key: title for key, title, *_ in all_modules()}
    total = len(titles)

    rows = []
    for group in Group.objects.order_by("name"):
        saved = list(GroupMobileAccess.objects.filter(group=group))
        screens = list(GroupMobileTabPermission.objects.filter(group=group))
        if not saved and not screens:
            continue
        menu = list(titles)
        chosen = rearranged({r.module_key: r.position for r in saved})
        on = [r for r in sorted(saved, key=lambda r: (r.position if chosen else 0,
                                                     menu.index(r.module_key) if r.module_key in menu else 99))
              if r.enabled]
        members, supers = superuser_only_members(group)
        rows.append({
            "group": group,
            "enabled_count": len(on),
            "total": total,
            "names": ", ".join(titles.get(r.module_key, r.module_key) for r in on) or "None",
            "screens_on": sum(1 for r in screens if r.can_view),
            "screens_total": len(governed_tabs()),
            # A group of nothing but superusers is configured and inert.
            "inert": bool(members) and members == supers,
        })

    return render(request, "mobile_access_list.html", {
        "rows": rows,
        "unconfigured": Group.objects.exclude(
            id__in=[r["group"].id for r in rows]).order_by("name"),
    })


@login_required
def mobile_access_form(request):
    """Add or edit one group's mobile access — the screen × action matrix.

    Two levels on one page: a module row that shows or hides a whole hub tile
    and sets its order, and under it a row per phone screen with View / Add /
    Edit / Delete. Only the 53 tabs with a screen behind them are listed; the
    other 89 web tabs would be ticks that control nothing.
    """
    from .access import NAV_GROUPS
    from .models import GroupMobileAccess, GroupMobileTabPermission
    from .services.mobile_access import (MOBILE_ACTIONS, all_modules,
                                         group_screen_perms, screens_by_module,
                                         screen_tree, superuser_only_members,
                                         unbuilt_by_module, rearranged)

    modules = all_modules()
    sections = screens_by_module()

    if request.method == "POST":
        group = get_object_or_404(Group, id=request.POST.get("group") or 0)

        # The form's answer, independent of which group it is written to, so
        # applying it to several is the same operation run more than once
        # rather than a second code path that can drift from the first. The
        # per-person phone page reads the form through the same function.
        from .personal_access import parse_phone_form
        module_state, screen_state = parse_phone_form(request.POST, modules, sections)

        also = Group.objects.filter(id__in=request.POST.getlist("also")).exclude(
            id=group.id)
        targets = [group, *also]

        for target in targets:
            _write_mobile_access(target, module_state, screen_state)

        if also:
            names = ", ".join(g.name for g in also)
            messages.success(
                request,
                f"Mobile access saved for “{group.name}” and applied to {names}.")
        else:
            messages.success(request, f"Mobile access saved for “{group.name}”.")
        return redirect("mobile_access")

    group_id = (request.GET.get("group") or "").strip()
    selected = Group.objects.filter(id=group_id).first() if group_id.isdigit() else None

    saved_modules, saved_screens, members, supers = {}, None, 0, 0
    if selected:
        saved_modules = {r.module_key: r for r in
                         GroupMobileAccess.objects.filter(group=selected)}
        saved_screens = group_screen_perms(selected)
        members, supers = superuser_only_members(selected)

    # "Start from" fills the form without saving anything, so it can be
    # reviewed and adjusted before it is committed: another group's phone
    # settings, or this group's own Web Access ticks as a starting point.
    copy_id = (request.GET.get("copy_from") or "").strip()
    from_web = bool(selected) and copy_id == "web"
    copied_from = (Group.objects.filter(id=copy_id).exclude(id=selected.id).first()
                   if selected and copy_id.isdigit() else None)
    if from_web:
        saved_modules, saved_screens = {}, None
    if copied_from:
        source_modules = {r.module_key: r for r in
                          GroupMobileAccess.objects.filter(group=copied_from)}
        if source_modules:
            saved_modules = source_modules
        saved_screens = group_screen_perms(copied_from)

    # What the web matrix grants. Only a starting point now: a group with
    # nothing saved here starts out matching it, and this page decides alone
    # from then on.
    web = _group_web_actions(selected) if selected else {}
    web_navs = {nav for nav, codes in NAV_GROUPS.items()
                if any(web.get(code, {}).get("view") for code in codes)}

    # A saved order nobody arranged follows the ERP menu, as the phone does.
    chosen = rearranged({k: r.position for k, r in saved_modules.items()})

    unbuilt = unbuilt_by_module()
    tree = {key: groups for key, _title, groups in screen_tree()}

    blocks = []
    for index, (key, title, nav, icon, colour) in enumerate(modules):
        row = saved_modules.get(key)
        groups = []
        for gi, (section_label, screens) in enumerate(tree.get(key, [])):
            rows = _screen_rows(screens, web, saved_screens, MOBILE_ACTIONS)
            groups.append({"label": section_label, "sid": f"{index}-{gi}",
                           "screens": rows})

        # Web tabs of this module the app has no screen for. Marked when the
        # group holds them, since "I granted this and it isn't here" is the
        # question these rows exist to answer.
        pending = [{**item, "granted": bool(web.get(item["tab"]))}
                   for item in unbuilt.get(key, [])]

        blocks.append({
            "key": key, "title": title, "nav": nav, "icon": icon, "colour": colour,
            # A module nothing was saved for starts on when the web gives the
            # group any screen in it (every module, for a group the web leaves open).
            "enabled": row.enabled if row else (nav in web_navs or nav not in NAV_GROUPS),
            "position": row.position if row and chosen else index,
            "sections": groups,
            "screen_count": sum(len(g["screens"]) for g in groups),
            "unbuilt": pending,
            "unbuilt_granted": sum(1 for p in pending if p["granted"]),
        })
    blocks.sort(key=lambda b: b["position"])

    return render(request, "mobile_access_form.html", {
        "groups": Group.objects.order_by("name"),
        "selected_group": selected,
        "blocks": blocks,
        "actions": MOBILE_ACTIONS,
        "editing": bool(saved_modules or saved_screens),
        "members": members,
        "superusers": supers,
        "copied_from": copied_from,
        "from_web": from_web,
        "other_groups": (Group.objects.exclude(id=selected.id).order_by("name")
                         if selected else Group.objects.none()),
    })


def _write_mobile_access(group, module_state, screen_state):
    """Write one form's answer to one group.

    Applying a configuration to several groups is this called several times,
    so the shortcut and a single save go through exactly the same write.
    """
    from .models import GroupMobileAccess, GroupMobileTabPermission
    from .services.mobile_access import MOBILE_ACTIONS

    GroupMobileAccess.objects.filter(group=group).delete()
    GroupMobileAccess.objects.bulk_create([
        GroupMobileAccess(group=group, module_key=key,
                          enabled=state["enabled"], position=state["position"])
        for key, state in module_state.items()
    ])

    GroupMobileTabPermission.objects.filter(group=group).delete()
    GroupMobileTabPermission.objects.bulk_create([
        GroupMobileTabPermission(group=group, tab_code=tab,
                                 **{f"can_{a}": ticks[a] for a in MOBILE_ACTIONS})
        for tab, ticks in screen_state.items()
    ])



def _screen_rows(screens, web, saved, actions):
    """Render-ready rows for one section of the Mobile Access tree.

    A screen nothing is saved for (a group being set up for the first time, or
    a screen the app gained since) starts out matching what the web matrix
    gives the group, so saving changes nothing until someone ticks or unticks.
    A screen that has a saved answer shows exactly that, whatever the web says.
    """
    rows = []
    for screen in screens:
        starting = web.get(screen["tab"], {})
        current = (saved or {}).get(screen["tab"])
        applicable = screen["actions"]
        rows.append({
            **screen,
            # A report has one meaningful action; the other three columns
            # render as "n/a" rather than as boxes that decide nothing.
            "actions": [{
                "name": action,
                "applies": action in applicable,
                "on": action in applicable and bool(
                    current[action] if current is not None else starting.get(action, False)),
            } for action in actions],
        })
    return rows


def _group_web_actions(group):
    """``{tab_code: {action: bool}}`` the web matrix grants this group.

    Mirrors the matrix's own rules rather than reading rows naively: a group
    with no rows at all is unrestricted, and an ``admin`` access type bypasses
    everything — the same two exceptions ``user_can`` makes. Without them the
    editor would grey out screens the group really can reach.
    """
    from .access import ACTIONS, ALL_TAB_CODES
    from .models import GroupAccessProfile, GroupTabPermission
    from .services.mobile_access import MOBILE_ACTIONS

    rows = list(GroupTabPermission.objects.filter(group=group))
    profile = GroupAccessProfile.objects.filter(group=group).first()
    unrestricted = (not rows) or (profile and profile.access_type == "admin")
    if unrestricted:
        return {tab: {a: True for a in MOBILE_ACTIONS} for tab in ALL_TAB_CODES}

    out = {}
    for row in rows:
        # "View" means any action here, exactly as user_can treats it.
        any_action = any(getattr(row, f"can_{a}", False) for a in ACTIONS)
        out[row.tab_code] = {
            "view": any_action,
            "add": row.can_add,
            "edit": row.can_edit,
            "delete": row.can_delete,
            "upload": row_grants(row, "upload", rows),
        }
    return out


@login_required
def mobile_access_preview(request, group_id):
    """What this group's phone home hub would show — JSON for the modal.

    Says *why* a module is missing: switched off here, or not permitted by the
    tab matrix at all.
    """
    from .services.mobile_access import modules_for_group

    group = get_object_or_404(Group, id=group_id)

    # ``modules`` is optional: the list page omits it and gets the saved state,
    # the editor passes its live switches as "key:pos,key:pos" so the preview
    # matches the form. An empty string is meaningful — nothing enabled.
    raw = request.GET.get("modules")
    override = None
    if raw is not None:
        override = {}
        for chunk in raw.split(","):
            key, _, pos = chunk.partition(":")
            key = key.strip()
            if key:
                override[key] = int(pos) if pos.strip().isdigit() else 0

    return JsonResponse({"group": group.name,
                         "modules": modules_for_group(group, override)})


@login_required
def mobile_access_delete(request, group_id):
    """Clear a group's mobile access, returning it to the default."""
    from .models import GroupMobileAccess, GroupMobileTabPermission

    group = get_object_or_404(Group, id=group_id)
    GroupMobileAccess.objects.filter(group=group).delete()
    # The screen ticks too: left behind they went on restricting the role
    # while the message below said it was cleared.
    GroupMobileTabPermission.objects.filter(group=group).delete()
    messages.success(
        request,
        f"Mobile access cleared for “{group.name}” — it now sees every "
        "module its permissions allow.")
    return redirect("mobile_access")


@login_required
def master_import(request, tab_code):
    """Import a spreadsheet into a master, from the master's own page.

    Gated on the tab's *add* right, not on is_superuser: the people who
    maintain a master are the ones who should be able to load it, and the
    matrix already says who they are.

    GET returns the column template. POST validates; it only writes when
    ``commit`` is set, so a bad file is a list of row errors rather than a
    half-imported master.
    """
    from django.http import HttpResponse

    from .access import user_can
    from .services.bulk_import import IMPORTABLE, build_template_workbook, run_import, template_columns

    if tab_code not in IMPORTABLE:
        return JsonResponse({"error": "This page does not support import."}, status=404)
    if not user_can(request.user, tab_code, "add"):
        return JsonResponse(
            {"error": "You do not have permission to import into this page."},
            status=403)
    if request.FILES and not user_can(request.user, tab_code, "upload"):
        return JsonResponse(
            {"error": "You do not have Upload permission on this screen."},
            status=403)

    columns = template_columns(tab_code)

    if request.method == "GET":
        template = request.GET.get("template")
        if template == "csv":
            header = ",".join(columns) + "\r\n"
            response = HttpResponse(header, content_type="text/csv")
            response["Content-Disposition"] = (
                f'attachment; filename="{tab_code}_import_template.csv"')
            return response
        if template == "xlsx":
            # A real spreadsheet rather than a header row, so a "list" column
            # (a picklist-bound choice, a plain choices= field, or a
            # foreign-key looked up by code) is an actual Excel drop-down —
            # a pick instead of a guess at the exact spelling it needs.
            workbook = build_template_workbook(tab_code)
            response = HttpResponse(
                content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            response["Content-Disposition"] = (
                f'attachment; filename="{tab_code}_import_template.xlsx"')
            workbook.save(response)
            return response
        return JsonResponse({"columns": columns})

    upload = request.FILES.get("file")
    if not upload:
        return JsonResponse({"error": "Choose a file to import."}, status=400)

    commit = request.POST.get("commit") == "1"
    result, errors = run_import(tab_code, upload, upload.name, commit=commit)
    if result is None:
        return JsonResponse({"errors": [{"row": r, "message": m} for r, m in errors]},
                            status=400)

    totals = result.totals if hasattr(result, "totals") else {}
    return JsonResponse({
        "committed": commit,
        "rows": len(result.rows),
        "new": totals.get("new", 0),
        "updated": totals.get("update", 0),
        "skipped": totals.get("skip", 0),
        "invalid": totals.get("invalid", 0) + totals.get("error", 0),
        "errors": [{"row": r, "message": m} for r, m in errors[:50]],
        "more_errors": max(0, len(errors) - 50),
    })


@login_required
def global_search_api(request):
    """Dashboard search box — pages and master records in one response.

    The permission filtering lives in the service, keyed on the same tab codes
    the nav and the view-guard use, so a hit can never point somewhere the user
    would be bounced out of.
    """
    from .services.global_search import global_search

    return JsonResponse(global_search(request.user, request.GET.get("q", "")))


@login_required
def dashboard_widgets_api(request):
    """Dashboard widget data, fetched after the page paints.

    The dashboard is the most-loaded page in the ERP and some of these figures
    walk every supplier and customer, so the shell renders immediately and the
    numbers arrive here rather than blocking the first paint.
    """
    from .services.dashboard_widgets import dashboard_widgets, parse_filters

    filters = parse_filters(request.GET)
    return JsonResponse({"widgets": dashboard_widgets(
        request.user, filters, as_group=_preview_group(request),
        prefs_override=_preview_prefs(request))})


# X_FRAME_OPTIONS is DENY site-wide. The Dashboard Access preview frames this
# page from the same origin, so relax it here only — external sites still
# cannot frame the dashboard.
def _dashboard_or_landing(request):
    """The dashboard, or the first page they can open if it is switched off.

    Not enforced through the middleware: its denial redirects *to* home, so
    refusing home there would loop. If there is nowhere else to send them the
    dashboard still renders — an empty page beats a redirect cycle.
    """
    from .access import first_landing_url, user_sees_dashboard

    if not user_sees_dashboard(request.user):
        landing = first_landing_url(request.user)
        if landing and landing != request.path:
            return redirect(landing)
    return render(request, "home.html", _home_context(request))


# Both land on the dashboard, and both need a user: _home_context and
# home.html read request.user.employee, so an anonymous visitor rendered a
# broken page rather than being sent to the login form. The root URL now
# routes here, so this is also the entry point for someone arriving signed out.
@xframe_options_sameorigin
@login_required
def dashboard(request):
    return _dashboard_or_landing(request)


@login_required
def home(request):
    return _dashboard_or_landing(request)


def forgot_password_view(request):
    if request.method == "POST":
        # Implement password reset logic here
        email = request.POST.get("email")
        # Example: Send reset link or code to the user's email
        # (This part requires email configuration in Django)
        return JsonResponse(
            {"message": "Password reset instructions sent to your email."}
        )
    return render(request, "forget_password.html")


@login_required
def user_profile(request):
    """Save the signed-in user's own profile.

    The profile is a modal in the top navbar (see main_top_navbar.html), so this
    is a POST endpoint. A GET is someone following an old link to the page the
    modal replaced — send them home rather than serve a second, stale copy of
    the same form.
    """
    if request.method != "POST":
        return redirect("/")

    first_name = request.POST.get("first_name", "").strip()
    last_name = request.POST.get("last_name", "").strip()
    email = request.POST.get("email", "").strip()

    # Email is optional: branch logins often have no mailbox behind them, and
    # requiring one stopped those users saving a name change. Note that an
    # account without an email cannot be sent a password reset — the field is
    # worth filling, it is simply not worth blocking a save over.
    if not first_name:
        return JsonResponse({"error": "First name is required."}, status=400)

    user = request.user
    user.first_name = first_name
    user.last_name = last_name
    user.email = email
    user.save()
    return JsonResponse({"message": "Profile updated successfully."})


@login_required
def update_password(request):
    if request.method == "POST":
        old_password = request.POST.get("old_password")
        new_password = request.POST.get("new_password")
        confirm_password = request.POST.get("confirm_password")
        user = request.user

        if not user.check_password(old_password):
            return JsonResponse({"error": "Incorrect password."})

        if new_password != confirm_password:
            return JsonResponse({"error": "Passwords do not match."})

        user.set_password(new_password)
        user.save()
        return JsonResponse({"message": "Password updated successfully."})

    return render(request, "update_password.html")


@login_required
def ui_settings(request):
    """Per-person appearance settings — currently the navigation layout.

    The choice is this account's alone: two people on the same server can
    disagree, and nobody's screen changes until they come here. Saving
    redirects rather than re-rendering, so the new chrome is what draws.
    """
    profile, _ = UserProfile.objects.get_or_create(user=request.user)

    if request.method == "POST":
        layout = request.POST.get("nav_layout")
        valid = dict(UserProfile.NAV_LAYOUT_CHOICES)
        if layout not in valid:
            messages.error(request, "Please choose a valid layout.")
            return redirect("ui_settings")
        profile.nav_layout = layout
        profile.save(update_fields=["nav_layout"])
        messages.success(request, f"Layout changed to {valid[layout].lower()}.")
        return redirect("ui_settings")

    return render(request, "ui_settings.html", {
        "nav_layout": profile.nav_layout,
        "nav_layout_choices": UserProfile.NAV_LAYOUT_CHOICES,
    })


@login_required
def save_preferences(request):
    """Both display preferences, saved together from the Settings pane.

    The bars' own buttons still switch one thing on sight; this is the other
    way of making the same choice -- pick the pair, look at them, then apply.
    Nothing is written until Save, so a menu opened and closed again leaves
    the screen as it was.
    """
    if request.method == "POST":
        profile, _ = UserProfile.objects.get_or_create(user=request.user)
        fields = []
        theme = request.POST.get("theme")
        if theme in (UserProfile.THEME_LIGHT, UserProfile.THEME_DARK):
            profile.theme = theme
            fields.append("theme")
        layout = request.POST.get("layout")
        if layout in (UserProfile.NAV_SIDE, UserProfile.NAV_TOP):
            profile.nav_layout = layout
            fields.append("nav_layout")
        if fields:
            profile.save(update_fields=fields)
            messages.success(request, "Your settings are saved.")

    next_url = request.POST.get("next", "")
    if not next_url.startswith("/") or next_url.startswith("//"):
        next_url = "/"
    return redirect(next_url)


@login_required
def toggle_theme(request):
    """Light or dark, from the account menu, without leaving the page.

    The tiles name the theme they set rather than flipping whatever is
    stored, for the same reason the layout tiles do: two tiles on a page
    that has been open a while would otherwise both mean "the other one".
    """
    if request.method == "POST":
        profile, _ = UserProfile.objects.get_or_create(user=request.user)
        wanted = request.POST.get("theme")
        if wanted in (UserProfile.THEME_LIGHT, UserProfile.THEME_DARK):
            profile.theme = wanted
        else:
            profile.theme = (
                UserProfile.THEME_DARK if profile.theme == UserProfile.THEME_LIGHT
                else UserProfile.THEME_LIGHT
            )
        profile.save(update_fields=["theme"])

    next_url = request.POST.get("next", "")
    if not next_url.startswith("/") or next_url.startswith("//"):
        next_url = "/"
    return redirect(next_url)


@login_required
def toggle_nav_layout(request):
    """One-click flip of the same choice `ui_settings` saves, from a button
    that lives in the navbar itself rather than a page someone has to visit.
    Redirects back to wherever it was pressed, since the point is not
    leaving the page you were on."""
    if request.method == "POST":
        profile, _ = UserProfile.objects.get_or_create(user=request.user)
        # The account menu's tiles say which layout they mean, so pressing the
        # one already in use leaves it alone instead of flipping to the other.
        wanted = request.POST.get("layout")
        if wanted in (UserProfile.NAV_SIDE, UserProfile.NAV_TOP):
            profile.nav_layout = wanted
        else:
            profile.nav_layout = (
                UserProfile.NAV_SIDE if profile.nav_layout == UserProfile.NAV_TOP
                else UserProfile.NAV_TOP
            )
        profile.save(update_fields=["nav_layout"])

    next_url = request.POST.get("next", "")
    if not next_url.startswith("/") or next_url.startswith("//"):
        next_url = reverse("dashboard")
    return redirect(next_url)


def _user_page_context(viewer):
    """Rebuilt per render, not per request: after creating a user the page has
    to show them, and the free-employee list has to have lost the one just
    attached."""
    return {
        "users": User.objects.select_related("employee").order_by("username"),
        # Only employees not yet linked to a user can be attached to a new account.
        "employees": Employee.objects.filter(user__isnull=True),
        # Every employee, for the edit dialog: it has to offer the free ones
        # *and* the one this user already has, which is not free by definition.
        # Each option carries its current user so the dialog can tell them apart.
        "all_employees": Employee.objects.select_related("user").order_by("full_name"),
        # Admin roles are offered to superusers only, and so are the buttons on
        # an account that holds one.
        "groups": (Group.objects.all() if viewer.is_superuser
                   else Group.objects.exclude(id__in=admin_role_ids())),
        "locked_user_ids": (set() if viewer.is_superuser else set(
            User.objects.filter(Q(is_superuser=True) | Q(groups__id__in=admin_role_ids()))
            .values_list("id", flat=True))),
        # Drives the "View as" button. Read once here rather than per row.
        "impersonation_enabled": ImpersonationSettings.is_enabled(),
        # Whether to offer the second, write-enabled button beside it.
        "impersonation_writes": ImpersonationSettings.writes_allowed(),
    }


OWN_ACCESS_REFUSAL = "Only an administrator can change your own access."


def _holds_right(user, tab_code, action):
    """Whether *user* has been given *action* on a screen that decides what people may do.

    Stricter than ``user_can``: a role nothing has been saved for opens every
    other screen, but that must not hand out access. Administrators always may.
    """
    from .access import _tab_permission_qs, _user_is_unrestricted, action_q

    if _user_is_unrestricted(user):
        return True
    return _tab_permission_qs(user, tab_code=tab_code).filter(action_q(action)).exists()


def _is_administrator(user):
    from .access import _user_is_unrestricted

    return _user_is_unrestricted(user)


def _changes_own_groups(request, subject, wanted_ids):
    """True when someone who is not an administrator would change which groups
    they themselves belong to."""
    if subject.pk != request.user.pk or _is_administrator(request.user):
        return False
    wanted = {str(pk) for pk in wanted_ids if pk}
    return wanted != {str(pk) for pk in subject.groups.values_list("pk", flat=True)}


def _is_own_group(request, group_id):
    """True when someone who is not an administrator is acting on a group they
    belong to: its rights are their own."""
    if not str(group_id or "").isdigit() or _is_administrator(request.user):
        return False
    return request.user.groups.filter(pk=group_id).exists()


def _superuser_refusal(request, target=None, granting=False, roles=()):
    """A 403 when someone who is not a superuser reaches past what they may.

    Rights on the user screens manage staff accounts. Without this they also
    made superusers and Admins, and resetting the password of one handed it
    over. *roles* are the role ids being given.
    """
    if request.user.is_superuser:
        return None
    if target is not None and is_protected_account(target):
        return JsonResponse(
            {"error": "Only a superuser can change a superuser or Admin account."},
            status=403)
    if granting:
        return JsonResponse(
            {"error": "Only a superuser can create a superuser."}, status=403)
    if any(is_admin_role(role) for role in roles):
        return JsonResponse(
            {"error": "Only a superuser can give someone an Admin role."}, status=403)
    return None


@login_required
def create_user(request):

    if request.method == "POST":
        employee_id = request.POST.get("employee")
        username = request.POST.get("username")
        password = request.POST.get("password")
        confirm_password = request.POST.get("confirm_password")
        group_id = request.POST.get("group")
        is_superuser = request.POST.get("is_superuser", "off") == "on"

        refusal = _superuser_refusal(request, granting=is_superuser, roles=[group_id])
        if refusal:
            return refusal

        if password != confirm_password:
            return JsonResponse({"error": "Passwords do not match"}, status=400)

        # Save the user logic (example)
        try:
            user = User.objects.create_user(
                username=username,
                password=password,
                is_superuser=is_superuser,
            )
            if group_id:
                user.groups.add(group_id)
            user.save()

            # Linking an employee is optional — a user does not have to be an
            # employee to use the ERP.
            if employee_id:
                emp_obj = Employee.objects.get(id=employee_id)
                emp_obj.user = user
                emp_obj.save()

            # Rebuilt after the write, so the new account is on the list and
            # the employee just linked is no longer offered as free.
            return render(request, "create_user.html", _user_page_context(request.user))
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=500)

    return render(request, "create_user.html", _user_page_context(request.user))


@login_required
def update_user(request, user_id):
    if not _holds_right(request.user, "create_user", "edit"):
        return JsonResponse(
            {"error": "Changing a user needs the right to edit users."}, status=403)
    user = get_object_or_404(User, id=user_id)

    if request.method == "POST":
        username = request.POST.get("username")
        password = request.POST.get("password")
        confirm_password = request.POST.get("confirm_password")
        group_id = request.POST.get("group")
        is_superuser = request.POST.get("is_superuser", "off") == "on"

        refusal = _superuser_refusal(
            request, target=user, granting=is_superuser and not user.is_superuser,
            roles=[group_id])
        if refusal:
            return refusal
        if _changes_own_groups(request, user, [group_id]):
            return JsonResponse({"error": OWN_ACCESS_REFUSAL}, status=403)

        if User.objects.filter(username=username).exclude(id=user.id).exists():
            return JsonResponse({"error": "Username already exists."}, status=400)

        if password or confirm_password:
            if password != confirm_password:
                return JsonResponse({"error": "Passwords do not match."}, status=400)
            user.set_password(password)

        employee_id = (request.POST.get("employee") or "").strip()
        current = getattr(user, "employee", None)

        # Employee.user is one-to-one, so re-pointing it at someone else's
        # employee would silently unlink them. Refused instead, before anything
        # is written.
        if employee_id:
            chosen = Employee.objects.filter(id=employee_id).first()
            if not chosen:
                return JsonResponse({"error": "That employee no longer exists."},
                                    status=400)
            if chosen.user_id and chosen.user_id != user.id:
                return JsonResponse(
                    {"error": "%s is already linked to user %s."
                              % (chosen.full_name, chosen.user.username)},
                    status=400)

        user.username = username
        user.is_superuser = is_superuser
        user.save()

        user.groups.clear()
        if group_id:
            user.groups.add(group_id)

        # Detach first, so moving a user from one employee to another does not
        # leave both pointing at them.
        if current and str(current.id) != employee_id:
            current.user = None
            current.save(update_fields=["user"])
        if employee_id and (not current or str(current.id) != employee_id):
            chosen.user = user
            chosen.save(update_fields=["user"])

        return JsonResponse({"message": "User updated successfully."})

    return JsonResponse({"error": "Invalid request method."}, status=405)


def _last_active_superuser(user):
    """True when switching this account off would leave nobody who can switch
    it back on. The one state the Users page must not be able to reach."""
    if not (user.is_superuser and user.is_active):
        return False
    return not (User.objects.filter(is_superuser=True, is_active=True)
                .exclude(id=user.id).exists())


@login_required
def toggle_user_active(request, user_id):
    """Switch an account on or off.

    The everyday answer to "this person has left": Django refuses a login for
    an inactive user, so access stops at once, while everything they entered
    keeps its author. Deleting is for an account raised in error.
    """
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=405)

    user = get_object_or_404(User, id=user_id)
    refusal = _superuser_refusal(request, target=user)
    if refusal:
        return refusal
    if user.id == request.user.id:
        return JsonResponse(
            {"error": "You cannot deactivate the account you are signed in with."},
            status=400)
    if user.is_active and _last_active_superuser(user):
        return JsonResponse(
            {"error": "%s is the only active superuser. Promote someone else "
                      "first, or nobody can undo this." % user.username},
            status=400)

    user.is_active = not user.is_active
    user.save(update_fields=["is_active"])
    return JsonResponse({
        "is_active": user.is_active,
        "message": "%s is now %s." % (user.username,
                                      "active" if user.is_active else "inactive"),
    })


@login_required
def delete_user(request, user_id):
    """Remove an account outright.

    Refused where the record would take something with it that is not the
    user's own: a change request names who raised and who reviewed it, and
    those columns are PROTECTed precisely so an approval trail cannot lose its
    author. Deactivating is offered instead, which is what is wanted in almost
    every case anyway.
    """
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=405)

    user = get_object_or_404(User, id=user_id)
    refusal = _superuser_refusal(request, target=user)
    if refusal:
        return refusal
    if user.id == request.user.id:
        return JsonResponse(
            {"error": "You cannot delete the account you are signed in with."},
            status=400)
    if _last_active_superuser(user):
        return JsonResponse(
            {"error": "%s is the only active superuser. Promote someone else "
                      "first." % user.username},
            status=400)

    username = user.username
    try:
        with transaction.atomic():
            user.delete()
    except ProtectedError:
        return JsonResponse(
            {"error": "%s has approval history against their name and cannot be "
                      "deleted without it. Deactivate the account instead — they "
                      "lose access and the trail keeps its author." % username},
            status=400)
    # The linked employee survives: Employee.user is SET_NULL, so the person
    # stays on the HR master and can be given a new account.
    return JsonResponse({"message": "%s deleted." % username})


@login_required
def assign_groups(request):
    if request.method == "POST":
        user = get_object_or_404(User, id=request.POST.get("user"))
        selected_groups = request.POST.getlist("groups[]")
        refusal = _superuser_refusal(request, target=user, roles=selected_groups)
        if refusal:
            return refusal
        if _changes_own_groups(request, user, selected_groups):
            return JsonResponse({"error": OWN_ACCESS_REFUSAL}, status=403)

        user.groups.clear()
        for group_id in selected_groups:
            user.groups.add(Group.objects.get(id=group_id))

        return JsonResponse(
            {
                "message": "Groups updated successfully.",
                "updated_groups_html": "".join(
                    f"<span class='badge bg-info text-dark px-2 py-1'>{g.name}</span> "
                    for g in user.groups.all()
                ),
            }
        )
    context = {"users": User.objects.all(), "groups": Group.objects.all()}

    return render(request, "assign_permission.html", context)


@login_required
def manage_groups(request):
    """Create/edit a user group AND define its Web-Access permission matrix in a
    single page. A group's permissions are the matrix defined here."""
    if request.method == "POST":
        group_id = request.POST.get("group")
        group_name = (request.POST.get("name") or "").strip()
        # A name alone edits the group already called that, so it is checked too.
        target_id = group_id or (Group.objects.filter(name=group_name)
                                 .values_list("pk", flat=True).first())

        if _is_own_group(request, target_id):
            messages.error(request, OWN_ACCESS_REFUSAL + " You belong to this group.")
            return redirect(reverse("user_groups"))

        if not request.user.is_superuser:
            refused = None
            if is_admin_role(target_id):
                refused = "Only a superuser can change an Admin role."
            elif request.POST.get("access_type") == "admin":
                refused = "Only a superuser can make a role an Admin role."
            if refused:
                messages.error(request, refused)
                return redirect(reverse("user_groups"))

        if group_id:
            group = get_object_or_404(Group, id=group_id)
            if group_name and group_name != group.name:
                if Group.objects.filter(name=group_name).exclude(id=group.id).exists():
                    messages.error(request, f"A group named '{group_name}' already exists.")
                    return redirect(f"{reverse('user_groups')}?group={group.id}#webaccess")
                group.name = group_name
                group.save()
        elif group_name:
            group, _created = Group.objects.get_or_create(name=group_name)
        else:
            messages.error(request, "Group name is required.")
            return redirect("user_groups")

        return _persist_web_access(request, group)

    # GET: list of groups + the Web-Access editor for the selected group.
    groups = Group.objects.all().order_by("name")
    groups_with_permissions = []
    for group in groups:
        tab_count = group.tab_permissions.count()
        groups_with_permissions.append(
            {"name": group.name, "id": group.id, "tab_count": tab_count,
             "locked": not request.user.is_superuser and is_admin_role(group.id)}
        )

    context = {
        "groups": groups,
        "groups_with_permissions": groups_with_permissions,
        "creating": request.GET.get("new") == "1",
    }
    context.update(build_web_access_context(request.GET.get("group")))
    selected = context.get("wa_selected_group")
    context["role_locked"] = bool(
        selected and not request.user.is_superuser and is_admin_role(selected.id))
    # Four of the eight columns were decorative; Print is now enforced on
    # exports, and the editor says which of the rest still are.
    context["unenforced_actions"] = UNENFORCED_ACTIONS
    return render(request, "manage_groups.html", context)


#: What the Organisation tab's Role Defaults saves, and nothing else does.
ROLE_SCOPE_FIELDS = ("branches", "lines", "farms", "sectors",
                     "customer_groups", "supplier_groups")


def _role_is_set_up(group):
    """Whether anything is saved for this role's web access.

    Until then its users have full access, and giving it an access record ends
    that: a role with a record and no Web ticks may open nothing.  So only the
    Web tab may make the first one.
    """
    from .models import GroupAccessProfile, GroupTabPermission

    return (GroupAccessProfile.objects.filter(group=group).exists()
            or GroupTabPermission.objects.filter(group=group).exists())


def _role_setting_refusal(request, group):
    """Why this person may not change this role's access settings, or None."""
    if _is_own_group(request, group.id):
        return OWN_ACCESS_REFUSAL + " You belong to this group."
    if not request.user.is_superuser and is_admin_role(group.id):
        return "Only a superuser can change an Admin role."
    return None


SET_UP_FIRST = ("Save this role on the Web tab first. Until then its users have "
                "full access.")


def _role_from(value):
    value = str(value or "").strip()
    return Group.objects.filter(id=value).first() if value.isdigit() else None


@login_required
def role_data_scope(request):
    """User > User Access Groups > Organisation > Role Defaults: which records
    the users of one role may see.  Saves the data scope and nothing else."""
    from .models import GroupAccessProfile

    if request.method == "POST":
        group = _role_from(request.POST.get("group"))
        if group is None:
            messages.error(request, "Select a role first.")
            return redirect("role_data_scope")
        refusal = _role_setting_refusal(request, group)
        if refusal is None and not _role_is_set_up(group):
            refusal = SET_UP_FIRST
        if refusal:
            messages.error(request, refusal)
            return redirect(f"{reverse('role_data_scope')}?group={group.id}")

        with transaction.atomic():
            profile, _ = GroupAccessProfile.objects.get_or_create(group=group)
            for field in ROLE_SCOPE_FIELDS:
                setattr(profile, f"all_{field}",
                        request.POST.get(f"all_{field}") == "on")
            profile.save(update_fields=[f"all_{field}" for field in ROLE_SCOPE_FIELDS])
            for field in ROLE_SCOPE_FIELDS:
                getattr(profile, field).set(request.POST.getlist(f"{field}[]"))
        messages.success(request, f"Role defaults saved for “{group.name}”.")
        return redirect(f"{reverse('role_data_scope')}?group={group.id}")

    selected = _role_from(request.GET.get("group"))
    context = {"groups": Group.objects.order_by("name")}
    context.update(build_web_access_context(selected.id if selected else None))
    context["role_set_up"] = bool(selected) and _role_is_set_up(selected)
    context["role_refusal"] = (_role_setting_refusal(request, selected)
                               if selected else None)
    context["set_up_first"] = SET_UP_FIRST
    return render(request, "role_data_scope.html", context)


@login_required
def get_assigned_groups(request):
    from .access import user_can

    if not (user_can(request.user, "assign_groups", "view")
            or user_can(request.user, "create_user", "view")):
        return JsonResponse(
            {"error": "You do not have access to users' groups."}, status=403)
    user_id = request.GET.get("user_id")
    user = get_object_or_404(User, id=user_id)
    assigned_groups = list(user.groups.values_list("id", flat=True))
    all_groups = list(Group.objects.values("id", "name"))

    return JsonResponse({"groups": assigned_groups, "all_groups": all_groups})


@login_required
@require_POST
def delete_group(request):
    if request.method == "POST":
        group_id = request.POST.get("group_id")

        if not _holds_right(request.user, "user_groups", "delete"):
            return JsonResponse(
                {"error": "Deleting a group needs the right to delete User Access Groups."},
                status=403)
        # Losing a role can open everything, where it was the only one with anything saved.
        if _is_own_group(request, group_id):
            return JsonResponse(
                {"error": OWN_ACCESS_REFUSAL + " You belong to this group."}, status=403)

        if not request.user.is_superuser and is_admin_role(group_id):
            return JsonResponse(
                {"error": "Only a superuser can delete an Admin role."}, status=403)

        try:
            group = Group.objects.get(id=group_id)
            group.delete()
            return JsonResponse({"message": "Group deleted successfully."})

        except (Group.DoesNotExist, ValueError):
            # ValueError as well: an empty or non-numeric group_id raises on
            # the lookup itself, which is the same "not found" to the caller
            # and used to escape this handler as a 500.
            return JsonResponse({"error": "Group not found."}, status=400)


def _persist_web_access(request, group):
    """Persist the Web-Access matrix and access type for *group*. Returns a
    redirect back to the Manage-User-Groups page with the group pre-selected."""
    # --- Permission matrix ---------------------------------------------------
    for tab_code in ALL_TAB_CODES:
        values = {
            f"can_{action}": (request.POST.get(f"perm_{tab_code}_{action}") == "on"
                              if action_applies(tab_code, action) else None)
            for action in ACTIONS if action not in HIDDEN_COLUMNS
        }
        if any(values.values()):
            GroupTabPermission.objects.update_or_create(
                group=group, tab_code=tab_code, defaults=values
            )
        else:
            # Nothing ticked for this tab -> remove any stale row.
            GroupTabPermission.objects.filter(group=group, tab_code=tab_code).delete()

    # --- Access profile -------------------------------------------------------
    # Only Access Type is this tab's. The data scope belongs to Organisation and
    # the dashboard switch to Dashboard; this form does not send them, and a
    # missing tick box reads as "off", so writing them here would wipe them.
    profile, _ = GroupAccessProfile.objects.get_or_create(group=group)
    profile.access_type = request.POST.get("access_type", "sub_admin")
    # What the menu leaves out. The ticks above are the rights; this is only
    # which entries are listed, so it changes nothing anyone may do.
    profile.menu_hidden = clean_menu_keys(request.POST.getlist("menu_hide"))
    profile.save(update_fields=["access_type", "menu_hidden"])

    messages.success(request, f"Web access saved for group '{group.name}'.")
    return redirect(f"{reverse('user_groups')}?group={group.id}#webaccess")



# ---------------------------------------------------------------------------
# Per-user permissions
# ---------------------------------------------------------------------------

def _permission_matrix(saved_perms, hidden=()):
    """The Web-Access grid, given whatever rows answer for the subject.

    The same shape ``build_web_access_context`` builds for a group, so a user's
    matrix and a group's are the same grid in the same order — one of them
    quietly listing different tabs is exactly the confusion this page exists to
    remove.
    """
    matrix = []
    for ci, module in enumerate(MODULE_REGISTRY):
        sections = []
        for si, section in enumerate(module["sections"]):
            tabs = []
            for tab in section["tabs"]:
                code, label = tab[0], tab[1]
                perms = saved_perms.get(code, {})
                tabs.append({
                    "code": code, "label": label,
                    "key": menu_key("tab", code),
                    "hidden": menu_key("tab", code) in hidden,
                    "cells": [{"action": a, "checked": perms.get(a, False),
                               "applies": action_applies(code, a)}
                              for a in matrix_columns()],
                })
            skey = menu_key("sec", section_key(module["nav"], section["label"]))
            sections.append({"label": section_title(module["nav"], section["label"]), "mid": f"{ci}-{si}",
                             "tabs": tabs, "key": skey, "hidden": skey in hidden})
        nkey = menu_key("nav", module["nav"])
        matrix.append({"category": module["label"], "cid": str(ci),
                       "modules": sections, "key": nkey, "hidden": nkey in hidden})
    return matrix


@login_required
def user_permissions(request, user_id):
    """User > Users > Permissions — one person's own tab matrix.

    Groups answer "what may this role do", which is right until one person in a
    role needs something the rest of it does not. Giving them a group of their
    own works and leaves a group per person behind for whoever inherits the
    system, so this is the per-person answer instead.

    Switched on per user: while the switch is off nothing here applies and the
    groups answer exactly as they do today, which is what makes the page safe to
    open on an existing account.
    """
    from .models import UserProfile, UserTabPermission

    # The address belongs to no screen in the matrix, so the check is made here.
    if not _holds_right(request.user, "user_groups", "edit"):
        raise PermissionDenied(
            "Setting a person's permissions needs the right to edit User Access Groups.")
    subject = get_object_or_404(User, id=user_id)
    if request.method == "POST":
        if subject.pk == request.user.pk and not _is_administrator(request.user):
            raise PermissionDenied(OWN_ACCESS_REFUSAL)
        if _superuser_refusal(request, target=subject):
            raise PermissionDenied("Only a superuser can change a superuser or Admin account.")
    profile, _ = UserProfile.objects.get_or_create(user=subject)

    if request.method == "POST":
        individual = request.POST.get("individual_permissions") == "on"
        hidden_keys = clean_menu_keys(request.POST.getlist("menu_hide"))
        # What the form says, read once, so saving it for several people is the
        # same write run more than once rather than a second code path.
        posted = []
        for code in ALL_TAB_CODES:
            values = {f"can_{a}": (request.POST.get(f"perm_{code}_{a}") == "on"
                                   if action_applies(code, a) else None)
                      for a in ACTIONS if a not in HIDDEN_COLUMNS}
            if any(values.values()):
                posted.append((code, values))

        # "Also apply to": the same matrix and switch for other people. Each one
        # is held to the same rules as editing them on their own page.
        also, skipped = [], []
        for other in User.objects.filter(
                id__in=[i for i in request.POST.getlist("also") if str(i).isdigit()]
        ).exclude(pk=subject.pk):
            if _superuser_refusal(request, target=other) or (
                    other.pk == request.user.pk and not _is_administrator(request.user)):
                skipped.append(other.username)
            else:
                also.append(other)

        with transaction.atomic():
            for target in [subject, *also]:
                _write_user_matrix(target, individual, hidden_keys, posted)

        messages.success(
            request,
            "Permissions saved for %s — %s."
            % (subject.username,
               "their own matrix now applies" if individual
               else "their groups still apply, this matrix is switched off"))
        if also:
            messages.success(
                request, "The same matrix was applied to %s."
                % ", ".join(u.username for u in also))
        if skipped:
            messages.warning(
                request, "Not changed (not allowed for you): %s." % ", ".join(skipped))
        return redirect(reverse('create_user_permissions', args=[subject.id]))

    own_rows = list(UserTabPermission.objects.filter(user=subject))
    saved = {tp.tab_code: {a: row_grants(tp, a, own_rows) for a in ACTIONS}
             for tp in own_rows}
    hidden_now = set(profile.menu_hidden or ())

    # "Start from" fills the grid without saving anything, so it can be reviewed
    # and adjusted first: another person's own matrix, or a group's.
    copied_from, copy_note = None, ""
    spec = (request.GET.get("copy_from") or "").strip()
    kind, _sep, ident = spec.partition(":")
    if ident.isdigit() and kind in ("user", "group"):
        if kind == "user":
            source = User.objects.filter(pk=ident).exclude(pk=subject.pk).first()
            src_rows = list(UserTabPermission.objects.filter(user=source)) if source else []
            src_hidden = (getattr(getattr(source, "userprofile", None), "menu_hidden", None)
                          or []) if source else []
            label = source.username if source else ""
        else:
            source = Group.objects.filter(pk=ident).first()
            src_rows = list(source.tab_permissions.all()) if source else []
            src_hidden = (getattr(getattr(source, "access_profile", None), "menu_hidden", None)
                          or []) if source else []
            label = ("group " + source.name) if source else ""
        if source is None:
            copy_note = "That person or group was not found."
        elif not src_rows:
            copy_note = ("%s has no matrix of their own saved, so there is nothing to copy."
                         % label)
        else:
            saved = {tp.tab_code: {a: row_grants(tp, a, src_rows) for a in ACTIONS}
                     for tp in src_rows}
            hidden_now = set(src_hidden)
            copied_from = label
    # What the groups grant today, so the page can say what turning the switch
    # on would change rather than leaving it to be discovered afterwards.
    #
    # Counted the way access is actually decided — a tab is reachable when any
    # action is ticked — rather than by counting rows. Rows outnumber granted
    # tabs several times over, and quoting that number would overstate what the
    # user is about to lose.
    from .access import _any_action_q, allowed_view_tabs

    # Counted the way access is decided — a tab is reachable when any action is
    # ticked — using that rule rather than a second copy of it. While the switch
    # is on, allowed_view_tabs answers for the individual matrix, so the group's
    # own count has to be asked for directly.
    group_tabs = (
        allowed_view_tabs(subject) if not profile.individual_permissions
        else set(GroupTabPermission.objects
                 .filter(group__in=subject.groups.all())
                 .filter(_any_action_q())
                 .values_list("tab_code", flat=True)))

    return render(request, "user_permissions.html", {
        "subject": subject,
        "individual": profile.individual_permissions,
        "matrix": _permission_matrix(saved, hidden_now),
        "copied_from": copied_from,
        "copy_note": copy_note,
        "other_users": User.objects.filter(is_active=True).exclude(pk=subject.pk)
                           .order_by("username"),
        "all_groups": Group.objects.order_by("name"),
        "actions": matrix_columns(),
        "unenforced_actions": UNENFORCED_ACTIONS,
        "group_names": list(subject.groups.values_list("name", flat=True)),
        "group_tab_count": len(group_tabs),
        "own_tab_count": len(saved),
    })


def _write_user_matrix(target, individual, hidden_keys, posted):
    """Write one posted matrix (and its switch) to one person.

    Rewritten wholesale rather than merged: the form posts the whole grid, so a
    cleared tick has to become a missing row."""
    from .models import UserProfile, UserTabPermission

    profile, _ = UserProfile.objects.get_or_create(user=target)
    profile.individual_permissions = individual
    profile.menu_hidden = list(hidden_keys)
    profile.save(update_fields=["individual_permissions", "menu_hidden"])
    UserTabPermission.objects.filter(user=target).delete()
    UserTabPermission.objects.bulk_create(
        [UserTabPermission(user=target, tab_code=code, **values) for code, values in posted])


def build_web_access_context(selected_id):
    """Build the Web-Access matrix + scoping context for a selected group id
    (or an empty/defaults context when none is selected)."""
    from broiler.models import Branch, BroilerLine, BroilerFarm
    from inventory.models import Warehouse
    from sales.models import CustomerGroup
    from purchase.models import VendorGroup

    selected_group = None
    saved_perms = {}
    profile = None
    hidden = set()
    if selected_id:
        selected_group = get_object_or_404(Group, id=selected_id)
        group_rows = list(selected_group.tab_permissions.all())
        for tp in group_rows:
            saved_perms[tp.tab_code] = {a: row_grants(tp, a, group_rows) for a in ACTIONS}
        profile = getattr(selected_group, "access_profile", None)
        hidden = set(getattr(profile, "menu_hidden", None) or ())

    def _scope(field):
        if profile is None:
            return set()
        return set(getattr(profile, field).values_list("id", flat=True))

    # Pre-compute checked state per tab so the template only iterates. The matrix
    # follows the navbar: module (category row) -> section (Master/Transactions/
    # Reports, module row) -> tabs. `cid`/`mid` are stable ids for the header/row
    # "select all" toggles in the template.
    matrix = []
    for ci, module in enumerate(MODULE_REGISTRY):
        sections = []
        for si, section in enumerate(module["sections"]):
            mid = f"{ci}-{si}"
            tabs = []
            for tab in section["tabs"]:
                code, label = tab[0], tab[1]
                perms = saved_perms.get(code, {})
                tabs.append(
                    {
                        "code": code,
                        "label": label,
                        "key": menu_key("tab", code),
                        "hidden": menu_key("tab", code) in hidden,
                        "cells": [
                            {"action": a, "checked": perms.get(a, False),
                             "applies": action_applies(code, a)}
                            for a in matrix_columns()
                        ],
                    }
                )
            skey = menu_key("sec", section_key(module["nav"], section["label"]))
            sections.append({"label": section_title(module["nav"], section["label"]), "mid": mid, "tabs": tabs,
                             "key": skey, "hidden": skey in hidden})
        nkey = menu_key("nav", module["nav"])
        matrix.append(
            {"category": module["label"], "cid": str(ci), "modules": sections,
             "key": nkey, "hidden": nkey in hidden}
        )

    def _all_flag(flag):
        # Default to True (unrestricted) when no profile has been saved yet.
        return getattr(profile, flag) if profile else True

    def _opts(queryset, label_attr):
        return [
            {"id": obj.id, "label": getattr(obj, label_attr) or f"#{obj.id}"}
            for obj in queryset
        ]

    scopes = [
        {"label": "Branch", "field": "branches", "all": _all_flag("all_branches"),
         "options": _opts(Branch.objects.all(), "branch_name"),
         "selected": _scope("branches")},
        {"label": "Line", "field": "lines", "all": _all_flag("all_lines"),
         "options": _opts(BroilerLine.objects.all(), "description"),
         "selected": _scope("lines")},
        {"label": "Farm", "field": "farms", "all": _all_flag("all_farms"),
         "options": _opts(BroilerFarm.objects.all(), "farm_name"),
         "selected": _scope("farms")},
        {"label": "Sector", "field": "sectors", "all": _all_flag("all_sectors"),
         "options": _opts(Warehouse.objects.all(), "name"),
         "selected": _scope("sectors")},
        {"label": "Customer Group Access", "field": "customer_groups",
         "all": _all_flag("all_customer_groups"),
         "options": _opts(CustomerGroup.objects.all(), "code"),
         "selected": _scope("customer_groups")},
        {"label": "Supplier Group Access", "field": "supplier_groups",
         "all": _all_flag("all_supplier_groups"),
         "options": _opts(VendorGroup.objects.all(), "code"),
         "selected": _scope("supplier_groups")},
    ]

    return {
        "matrix": matrix,
        "actions": matrix_columns(),
        "wa_selected_group": selected_group,
        "profile": profile,
        "scopes": scopes,
    }


@login_required
def user_analytics(request):
    return render(request, "user_analytics.html")


@login_required
def user_attendance(request):
    return render(request, "user_attendance.html", {
        "users": User.objects.filter(is_active=True).order_by("username"),
    })


@login_required
def user_attendance_data(request):
    """One row per user per day: first login, last logout (if any) and the
    span between them — built from alerts.AuditLog's login/logout events
    rather than a separate tracking table, since that audit trail already
    records every one with who and when.

    A day with logins but no logout (closing the tab rather than signing
    out, the common case) still gets a row — just with no logout time or
    duration, not dropped. Grouped in Python rather than a DB-side
    date-trunc: the row count here is small enough that it's not worth
    tying the query to one database's date functions.
    """
    from alerts.models import AuditLog

    from_date = (request.GET.get("from_date") or "").strip()
    to_date = (request.GET.get("to_date") or "").strip()
    user_id = (request.GET.get("user") or "").strip()

    today = localtime().date()
    if not from_date:
        from_date = (today - datetime.timedelta(days=6)).isoformat()
    if not to_date:
        to_date = today.isoformat()

    qs = (AuditLog.objects
          .filter(event_type__in=("login", "logout"),
                  created_at__date__gte=from_date, created_at__date__lte=to_date,
                  performed_by_id__isnull=False)
          .select_related("performed_by")
          .order_by("performed_by_id", "created_at"))
    if user_id:
        qs = qs.filter(performed_by_id=user_id)

    # (user_id, local_date) -> {"first_login": dt, "last_logout": dt, "user": User}
    buckets = {}
    for row in qs:
        local_dt = localtime(row.created_at)
        key = (row.performed_by_id, local_dt.date())
        bucket = buckets.setdefault(key, {
            "user": row.performed_by, "date": local_dt.date(),
            "first_login": None, "last_logout": None,
        })
        if row.event_type == "login":
            if bucket["first_login"] is None or local_dt < bucket["first_login"]:
                bucket["first_login"] = local_dt
        else:
            if bucket["last_logout"] is None or local_dt > bucket["last_logout"]:
                bucket["last_logout"] = local_dt

    def duration_str(first, last):
        if not (first and last and last > first):
            return ""
        total_minutes = int((last - first).total_seconds() // 60)
        return f"{total_minutes // 60}h {total_minutes % 60}m"

    rows = sorted(buckets.values(), key=lambda b: (b["date"], b["user"].username), reverse=True)
    return JsonResponse([{
        "user_id": b["user"].id,
        "username": b["user"].username,
        "date": b["date"].isoformat(),
        "first_login": b["first_login"].strftime("%H:%M") if b["first_login"] else "",
        "last_logout": b["last_logout"].strftime("%H:%M") if b["last_logout"] else "",
        "duration": duration_str(b["first_login"], b["last_logout"]),
    } for b in rows], safe=False)


@login_required
def user_analytics_data(request):
    """Return analytics data as JSON for jQuery AJAX.

    Signed-in only. It lists every user's username, email and last login, and
    was once answered to anybody who asked, signed in or not; the User
    Analytics tab's own rights apply on top of this (see ``derive_tab``).
    """

    # User Registrations Per Day (Last 30 Days)
    today = localtime().date()
    past_30_days = today - datetime.timedelta(days=30)

    registrations = (
        User.objects.filter(date_joined__date__gte=past_30_days)
        .extra(select={"day": "date(date_joined)"})
        .values("day")
        .annotate(count=Count("id"))
        .order_by("day")
    )

    registration_dates = [r["day"].strftime("%Y-%m-%d") for r in registrations]
    registration_counts = [r["count"] for r in registrations]

    # User Role Distribution
    roles = {
        "Regular Users": User.objects.filter(
            is_staff=False, is_superuser=False
        ).count(),
        "Staff Users": User.objects.filter(is_staff=True, is_superuser=False).count(),
        "Super Admins": User.objects.filter(is_superuser=True).count(),
    }

    role_labels = list(roles.keys())
    role_counts = list(roles.values())

    # Users Per Group
    groups = Group.objects.annotate(user_count=Count("user"))
    group_labels = [g.name for g in groups]
    group_counts = [g.user_count for g in groups]

    # Last Login Data
    users = User.objects.all().values(
        "id", "username", "email", "last_login", "is_active"
    )
    user_data = []
    for user in users:
        last_login = (
            localtime(user["last_login"]).strftime("%b %d, %Y, %I:%M %p")
            if user["last_login"]
            else "Never"
        )
        user_data.append(
            {
                "id": user["id"],
                "username": user["username"],
                "email": user["email"],
                "last_login": last_login,
                "status": "Active" if user["is_active"] else "Inactive",
            }
        )

    return JsonResponse(
        {
            "registration_dates": registration_dates,
            "registration_counts": registration_counts,
            "role_labels": role_labels,
            "role_counts": role_counts,
            "group_labels": group_labels,
            "group_counts": group_counts,
            "users": user_data,
        }
    )


# ---------------------------------------------------------------------------
# Employee Organization Access Master
# ---------------------------------------------------------------------------

#: The dimensions this page edits, as (all-flag, m2m field, posted field name).
#: One list so the view, the summary and the row loader cannot disagree about
#: what the page holds.
_ORG_SCOPES = [
    ("all_companies", "companies", "companies"),
    ("all_branches", "branches", "branches"),
    ("all_warehouses", "warehouses", "warehouses"),
    ("all_farms", "farms", "farms"),
    ("all_sheds", "sheds", "sheds"),
    ("all_cost_centres", "cost_centres", "cost_centres"),
]


def warehouse_branch_map():
    """Warehouse id -> branch id, from the Office Mapping master.

    Warehouse carries no branch column — that was replaced by
    ``inventory.Mapping`` (TYPE_SECTOR_BRANCH) — so every branch-derived answer
    about warehouses reads through here. A warehouse nobody has mapped is
    absent, which is what puts it outside any branch's scope.
    """
    from inventory.models import Mapping

    return dict(Mapping.objects
                .filter(type=Mapping.TYPE_SECTOR_BRANCH, to_id__isnull=False)
                .values_list("from_id", "to_id"))


def _org_access_options():
    """Everything the pickers offer, in the order the page lays them out.

    Each row of a cascading dimension carries its parent, so the picker can
    narrow to it: choose two branches and the warehouse and farm lists show
    only what belongs to those two. Offering the rest and quietly dropping them
    on save would be worse than not offering them at all.
    """
    from account.models import CompanyProfile, OrganizationCentre
    from broiler.models import Branch, BroilerBatch, BroilerFarm, BroilerFarmShed

    branch_of = warehouse_branch_map()
    warehouses = list(Warehouse.objects.order_by("name"))
    for w in warehouses:
        # 0 rather than None: an unmapped warehouse belongs to no branch, and a
        # parent id no branch can ever have is what keeps it out of every
        # branch-narrowed list without a special case in the template.
        w.branch_id = branch_of.get(w.id, 0)

    return {
        "companies": CompanyProfile.objects.order_by("id"),
        "branches": Branch.objects.order_by("branch_name"),
        "warehouses": warehouses,
        "farms": BroilerFarm.objects.select_related("branch").order_by("farm_name"),
        "sheds": BroilerFarmShed.objects.select_related("farm").order_by(
            "farm__farm_name", "unit_no"),
        "cost_centres": OrganizationCentre.objects.order_by("name"),
        "batches": BroilerBatch.objects.select_related("broiler_farm")
                   .order_by("-id"),
    }


def _drop_out_of_scope(profile):
    """Remove selections that fall outside the dimension above them.

    A warehouse belongs to a branch (through Office Mapping) and a shed to a
    farm. Naming one whose parent is not in scope would grant a place the
    branch selection says the employee has nothing to do with — so it is not
    stored. The picker already hides these; this is the rule the picker is only
    the front of, for anything that posts without it.

    Only *named* selections are pruned. Under "All" there is nothing to prune,
    because the answer is derived from the parent to begin with.
    """
    from broiler.models import BroilerFarm

    if not profile.all_branches:
        branch_ids = set(profile.branches.values_list("id", flat=True))

        if not profile.all_warehouses:
            branch_of = warehouse_branch_map()
            profile.warehouses.set([
                w for w in profile.warehouses.values_list("id", flat=True)
                if branch_of.get(w) in branch_ids])

        if not profile.all_farms:
            profile.farms.set(profile.farms.filter(branch_id__in=branch_ids))

    if not profile.all_sheds:
        # The farms in scope: those named, or those of the branches when farms
        # are left on "All".
        if profile.all_farms:
            farms = (BroilerFarm.objects.all() if profile.all_branches
                     else BroilerFarm.objects.filter(
                         branch_id__in=profile.branches.values_list("id", flat=True)))
        else:
            farms = profile.farms.all()
        profile.sheds.set(profile.sheds.filter(farm__in=farms))


def _org_access_row(profile, totals):
    """One saved profile as the list renders it.

    Counts rather than names: a row that says "All (12)" and one that says "3"
    are the two things a reader is scanning for, and spelling out twelve
    warehouses in a table cell tells them less, not more.

    ``totals`` is passed in rather than counted here — it is the same for every
    row, and counting it per row is one query per dimension per employee.
    """
    def count(all_flag, field, total):
        return f"All ({total})" if getattr(profile, all_flag) \
            else str(getattr(profile, field).count())

    options = totals
    return {
        "profile": profile,
        "employee": profile.employee,
        "branches": count("all_branches", "branches", options["branches"]),
        "warehouses": count("all_warehouses", "warehouses", options["warehouses"]),
        "farms": count("all_farms", "farms", options["farms"]),
        "sheds": count("all_sheds", "sheds", options["sheds"]),
        "cost_centres": count("all_cost_centres", "cost_centres",
                              options["cost_centres"]),
        "batch_visibility": profile.get_batch_visibility_display(),
    }


@login_required
def employee_access(request):
    """User > Employee Organization Access — one employee's data scope.

    Permissions (which tabs, which actions) stay with the groups; this decides
    which *rows*. Where a profile exists it replaces the group's branch, farm
    and warehouse scope — see user.services.scoping — so an employee with no profile is
    scoped exactly as they were before this page existed.
    """
    from .models import EmployeeAccessProfile

    if request.method == "POST":
        return _save_employee_access(request)

    profiles = (EmployeeAccessProfile.objects
                .select_related("employee", "employee__designation")
                .prefetch_related("branches", "warehouses", "farms", "sheds",
                                  "cost_centres")
                .order_by("employee__full_name"))
    options = _org_access_options()
    totals = {k: len(v) if isinstance(v, list) else v.count()
              for k, v in options.items()}
    return render(request, "employee_access.html", {
        "employees": Employee.objects.select_related(
            "designation", "department", "user").order_by("full_name"),
        "options": options,
        "rows": [_org_access_row(p, totals) for p in profiles],
        "batch_choices": EmployeeAccessProfile.BATCH_VISIBILITY_CHOICES,
        # The role the tab bar came from, so going back keeps it chosen.
        "role_tab_group": _role_from(request.GET.get("group")),
    })


def _save_employee_access(request):
    from .models import EmployeeAccessProfile

    employee_id = request.POST.get("employee")
    if not employee_id:
        messages.error(request, "Choose whose access this is.")
        return redirect("employee_access")

    employee = get_object_or_404(Employee, pk=employee_id)
    with transaction.atomic():
        # One profile per employee, so saving the same person again edits
        # theirs rather than stacking a second scope nobody would see.
        profile, _ = EmployeeAccessProfile.objects.get_or_create(
            employee=employee)
        for all_flag, field, posted in _ORG_SCOPES:
            setattr(profile, all_flag, request.POST.get(f"all_{posted}") == "on")
            getattr(profile, field).set(request.POST.getlist(posted))
        # The picker narrows warehouses to the chosen branches and sheds to the
        # farms in scope, but the picker is not the rule. A selection that
        # falls outside its parent is dropped here too, so what is stored can
        # never grant more than the page showed.
        _drop_out_of_scope(profile)
        profile.batch_visibility = (request.POST.get("batch_visibility")
                                    or EmployeeAccessProfile.ALL_BATCHES)
        profile.batches.set(
            request.POST.getlist("batches")
            if profile.batch_visibility == EmployeeAccessProfile.SELECTED_BATCHES
            else [])
        profile.notes = (request.POST.get("notes") or "")[:250]
        profile.is_active = request.POST.get("is_active") == "on"
        profile.updated_by = request.user
        profile.save()

    messages.success(request, f"Access saved for {employee.full_name}.")
    return redirect("employee_access")


@login_required
def employee_access_row(request, pk):
    """One saved profile as JSON, for loading it back into the form."""
    from .models import EmployeeAccessProfile

    profile = get_object_or_404(EmployeeAccessProfile, pk=pk)
    data = {
        "id": profile.id,
        "employee": profile.employee_id,
        "batch_visibility": profile.batch_visibility,
        "batches": list(profile.batches.values_list("id", flat=True)),
        "notes": profile.notes,
        "is_active": profile.is_active,
    }
    for all_flag, field, posted in _ORG_SCOPES:
        data[f"all_{posted}"] = getattr(profile, all_flag)
        data[posted] = list(getattr(profile, field).values_list("id", flat=True))
    return JsonResponse(data)


@login_required
def employee_access_delete(request, pk):
    """Remove a profile — the employee falls back to their group's scope."""
    from .models import EmployeeAccessProfile

    profile = get_object_or_404(EmployeeAccessProfile, pk=pk)
    name = profile.employee.full_name
    profile.delete()
    messages.success(
        request, f"Access for {name} removed. They now follow their role's scope.")
    return redirect("employee_access")


@login_required
def employee_access_info(request, pk):
    """The read-only Employee Information panel for one employee."""
    employee = get_object_or_404(
        Employee.objects.select_related("designation", "department", "user"),
        pk=pk)
    user = employee.user
    return JsonResponse({
        # Same shape the list and the picker use — a bare 2263 beside an
        # EMP02263 in the table below reads as two different people.
        "employee_id": f"EMP{employee.employee_id:05d}" if employee.employee_id else "",
        "designation": getattr(employee.designation, "title", "") or "",
        "department": getattr(employee.department, "name", "") or "",
        # The role is whatever User Access gives the login — this page does not
        # set it, and says so by showing it and not offering to change it.
        "role": ", ".join(user.groups.values_list("name", flat=True)) if user else "",
        "login_status": ("Active" if user and user.is_active
                         else "Inactive" if user else "No login"),
        "date_of_joining": (employee.date_of_joining.strftime("%d-%b-%Y")
                            if employee.date_of_joining else ""),
    })


@login_required
def offline_sync_monitor(request):
    """User > Offline Sync Monitor — which phones are holding unsent work.

    The queue lives on the handset, so the ERP only knows what each device has
    reported (see api/sync.py). That is enough for the question the office
    actually has: whose round has not arrived, and how long it has been sitting
    there.

    Read-only on purpose. Nothing here can reach into a phone and make it sync,
    and a button implying otherwise would be a lie — the useful action is a
    phone call, so the page gives the name, the device and the elapsed time to
    make that call with.
    """
    from api.models import DeviceSyncState

    states = (DeviceSyncState.objects
              .select_related("user")
              .order_by("-last_seen_at"))

    # Warehouse, not branch: Employee has no branch FK — the two are joined
    # through the Office Mapping master — and the warehouse is the more useful
    # locator here anyway, being where the person actually reports.
    employees = {e.user_id: e for e in Employee.objects.select_related("warehouse")
                 .exclude(user_id=None)}
    rows = []
    for state in states:
        employee = employees.get(state.user_id)
        rows.append({
            "state": state,
            "employee": employee,
            "name": (employee.full_name if employee
                     else state.user.get_full_name() or state.user.username),
            "location": getattr(getattr(employee, "warehouse", None), "name", ""),
            "attention": state.needs_attention,
        })

    return render(request, "offline_sync_monitor.html", {
        "rows": rows,
        "totals": {
            "devices": len(rows),
            "pending": sum(r["state"].pending for r in rows),
            "failed": sum(r["state"].failed for r in rows),
            "conflicts": sum(r["state"].conflicts for r in rows),
            "attention": sum(1 for r in rows if r["attention"]),
        },
    })


def app_release_download(request):
    """/download/app-release/latest/ — 302s to the current release's APK.

    A stable link the app-version API hands out instead of the object
    storage URL directly: what gets shown and shared is this domain, not
    DigitalOcean's, and it always resolves to whichever release is current
    at the moment it is followed rather than the one that was current when
    a particular /app-version response was fetched. No auth — the same
    reasoning as AppVersionView: the client asking is often the one behind,
    and cannot be assumed to be able to log in first.
    """
    from django.http import Http404

    from .models import AppRelease

    latest = AppRelease.objects.first()
    if latest is None or not latest.apk_file:
        raise Http404("No release published yet.")
    return redirect(latest.apk_file.url)


# The app's JWT login and the web reports' session-cookie one are two
# different systems; this is the bridge between them — see
# user.api.MobileReportLinkView, which mints the token this view redeems.
MOBILE_LOGIN_SALT = "mobile-report-link"
# Long enough to cover the phone's own request + the in-app browser opening
# the link; short enough that a link leaked out of the app (a screenshot, a
# forwarded message) is useless within a minute of being minted.
MOBILE_LOGIN_MAX_AGE = 60

# Every report the in-app browser is allowed to land on. Checked against
# reverse(name), not against the raw path a caller sent, so this can never
# become an open redirect no matter what `next` contains.
MOBILE_REPORT_URL_NAMES = [
    # Broiler
    "live_flock_summary_report", "day_record_report", "broiler_batch_report",
    "chicks_placement_report", "feed_dispatch_stock_report", "lifting_report",
    "farm_detailed_daily_entry_report", "production_pl_report", "production_cost_report",
    "farmer_farm_report", "batch_wise_feed_scheduling_report", "gc_realization_report",
    # Farm Map & Route Planner. The phone gets the whole planner through the
    # in-app browser rather than a second, thinner one built natively: the page
    # already lays itself out for a phone, and a native map would mean a new
    # dependency and a new APK on every handset for a screen that is mostly a
    # map and a list.
    "farm_map_planner", "route_history", "route_reports", "visit_analytics",
    # Hatchery
    "hatchery_report", "egg_purchase_report", "incubation_report",
    "delivery_challan_report", "chick_sale_report",
    # Account
    "ledger_report", "profit_loss_report", "balance_sheet_report",
    "cost_center_report", "branch_summary_report", "journal_voucher_report",
    # Inventory
    "item_ledger_report", "stock_transfer_report", "stock_report",
    "item_summary_report", "negative_stock_report", "inventory_adjustment_report",
    "inventory_received_report", "inventory_issued_report",
    # Sales
    "customer_ledger", "customer_balance",
    # Purchase
    "purchase_report", "supplier_ledger", "supplier_balance",
    # HR
    "supervisor_trip_report",
]

# The web pages the phone has no screen of its own for (Mobile Access's WEB_SCREENS) open the same
# way. They are added here rather than listed twice, so a page cannot be offered without being
# allowed, or allowed without being offered. user.api.MobileReportLinkView also asks whether the
# user may view the page's tab before it mints the link.
from user.services.mobile_access import WEB_SCREEN_URLS as _WEB_SCREEN_URLS  # noqa: E402

MOBILE_REPORT_URL_NAMES += [name for name in _WEB_SCREEN_URLS.values()
                            if name not in MOBILE_REPORT_URL_NAMES]


def _is_allowed_report_path(path):
    for name in MOBILE_REPORT_URL_NAMES:
        try:
            if path == reverse(name):
                return True
        except Exception:
            continue
    return False


def mobile_login_link(request):
    """GET /mobile-login/?token=<signed>&next=<report path> — redeems a
    magic link minted for the phone's already-authenticated user (see
    user.api.MobileReportLinkView) and lands them on the report itself.

    No password crosses from the app to the browser: the token only proves
    "the app already knows who this is," logging that same user into this
    browser's own session same as a normal login would. Anything wrong with
    the token (missing, expired, forged, tampered) or the target (not on the
    report allowlist) just bounces to the ordinary login page rather than
    erroring — the token is single-purpose, so there is nothing to retry
    except asking the app for a fresh one.
    """
    from django.core import signing
    from django.http import Http404

    next_url = request.GET.get("next") or ""
    if not _is_allowed_report_path(next_url):
        raise Http404("Unknown report.")
    signer = signing.TimestampSigner(salt=MOBILE_LOGIN_SALT)
    try:
        user_id, _, session_pk = signer.unsign(
            request.GET.get("token") or "", max_age=MOBILE_LOGIN_MAX_AGE).partition("-")
    except signing.BadSignature:
        return redirect("login")
    user = User.objects.filter(pk=user_id, is_active=True).first()
    if user is None:
        return redirect("login")
    session = device_services.find_session(pk=session_pk, user=user) if session_pk else None
    if session_pk and (session is None or device_services.check(session)):
        return redirect("login")
    auth_login(request, user)
    # These pages are part of the phone's session, not a browser of their own.
    request.session[FROM_APP_KEY] = True
    if session is not None:
        request.session[SESSION_KEY] = session.pk
    else:
        request.session.pop(SESSION_KEY, None)
    return redirect(next_url)


# The key the real administrator's id is parked under while they are viewing
# the ERP as someone else. Its presence *is* the impersonation: the banner, the
# "stop" button and the audit attribution all key off it, and ending the
# session ends the impersonation with it.
IMPERSONATE_SESSION_KEY = "impersonator_id"

# Whether this impersonated session may change anything. Set once when it
# starts; absent or False means look but do not touch.
IMPERSONATE_WRITE_KEY = "impersonator_can_write"


@require_POST
@login_required
def impersonate_start(request, user_id):
    """User > Users > "View as" — open the ERP as another user.

    Support work on a permission complaint otherwise means asking someone for
    their password, which is the habit worth not teaching. This logs the
    administrator into the target's session instead, keeping their own id in
    ``IMPERSONATE_SESSION_KEY`` so the ERP can say whose hands are really on it.

    Deliberately narrow:

    * superusers only — the Web-Access matrix governs what a user may *do*,
      and borrowing an identity sits outside it;
    * a superuser may not be impersonated, so this cannot be used to climb;
    * inactive accounts are refused, same as an ordinary login refuses them;
    * no nesting — impersonating while impersonating would lose the thread back
      to the real account.

    Every start and stop is written to the log with both identities, because an
    action taken here is recorded against the target by everything downstream.
    """
    # The master switch first: off means the feature does not exist, whoever
    # is asking. Checked here and not only in the template, because hiding a
    # button is a courtesy and refusing the POST is the control.
    if not ImpersonationSettings.is_enabled():
        messages.error(
            request,
            "Viewing the ERP as another user is switched off. Turn it on in "
            "Admin > User > Impersonation Settings.",
        )
        return redirect("create_user")

    if not request.user.is_superuser:
        messages.error(request, "Only the super admin can view the ERP as another user.")
        return redirect("create_user")

    if request.session.get(IMPERSONATE_SESSION_KEY):
        messages.error(request, "You are already viewing as another user. Stop that first.")
        return redirect("home")

    target = get_object_or_404(User, pk=user_id)
    if target.pk == request.user.pk:
        messages.error(request, "You are already signed in as yourself.")
        return redirect("create_user")
    if target.is_superuser:
        messages.error(request, "A super admin cannot be viewed as — they already see everything.")
        return redirect("create_user")
    if not target.is_active:
        messages.error(request, f"{target.username} is deactivated and cannot be viewed as.")
        return redirect("create_user")

    # Read-only unless write access was both asked for on this click and
    # allowed globally. The mode is decided here, once, and carried in the
    # session: a session that began read-only cannot be talked into writing
    # later without stopping and starting again.
    wants_writes = request.POST.get("mode") == "write"
    writable = bool(wants_writes and ImpersonationSettings.writes_allowed())
    if wants_writes and not writable:
        messages.error(
            request,
            "Viewing as another user with write access is switched off. "
            "Turn it on in Admin > User > Impersonation Settings.",
        )
        return redirect("create_user")

    admin_id = request.user.pk
    admin_name = request.user.get_username()

    # auth_login cycles the session key, so stash the real id *after* it.
    auth_login(request, target, backend="django.contrib.auth.backends.ModelBackend")
    request.session[IMPERSONATE_SESSION_KEY] = admin_id
    request.session[IMPERSONATE_WRITE_KEY] = writable
    request.session.modified = True

    logger.warning(
        "IMPERSONATION START: %s (id=%s) is now viewing the ERP as %s (id=%s), %s",
        admin_name, admin_id, target.get_username(), target.pk,
        "READ-WRITE" if writable else "read-only",
    )
    if writable:
        messages.warning(
            request,
            f"You are now viewing the ERP as {target.get_username()} with write "
            "access. Anything you save is recorded against them.",
        )
    else:
        messages.warning(
            request,
            f"You are now viewing the ERP as {target.get_username()} "
            "(read-only). Saving and deleting are refused.",
        )
    return redirect("home")


@require_POST
@login_required
def impersonate_stop(request):
    """Hand the session back to the administrator who started it."""
    return _end_impersonation(request)


def _end_impersonation(request):
    """Restore the real administrator, for the banner's button and for logout.

    Shared rather than one calling the other because the button POSTs while the
    navbar's sign-out is an ordinary link, and ``require_POST`` would refuse it.
    """
    admin_id = request.session.get(IMPERSONATE_SESSION_KEY)
    if not admin_id:
        return redirect("home")

    viewed_as = request.user.get_username()
    admin = User.objects.filter(pk=admin_id, is_active=True, is_superuser=True).first()
    if admin is None:
        # The account that started this is gone or demoted: the safe landing is
        # signed out, not left wearing someone else's identity.
        auth_logout(request)
        messages.error(request, "Your administrator account is no longer available. Please sign in again.")
        return redirect("login")

    auth_login(request, admin, backend="django.contrib.auth.backends.ModelBackend")
    request.session.pop(IMPERSONATE_SESSION_KEY, None)
    request.session.pop(IMPERSONATE_WRITE_KEY, None)
    request.session.modified = True

    logger.warning(
        "IMPERSONATION STOP: %s (id=%s) stopped viewing the ERP as %s",
        admin.get_username(), admin.pk, viewed_as,
    )
    messages.success(request, f"You are signed in as {admin.get_username()} again.")
    return redirect("create_user")


@login_required
def duplicate_analyser(request):
    """User > Duplicate Entries — records that look like they were entered twice.

    Two problems, one question. A duplicated transaction double-counts
    something measured: two daily entries for a flock on one day book the
    mortality, culls and feed twice, and those run into the flock count, the
    FCR and the settlement. A duplicated master splits one real thing across
    two records, so half a farmer's history sits under one code and half under
    another.

    Reports, plus one decision: names legitimately repeat and a supplier can
    reuse a bill number across years, so somebody who knows the business can
    "Keep both" — the group stops being listed until another matching record
    joins it (see duplicate_dismiss). Nothing is deleted or merged from here.
    """
    from django.urls import NoReverseMatch, reverse
    from django.utils import timezone

    from user.access import allowed_view_tabs
    from user.services import duplicate_scan

    only = (request.GET.get("only") or "").strip() or None
    module = (request.GET.get("module") or "").strip() or None
    checks = duplicate_scan.run(only=only, module=module)
    # Each check links to the page its records are entered on, so "where do I
    # go and look" is a click rather than a hunt through the menus. A tab the
    # person cannot open is left unlinked rather than offered and refused.
    viewable = allowed_view_tabs(request.user)
    for check in checks:
        if check.tab and (viewable is None or check.tab in viewable):
            try:
                check.url = reverse(check.tab)
            except NoReverseMatch:
                check.url = ""
    totals = duplicate_scan.summary(checks)
    entry_checks = [c for c in checks if c.kind == "entry"]
    master_checks = [c for c in checks if c.kind == "master"]

    if (request.GET.get("export") or "").strip() == "csv":
        return _duplicate_csv(checks)

    from user.access import user_can
    from user.models import DuplicateDismissal

    resolved = list(DuplicateDismissal.objects.select_related("dismissed_by", "undone_by")[:300])
    return render(request, "duplicate_analyser.html", {
        "can_resolve": user_can(request.user, "duplicate_analyser", "edit"),
        "resolved": resolved,
        "resolved_active": sum(1 for d in resolved if not d.undone_at),
        "entry_checks": entry_checks,
        "master_checks": master_checks,
        # So a section whose checks all came back clean can say so, rather than
        # leaving a heading with nothing under it once they are folded away.
        "entry_clean": not any(c.groups or c.error for c in entry_checks),
        "master_clean": not any(c.groups or c.error for c in master_checks),
        "totals": totals,
        "only": only,
        "module": module,
        "modules": duplicate_scan.modules(duplicate_scan.run()) if module else duplicate_scan.modules(checks),
        # The scan runs when the page is opened, so "last run" is now. Stated
        # rather than implied, because a stale figure on a data-health page is
        # worse than none.
        "ran_at": timezone.localtime(),
    })


def _json_body(request):
    import json
    try:
        return json.loads(request.body or "{}")
    except (ValueError, TypeError):
        return {}


@login_required
@require_POST
def duplicate_dismiss(request):
    """"Keep both": the records in a group are genuinely separate.

    Needs edit rights on Duplicate Entries, since it hides the group from
    everybody. The ids are checked against the check's own model — two or
    more, all present — so a request cannot record a group that is not there.
    The labels come from the page and are kept only so the history reads.
    """
    from user.access import user_can
    from user.models import DuplicateDismissal
    from user.services import duplicate_scan

    if not user_can(request.user, "duplicate_analyser", "edit"):
        return JsonResponse({"error": "You do not have permission to resolve duplicates."}, status=403)
    from django.apps import apps

    data = _json_body(request)
    code = str(data.get("check") or "").strip()
    path = duplicate_scan.CHECK_MODELS.get(code)
    model = apps.get_model(path) if path else None
    try:
        ids = sorted({int(i) for i in str(data.get("ids") or "").split(",") if str(i).strip()})
    except ValueError:
        ids = []
    if model is None or len(ids) < 2:
        return JsonResponse({"error": "That group could not be found."}, status=400)
    if model.objects.filter(pk__in=ids).count() != len(ids):
        return JsonResponse({"error": "Some of these records no longer exist. Run the checks again."}, status=400)
    clip = lambda key, n: str(data.get(key) or "").strip()[:n]
    d = DuplicateDismissal.objects.create(
        check_code=code, record_ids=",".join(str(i) for i in ids),
        check_title=clip("title", 200), module=clip("module", 60),
        numbers=clip("numbers", 500), matched=clip("matched", 255),
        note=str(data.get("note") or "").strip()[:2000], dismissed_by=request.user)
    return JsonResponse({"message": "Kept both. This group will not be listed again unless another matching record appears.",
                         "id": d.id})


@login_required
@require_POST
def duplicate_undo(request):
    """Put a kept group back on the list. The history row stays, stamped."""
    from django.utils import timezone

    from user.access import user_can
    from user.models import DuplicateDismissal

    if not user_can(request.user, "duplicate_analyser", "edit"):
        return JsonResponse({"error": "You do not have permission to resolve duplicates."}, status=403)
    d = DuplicateDismissal.objects.filter(pk=_json_body(request).get("id"), undone_at__isnull=True).first()
    if d is None:
        return JsonResponse({"error": "Already undone, or not found."}, status=404)
    d.undone_by, d.undone_at = request.user, timezone.now()
    d.save(update_fields=["undone_by", "undone_at"])
    return JsonResponse({"message": "Undone. The group is listed again if its records still match."})


@login_required
def duplicate_record(request):
    """One record behind a duplicate row, for the dialog its number opens.

    Gated twice: the check has to be one the analyser knows, which is what
    decides the model, and the reader has to be allowed on the tab those
    records live on. Without the second test this would hand out rows from
    modules the person cannot open anywhere else in the app.
    """
    from user.access import allowed_view_tabs
    from user.services import duplicate_scan

    code = (request.GET.get("check") or "").strip()
    pk = (request.GET.get("id") or "").strip()
    if not pk.isdigit():
        return JsonResponse({"error": "Not found"}, status=404)

    tab = duplicate_scan.CHECK_TABS.get(code)
    viewable = allowed_view_tabs(request.user)
    if not tab or (viewable is not None and tab not in viewable):
        return JsonResponse({"error": "Not allowed"}, status=403)

    detail = duplicate_scan.record_detail(code, int(pk))
    if detail is None:
        return JsonResponse({"error": "Not found"}, status=404)
    return JsonResponse(detail)


def _duplicate_csv(checks):
    """The findings as a file, one row per record, so they can be worked
    through away from the screen or handed to somebody else."""
    import csv

    from django.http import HttpResponse

    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="duplicate-entries.csv"'
    writer = csv.writer(response)
    writer.writerow(["Check", "Module", "Kind", "Matched on", "Group", "Record"])
    for check in checks:
        for group in check.groups:
            for row in group.rows:
                writer.writerow([check.title, check.module, check.kind, check.matched_on,
                                 group.matched, " | ".join(row.cells)])
    return response
