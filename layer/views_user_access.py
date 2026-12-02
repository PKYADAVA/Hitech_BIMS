"""Layer > Settings > Access & Workflow > User Permissions: one person's own Layer settings.

Three parts, each taken from the person's groups until it is switched to their own: screen ticks, approval and
posted-entry rights, and unit, farm and shed access. Nothing outside Layer is read or written, with one
exception that adds no reach: for someone already on personal permissions for the whole ERP, the screen ticks
shown are the Layer rows of that one list, and saving changes those rows alone.

Who may change what: the page's Edit right is needed for any of it; screen ticks also need the right to edit
User Access Groups; unit, farm and shed access also needs the editor's own Layer access to be unlimited.
Nobody changes their own, and an administrator's access cannot be limited here.
"""
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_POST

from layer.models import (PERMISSION_TYPES, LayerBranch, LayerFarm, LayerFarmAccess, LayerShed, LayerShedAccess,
                          LayerUserAccess, LayerUserScreenPermission, LayerUserWorkflowPermission,
                          LayerWorkflowPermission)
from layer.scoping import access_for, access_of_groups
from layer.ui import parse_int

SCREEN_COLUMNS = LayerUserScreenPermission.COLUMNS
FLOW_ACTIONS = LayerWorkflowPermission.ACTIONS
LEVELS = (("units", "limit_units", LayerBranch), ("farms", "limit_farms", LayerFarm),
          ("sheds", "limit_sheds", LayerShed))
PART_NAMES = {"screens": "screen permissions", "approvals": "approval rights", "places": "unit, farm and shed access"}


def offered():
    """Whether the ERP asks Layer about people's own screen ticks. Without that, ticks saved here would change
    nothing, so they are not offered."""
    from user import access

    return getattr(access, "register_module_screen_rights", None) is not None


# ==========================================================================
# what the person has: from their groups, and of their own
# ==========================================================================
def _ticks(rows):
    """``{screen: columns held}`` from permission rows, as the ERP reads them: any tick opens the screen."""
    from user.access import ACTIONS

    held = {}
    for row in rows:
        columns = {c for c in SCREEN_COLUMNS if getattr(row, f"can_{c}")}
        if columns or any(getattr(row, f"can_{a}") for a in ACTIONS):
            held.setdefault(row.tab_code, set()).update(columns | {"view"})
    return held


def groups_configured(subject):
    from user.models import GroupAccessProfile, GroupTabPermission

    groups = subject.groups.all()
    return (GroupTabPermission.objects.filter(group__in=groups).exists()
            or GroupAccessProfile.objects.filter(group__in=groups).exists())


def group_screen_ticks(subject):
    """What the groups give on Layer's screens. Groups with nothing saved open every screen."""
    from layer.views_settings import layer_tabs
    from user.models import GroupTabPermission

    if not groups_configured(subject):
        return {code: set(applicable) for _s, code, _l, applicable in layer_tabs()}
    codes = [code for _s, code, _l, _a in layer_tabs()]
    return _ticks(GroupTabPermission.objects.filter(group__in=subject.groups.all(), tab_code__in=codes))


def _flows(rows):
    held = {}
    for row in rows:
        held.setdefault(row.doc_type, set()).update(a for a in FLOW_ACTIONS if getattr(row, f"can_{a}"))
    return held


def group_places(group_ids):
    """The unit, farm and shed lists that reach what these groups reach, as a person's own settings would
    hold them: ``{"units": ids or None, "farms": ..., "sheds": ...}``, ``None`` meaning not limited. Switching a
    person to their own settings starts from this, so that it takes nothing away and lifts nothing."""
    reach = access_of_groups(group_ids)
    if reach is None:
        return {"units": None, "farms": None, "sheds": None}
    if not (LayerFarmAccess.objects.filter(group_id__in=group_ids).exists()
            or LayerShedAccess.objects.filter(group_id__in=group_ids).exists()):
        return {"units": set(reach.units), "farms": None, "sheds": None}
    return {"units": None, "farms": set(reach.farms), "sheds": set(reach.sheds) if reach.shed_limited else None}


def own_places(own):
    return {key: (set(getattr(own, key).values_list("pk", flat=True)) if getattr(own, limit) else None)
            for key, limit, _model in LEVELS}


# ==========================================================================
# the page
# ==========================================================================
def _people():
    from user.models import GroupAccessProfile, UserProfile

    admin_groups = set(GroupAccessProfile.objects.filter(access_type="admin").values_list("group_id", flat=True))
    personal = set(UserProfile.objects.filter(individual_permissions=True).values_list("user_id", flat=True))
    mine = {row.user_id: row for row in LayerUserAccess.objects.all()}
    out = []
    for person in get_user_model().objects.filter(is_active=True).prefetch_related("groups").order_by("username"):
        groups = list(person.groups.all())
        admin = person.is_superuser or any(g.pk in admin_groups for g in groups)
        row = mine.get(person.pk)
        out.append({"user": person, "name": person.get_full_name() or person.username,
                    "groups": ", ".join(sorted(g.name for g in groups)) or "no group", "admin": admin,
                    "personal": person.pk in personal,
                    "own": bool(row and (row.own_screens or row.own_approvals or row.own_places))})
    return out


def context(request, tp):
    from layer.views_settings import COLUMNS, GROUPS_TAB, layer_tabs, organisation_levels, reach_summary, sections_for
    from user.access import user_can, uses_individual_permissions
    from user.models import UserTabPermission

    people = _people()
    wanted = parse_int(request.GET.get("user"))
    entry = (next((p for p in people if p["user"].pk == wanted), None)
             or next((p for p in people if not p["admin"] and p["user"].pk != request.user.pk), None)
             or (people[0] if people else None))
    ctx = {"people": people, "person": entry, "columns": COLUMNS, "item_count": len(layer_tabs()),
           "own_total": sum(1 for p in people if p["own"])}
    if entry is None:
        return ctx

    subject = entry["user"]
    own = LayerUserAccess.objects.filter(user=subject).first()
    personal = uses_individual_permissions(subject)
    own_self = subject.pk == request.user.pk
    editable = bool(tp["edit"] and not entry["admin"] and not own_self)
    may_screens = user_can(request.user, GROUPS_TAB, "edit") and offered()
    may_places = access_for(request.user) is None
    group_ids = list(subject.groups.values_list("pk", flat=True))

    modes = {
        "screens": "personal" if personal else "own" if own and own.own_screens else "groups",
        "approvals": "own" if own and own.own_approvals else "groups",
        "places": "own" if own and own.own_places else "groups",
    }
    if entry["admin"]:
        every = {code: set(applicable) for _s, code, _l, applicable in layer_tabs()}
        base_ticks = ticks = every
        base_flows = flows = {code: set(FLOW_ACTIONS) for code, _label in PERMISSION_TYPES}
        base_places = places = {"units": None, "farms": None, "sheds": None}
    else:
        base_ticks = group_screen_ticks(subject)
        if modes["screens"] == "personal":
            ticks = base_ticks = _ticks(UserTabPermission.objects.filter(user=subject))
        elif modes["screens"] == "own":
            ticks = _own_screen_ticks(subject)
        else:
            ticks = base_ticks
        base_flows = _flows(LayerWorkflowPermission.objects.filter(group_id__in=group_ids))
        flows = (_flows(LayerUserWorkflowPermission.objects.filter(user=subject))
                 if modes["approvals"] == "own" else base_flows)
        base_places = group_places(group_ids)
        places = own_places(own) if modes["places"] == "own" else base_places

    can = {"screens": editable and may_screens, "approvals": editable, "places": editable and may_places}
    ctx.update(
        modes=modes, can=can, editable=editable, own_self=own_self, may_screens=may_screens,
        screens_offered=offered(), own_access_limited=not may_places,
        groups_open=not entry["admin"] and not groups_configured(subject),
        groups_limit=access_of_groups(group_ids) is not None,
        sections=sections_for(ticks, flows, base_ticks, base_flows),
        organisation={"levels": organisation_levels(places, base_places),
                      "reach": reach_summary(None if entry["admin"] else access_for(subject))},
        every_shown=can["screens"],
        screens_off=not (can["screens"] and modes["screens"] in ("own", "personal")),
        wf_off=not (can["approvals"] and modes["approvals"] == "own"),
        org_off=not (can["places"] and modes["places"] == "own"),
        may_user_page=user_can(request.user, GROUPS_TAB, "view"))
    return ctx


def _own_screen_ticks(subject):
    held = {}
    for row in LayerUserScreenPermission.objects.filter(user=subject):
        columns = {c for c in SCREEN_COLUMNS if getattr(row, f"can_{c}")}
        if columns:
            held[row.tab_code] = columns | {"view"}
    return held


# ==========================================================================
# saving
# ==========================================================================
def _wanted_ticks(post):
    """``{screen: {column: ticked}}`` for the screens with anything ticked; any tick includes View."""
    from layer.views_settings import layer_tabs

    out = {}
    for _section, code, _label, applicable in layer_tabs():
        want = {a: f"tab_{code}_{a}" in post for a in applicable}
        if any(want.values()):
            want["view"] = True
            out[code] = want
    return out


def _write_own_screens(subject, post):
    LayerUserScreenPermission.objects.filter(user=subject).delete()
    # One by one, not in bulk: a bulk insert sends no signal, so the audit log would never hear of these rows
    # and Change History would show a removal with no matching addition.
    for code, want in _wanted_ticks(post).items():
        LayerUserScreenPermission(user=subject, tab_code=code, **{f"can_{a}": on for a, on in want.items()}).save()


def _write_personal_screens(subject, post):
    """The Layer rows of the person's ERP-wide list. Rows of other modules are not touched, nor the columns
    this page does not show on a row it keeps."""
    from layer.views_settings import layer_tabs
    from user.models import UserTabPermission

    wanted = _wanted_ticks(post)
    for _section, code, _label, _applicable in layer_tabs():
        if code not in wanted:
            UserTabPermission.objects.filter(user=subject, tab_code=code).delete()
            continue
        UserTabPermission.objects.update_or_create(
            user=subject, tab_code=code, defaults={f"can_{a}": on for a, on in wanted[code].items()})


def _write_own_approvals(subject, post):
    from layer.views_settings import workflow_actions

    LayerUserWorkflowPermission.objects.filter(user=subject).delete()
    rows = []
    for code, _label in PERMISSION_TYPES:
        allowed = workflow_actions(code)
        flags = {f"can_{a}": a in allowed and f"wf_{code}_{a}" in post for a in FLOW_ACTIONS}
        if any(flags.values()):
            rows.append(LayerUserWorkflowPermission(user=subject, doc_type=code, **flags))
    for row in rows:                                  # one by one so the audit log hears of each (see above)
        row.save()


def _write_own_places(own, post):
    for key, limit, model in LEVELS:
        limited = post.get(f"{key}_mode") == "some"
        setattr(own, limit, limited)
        chosen = [int(x) for x in post.getlist(key) if x.isdigit()] if limited else []
        getattr(own, key).set(model.objects.filter(pk__in=chosen))


def _refusal(request, subject):
    from user.access import _user_is_unrestricted

    if subject.pk == request.user.pk:
        return "You cannot change your own access. Someone else with the right has to."
    if _user_is_unrestricted(subject):
        return f"{subject.username} is an administrator and can always do everything. Nothing was changed."
    return ""


def _apply(request, subject, post):
    """Writes the parts the page sent. A part is sent with its switch; ticks are believed only with the
    ``<part>_ticks`` marker the page adds once its boxes can be changed, so that a page whose script did not
    run cannot save a person as having nothing."""
    from layer.views_settings import GROUPS_TAB
    from user.access import user_can, uses_individual_permissions

    own, _created = LayerUserAccess.objects.get_or_create(user=subject)
    saved = []

    def ticks_came(part):
        if f"{part}_ticks" in post:
            return True
        messages.error(request, "Part of the page did not arrive complete, so nothing was changed for "
                                f"{PART_NAMES[part]}. Reload the page and try again.")
        return False

    mode = post.get("screens_mode")
    if mode:
        personal = uses_individual_permissions(subject)
        if not user_can(request.user, GROUPS_TAB, "edit"):
            messages.error(request, "Screen permissions were not changed: that also needs the right to edit "
                                    "User Access Groups.")
        elif not offered():
            messages.error(request, "Screen permissions were not changed: this server cannot apply a person's "
                                    "own Layer ticks yet.")
        elif personal != (mode == "personal"):
            messages.error(request, "Screen permissions were not changed: their personal permission list was "
                                    "switched on or off since the page was opened. Reload it and try again.")
        elif mode == "personal":
            if ticks_came("screens"):
                _write_personal_screens(subject, post)
                saved.append("the Layer screens in their personal permission list")
        elif mode == "own":
            if ticks_came("screens"):
                own.own_screens = True
                _write_own_screens(subject, post)
                saved.append("their own screen permissions")
        elif mode == "groups" and own.own_screens:
            own.own_screens = False
            LayerUserScreenPermission.objects.filter(user=subject).delete()
            saved.append("screen permissions (back to their groups)")

    mode = post.get("approvals_mode")
    if mode == "own":
        if ticks_came("approvals"):
            own.own_approvals = True
            _write_own_approvals(subject, post)
            saved.append("their own approval rights")
    elif mode == "groups" and own.own_approvals:
        own.own_approvals = False
        LayerUserWorkflowPermission.objects.filter(user=subject).delete()
        saved.append("approval rights (back to their groups)")

    mode = post.get("places_mode")
    if mode:
        if access_for(request.user) is not None:
            messages.error(request, "Unit, farm and shed access was not changed: your own Layer access is limited, "
                                    "so an unrestricted user has to change it.")
        elif mode == "own":
            if ticks_came("places"):
                own.own_places = True
                _write_own_places(own, post)
                saved.append("their own unit, farm and shed access")
        elif mode == "groups" and own.own_places:
            own.own_places = False
            own.limit_units = own.limit_farms = own.limit_sheds = False
            for key, _limit, _model in LEVELS:
                getattr(own, key).clear()
            saved.append("unit, farm and shed access (back to their groups)")

    if own.own_screens or own.own_approvals or own.own_places:
        own.updated_by = request.user
        own.save()
    else:
        own.delete()
    return saved


@login_required
@require_POST
def user_access_update(request):
    from layer.views_settings import TAB
    from user.access import user_can

    if not user_can(request.user, TAB, "edit"):
        raise PermissionDenied("You are not allowed to change Layer access.")
    subject = get_object_or_404(get_user_model(), pk=parse_int(request.POST.get("user"), 0), is_active=True)
    refused = _refusal(request, subject)
    if refused:
        messages.error(request, refused)
    else:
        with transaction.atomic():
            saved = _apply(request, subject, request.POST)
        if saved:
            text = saved[0] if len(saved) == 1 else ", ".join(saved[:-1]) + " and " + saved[-1]
            messages.success(request, f"Saved {text} for {subject.username}.")
        else:
            messages.info(request, f"Nothing changed for {subject.username}.")
    return redirect(f"{reverse(TAB)}?tab=users&user={subject.pk}")
