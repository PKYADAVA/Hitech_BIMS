"""Layer > Settings > Access & Workflow: who may do what, and how documents are approved and posted.

The access tab works on one group at a time and writes to three places that already decide access, so
nothing here is a second copy of a permission:

* screen rights (view, create, edit, delete, export) are the ERP's Web-Access rows for Layer's tabs;
* approval and posted-entry rights are ``LayerWorkflowPermission``;
* unit, farm and shed lists are the three models ``layer.scoping`` reads.

**Screen rights reach beyond Layer.** A group nothing has ever been saved for may open every screen of the
ERP; its first saved row limits it everywhere. So rows are written for such a group only after an explicit
confirmation, changing them also needs the right to edit User Access Groups, and a group is never left with
nothing saved (which would give it everything back).

Imports nothing from ``layer.views`` at module level (which imports this module to wire the urls).
"""
import datetime
from datetime import date
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from layer.models import (DOC_TYPES, PERMISSION_TYPES, STANDARD_DOC, LayerBranch, LayerBranchAccess, LayerFarm,
                          LayerFarmAccess, LayerPermissionTemplate, LayerPostingSettings, LayerShed, LayerShedAccess,
                          LayerStockSettings, LayerSummarySettings, LayerUserAccess, LayerWorkflowConfig,
                          LayerWorkflowPermission)
from layer import views_user_access
from layer.registry import MODULE
from layer.scoping import access_for, access_of_groups
from layer.services import group_tools, setup_check
from layer.services import summary as summary_svc
from layer.ui import page, parse_int

TAB = "layer_workflow_settings"
GROUPS_TAB = "user_groups"                      # the ERP's User Access Groups screen
PAGES = [("users", "User Permissions", "fa-user-gear"),
         ("access", "Group Permissions", "fa-user-shield"), ("compare", "Compare Groups", "fa-code-compare"),
         ("history", "Change History", "fa-clock-rotate-left"), ("steps", "Approval Steps", "fa-diagram-project"),
         ("accounts", "Stock & Egg Accounts", "fa-boxes-stacked"), ("posting", "Ledger Posting", "fa-book"),
         ("summary", "WhatsApp Summary", "fa-paper-plane")]

#: The screen rights shown, in column order. "view" is held by any ticked right, as ``user_can`` reads it;
#: "print" is what the Excel and PDF downloads ask for.
COLUMNS = [("view", "View"), ("add", "Create"), ("edit", "Edit"), ("delete", "Delete"), ("print", "Export")]
WORKFLOW_LABELS = {"submit": "Submit", "verify": "Verify", "approve": "Approve", "post": "Post",
                   "cancel": "Cancel", "export": "Export", "edit": "Edit posted", "delete": "Delete posted"}
STANDARD_LABELS = {"edit": "Edit a standard in use", "delete": "Delete a standard in use"}


# ==========================================================================
# what can be ticked
# ==========================================================================
def _applicable(section, code):
    if section == "Reports":
        return ("view", "print")
    if section == "Dashboard":
        return ("view",)
    if section == "Settings":
        return ("view", "edit")
    return tuple(a for a, _ in COLUMNS)


def layer_tabs():
    """``[(section label, tab code, tab label, applicable actions)]`` in menu order."""
    return [(s["label"], t[0], t[1], _applicable(s["label"], t[0])) for s in MODULE["sections"] for t in s["tabs"]]


def doc_type_tabs():
    """``{tab code: document type}`` for the tabs that also have workflow rights."""
    from layer.views import DOCS

    out = {cfg["tab"]: cfg["doc_type"] for cfg in DOCS.values()}
    out["layer_standard_list"] = STANDARD_DOC
    return out


def workflow_actions(doc_type):
    return ["edit", "delete"] if doc_type == STANDARD_DOC else list(LayerWorkflowPermission.ACTIONS)


def starter_templates():
    """Three ready-made sets, built from the menu so a new screen is covered without editing them. None of
    them grants correcting or deleting posted entries: that is always ticked by hand."""
    tabs = layer_tabs()
    entry_sections = {"Egg Production", "Flock & Rearing", "Sales"}
    view_only = {code: ["view"] for section, code, _l, _a in tabs if section != "Settings"}
    data_entry = {code: (["view", "add", "edit"] if section in entry_sections else ["view"])
                  for section, code, _l, _a in tabs if section != "Settings"}
    supervisor = {code: list(actions) for section, code, _l, actions in tabs if section != "Settings"}
    docs = [code for code, _ in DOC_TYPES]
    return [
        {"key": "starter-view", "name": "View only", "description": "Open every Layer screen and report; change nothing.",
         "tabs": view_only, "workflow": {}},
        {"key": "starter-entry", "name": "Data entry",
         "description": "Enter and change daily flock, egg and sales entries, and submit them.",
         "tabs": data_entry, "workflow": {d: ["submit"] for d in docs}},
        {"key": "starter-supervisor", "name": "Supervisor",
         "description": "All screen rights, and every approval step through posting. Not posted-entry correction.",
         "tabs": supervisor, "workflow": {d: ["submit", "verify", "approve", "post", "cancel", "export"] for d in docs}},
    ]


def _all_templates():
    saved = [{"key": f"saved-{t.pk}", "pk": t.pk, "name": t.name, "description": t.description,
              "tabs": t.tabs, "workflow": t.workflow} for t in LayerPermissionTemplate.objects.all()]
    return starter_templates() + saved


# ==========================================================================
# one group's state
# ==========================================================================
def _is_admin_group(group):
    from user.models import GroupAccessProfile

    return GroupAccessProfile.objects.filter(group=group, access_type="admin").exists()


def _is_configured(group):
    """Whether anything has been saved for the group in Web Access. Until then it may open everything."""
    from user.models import GroupAccessProfile, GroupTabPermission

    return (GroupTabPermission.objects.filter(group=group).exists()
            or GroupAccessProfile.objects.filter(group=group).exists())


def _is_own_group(request, group):
    """Whether this group's rights are the signed-in person's own, and they are not an administrator."""
    from user.access import _user_is_unrestricted

    return not _user_is_unrestricted(request.user) and request.user.groups.filter(pk=group.pk).exists()


def _would_lose_access(group):
    """Active members who can open everything today only because nothing is saved for any of their groups."""
    from user.access import user_has_any_matrix_config

    return sum(1 for u in group.user_set.filter(is_active=True, is_superuser=False)
               if not user_has_any_matrix_config(u))


def _group_list():
    from user.models import GroupAccessProfile, GroupTabPermission

    admins = set(GroupAccessProfile.objects.filter(access_type="admin").values_list("group_id", flat=True))
    configured = set(GroupTabPermission.objects.values_list("group_id", flat=True)) | set(
        GroupAccessProfile.objects.values_list("group_id", flat=True))
    limited = set()
    for model in (LayerBranchAccess, LayerFarmAccess, LayerShedAccess):
        limited |= set(model.objects.values_list("group_id", flat=True))
    return [{"group": g, "users": g.members, "admin": g.pk in admins, "open": g.pk not in configured,
             "limited": g.pk in limited}
            for g in Group.objects.annotate(members=Count("user")).order_by("name")]


def _matrix(group):
    from user.access import ACTIONS
    from user.models import GroupTabPermission

    ticks = {}
    for row in GroupTabPermission.objects.filter(group=group):
        held = {a for a, _title in COLUMNS if getattr(row, f"can_{a}")}
        if held or any(getattr(row, f"can_{a}") for a in ACTIONS):
            ticks[row.tab_code] = held | {"view"}
    flows = {p.doc_type: {a for a in LayerWorkflowPermission.ACTIONS if getattr(p, f"can_{a}")}
             for p in LayerWorkflowPermission.objects.filter(group=group)}
    return sections_for(ticks, flows, ticks, flows)


def sections_for(ticks, flows, base_ticks, base_flows):
    """The permission table. ``ticks`` ``{screen: rights}`` and ``flows`` ``{document: rights}`` are what is
    shown; the ``base`` pair is what the person's groups give, which a box returns to when a part is switched
    back to them."""
    docs = doc_type_tabs()
    sections = []
    for section, code, label, applicable in layer_tabs():
        if not sections or sections[-1]["label"] != section:
            sections.append({"label": section, "key": f"s{len(sections)}", "rows": []})
        cells = [{"action": a, "applies": a in applicable, "on": a in ticks.get(code, ()),
                  "base": a in base_ticks.get(code, ())} for a, _title in COLUMNS]
        flow = None
        if code in docs:
            doc_type = docs[code]
            labels = STANDARD_LABELS if doc_type == STANDARD_DOC else WORKFLOW_LABELS
            items = [{"action": a, "label": labels[a], "on": a in flows.get(doc_type, ()),
                      "base": a in base_flows.get(doc_type, ())} for a in workflow_actions(doc_type)]
            flow = {"doc": doc_type, "items": items, "count": sum(1 for i in items if i["on"]),
                    "posted": doc_type != STANDARD_DOC}
        sections[-1]["rows"].append({"code": code, "label": label, "cells": cells, "workflow": flow})
    return sections


def _listed(model, field, group):
    row = model.objects.filter(group=group).first()
    return None if row is None else set(getattr(row, field).values_list("pk", flat=True))


def _organisation(group):
    """The unit, farm and shed pickers, and what the group's saved lists reach on their own."""
    chosen = {"units": _listed(LayerBranchAccess, "branches", group),
              "farms": _listed(LayerFarmAccess, "farms", group),
              "sheds": _listed(LayerShedAccess, "sheds", group)}
    return {"levels": organisation_levels(chosen, chosen), "reach": reach_summary(access_of_groups([group.pk]))}


def organisation_levels(chosen, base):
    """The three pickers. ``chosen`` / ``base``: ``{level: ids, or None where not limited}``."""
    units = list(LayerBranch.objects.order_by("name"))
    farms = list(LayerFarm.objects.select_related("branch").order_by("branch__name", "name"))
    sheds = list(LayerShed.objects.select_related("farm").order_by("farm__name", "name"))

    def level(key, title, every, some, items):
        held, given = chosen[key], base[key]
        return {"key": key, "title": title, "every": every, "some": some, "limited": held is not None,
                "base_limited": given is not None,
                "items": [dict(i, on=held is not None and i["pk"] in held,
                               base=given is not None and i["pk"] in given) for i in items]}

    return [
        level("units", "Unit access", "All units", "Selected units",
              [{"pk": u.pk, "name": u.name, "parent": "", "under": ""} for u in units]),
        level("farms", "Farm access", "All farms", "Assigned farms",
              [{"pk": f.pk, "name": f.name, "parent": f.branch_id, "under": f.branch.name} for f in farms]),
        level("sheds", "Shed access", "All sheds", "Selected sheds",
              [{"pk": s.pk, "name": s.name, "parent": s.farm_id, "under": s.farm.name} for s in sheds]),
    ]


def reach_summary(reach):
    """How many farms and sheds an ``Access`` reaches, or ``None`` for no limit."""
    if reach is None:
        return None
    sheds = list(LayerShed.objects.values_list("pk", "farm_id"))
    open_sheds = reach.sheds if reach.shed_limited else {pk for pk, farm in sheds if farm in reach.farms}
    return {"farms": len(reach.farms), "sheds": len(open_sheds), "all_farms": LayerFarm.objects.count(),
            "all_sheds": len(sheds)}


def _access_context(request, groups, tp):
    from user.access import user_can
    from user.models import UserProfile

    wanted = parse_int(request.GET.get("group"))
    entry = next((g for g in groups if g["group"].pk == wanted), groups[0] if groups else None)
    ctx = {"selected": entry, "columns": COLUMNS, "item_count": len(layer_tabs()),
           "may_new_group": user_can(request.user, GROUPS_TAB, "add"),
           "may_open_groups": user_can(request.user, GROUPS_TAB, "view")}
    if entry is None:
        return ctx
    group = entry["group"]
    may_screens = user_can(request.user, GROUPS_TAB, "edit")
    own_group = _is_own_group(request, group)
    editable = bool(tp["edit"] and not entry["admin"] and not own_group)
    templates = _all_templates()
    ctx.update(
        sections=_matrix(group), organisation=_organisation(group), editable=editable, own_group=own_group,
        screens_editable=editable and may_screens, may_screens=may_screens,
        org_editable=editable and access_for(request.user) is None, own_access_limited=access_for(request.user) is not None,
        would_lose=_would_lose_access(group) if entry["open"] else 0,
        individual=UserProfile.objects.filter(user__groups=group, individual_permissions=True).count(),
        with_own=LayerUserAccess.objects.filter(user__groups=group).filter(
            Q(own_screens=True) | Q(own_approvals=True) | Q(own_places=True)).count(),
        every_shown=editable and may_screens, screens_off=not (editable and may_screens) or entry["open"],
        wf_off=not editable, org_off=not (editable and access_for(request.user) is None),
        templates=templates,
        template_data={t["key"]: {"name": t["name"], "tabs": t["tabs"], "workflow": t["workflow"]}
                       for t in templates})
    return ctx


# ==========================================================================
# the page
# ==========================================================================
@login_required
def workflow_settings(request):
    from user.access import tab_action_perms

    current = request.GET.get("tab")
    if current not in {p[0] for p in PAGES}:
        # an address that names a group is asking for the group view
        current = "access" if request.GET.get("group") else "users"
    groups = _group_list()
    ctx = {"pages": PAGES, "current": current, "group_total": len(groups)}
    if current == "users":
        ctx.update(views_user_access.context(request, tab_action_perms(request.user, TAB)))
    elif current == "access":
        ctx["groups"] = groups
        ctx.update(_access_context(request, groups, tab_action_perms(request.user, TAB)))
    elif current == "compare":
        picked = [n for n in (parse_int(x) for x in request.GET.getlist("g")) if n][:group_tools.MAX_COMPARED]
        slots = [{"n": n + 1, "chosen": picked[n] if n < len(picked) else None}
                 for n in range(group_tools.MAX_COMPARED)]
        ctx.update(groups=groups, picked=picked, slots=slots, max_compared=group_tools.MAX_COMPARED,
                   compare=group_tools.compare(picked) if len(picked) >= 2 else None)
    elif current == "history":
        query = (request.GET.get("q") or "").strip()
        ctx.update(history=group_tools.history(query), q=query, history_limit=group_tools.HISTORY_LIMIT)
    elif current == "steps":
        admins = {g["group"].pk for g in groups if g["admin"]}
        takers = setup_check.step_takers(LayerWorkflowPermission.objects.select_related("group"), admins)
        ctx["configs"] = [{"code": c, "label": l, "cfg": LayerWorkflowConfig.for_doc(c), "takers": takers[c]}
                          for c, l in DOC_TYPES]
    elif current in ("accounts", "posting"):
        from account.models import ChartOfAccount
        from inventory.models import Item

        stock, posting = LayerStockSettings.get_solo(), LayerPostingSettings.get_solo()
        ctx.update(stock_settings=stock, posting=posting,
                   accounts=ChartOfAccount.objects.filter(is_postable=True).order_by("code"),
                   items=Item.objects.active().order_by("item_code"))
        if current == "accounts":
            marks = setup_check.stock_marks(stock)
            ctx.update(marks=marks, setup=setup_check.stock_summary(marks))
        else:
            marks = setup_check.posting_marks(posting)
            ctx.update(marks=marks, state=setup_check.posting_state(posting, marks))
    else:
        from notification.models import WhatsappTemplate

        summary_cfg = LayerSummarySettings.get_solo()
        ctx.update(summary_cfg=summary_cfg, summary_preview=summary_svc.build(timezone.localdate())["text"],
                   summary_template=WhatsappTemplate.objects.filter(key=summary_cfg.template_key).first())
    return page(request, "layer_workflow_settings.html", TAB, ctx)


def _back(tab, group=None):
    url = f"{reverse(TAB)}?tab={tab}"
    return redirect(url + (f"&group={group.pk}" if group is not None else ""))


# ==========================================================================
# saving
# ==========================================================================
def _write_workflow(group, post):
    for code, _label in PERMISSION_TYPES:
        allowed = workflow_actions(code)
        flags = {f"can_{a}": a in allowed and f"wf_{code}_{a}" in post for a in LayerWorkflowPermission.ACTIONS}
        if any(flags.values()):
            LayerWorkflowPermission.objects.update_or_create(group=group, doc_type=code, defaults=flags)
        else:
            LayerWorkflowPermission.objects.filter(group=group, doc_type=code).delete()


def _write_screens(group, post):
    """Layer's rows of the Web-Access matrix for one group. Rows of other modules are never touched, nor are
    the columns this page does not show on rows it keeps."""
    from user.access import ACTIONS
    from user.models import GroupTabPermission

    for _section, code, _label, applicable in layer_tabs():
        want = {a: f"tab_{code}_{a}" in post for a in applicable}
        if not any(want.values()):
            GroupTabPermission.objects.filter(group=group, tab_code=code).delete()
            continue
        want["view"] = True
        GroupTabPermission.objects.update_or_create(
            group=group, tab_code=code, defaults={f"can_{a}": on for a, on in want.items()})
    if not _is_configured(group):
        # With nothing saved at all the group would be back to opening everything. A row with nothing ticked
        # keeps it limited to nothing. (An access profile would do too, but it also changes which records the
        # group's users see in other modules.)
        GroupTabPermission.objects.create(group=group, tab_code=TAB, **{f"can_{a}": False for a in ACTIONS})


def _write_lists(group, post):
    for key, model, field, source in (("units", LayerBranchAccess, "branches", LayerBranch),
                                      ("farms", LayerFarmAccess, "farms", LayerFarm),
                                      ("sheds", LayerShedAccess, "sheds", LayerShed)):
        mode = post.get(f"{key}_mode")
        if mode == "all":
            model.objects.filter(group=group).delete()
        elif mode == "some":
            row, _created = model.objects.get_or_create(group=group)
            getattr(row, field).set(source.objects.filter(
                pk__in=[int(x) for x in post.getlist(key) if x.isdigit()]))


def _save_access(request, group):
    from user.access import user_can

    post = request.POST
    if _is_admin_group(group):
        messages.info(request, f"{group.name} is an administrator group and can always do everything. "
                               "Nothing was changed.")
        return
    if _is_own_group(request, group):
        messages.error(request, f"Nothing was changed. You belong to {group.name}, and only an administrator can "
                                "change your own access.")
        return
    _write_workflow(group, post)
    saved = ["approval rights"]
    if "screens" in post:
        if not user_can(request.user, GROUPS_TAB, "edit"):
            messages.error(request, "Screen permissions were not changed: that also needs the right to edit "
                                    "User Access Groups.")
        elif not _is_configured(group) and "confirm_restrict" not in post:
            messages.error(request, f"Screen permissions were not changed. {group.name} can open every screen "
                                    "today; confirm that you want to limit it first.")
        else:
            _write_screens(group, post)
            saved.insert(0, "screen permissions")
    if "org" in post:
        if access_for(request.user) is not None:
            messages.error(request, "Unit, farm and shed access was not changed: your own Layer access is limited, "
                                    "so an unrestricted user has to change it.")
        else:
            _write_lists(group, post)
            saved.append("unit, farm and shed access")
    text = saved[0] if len(saved) == 1 else ", ".join(saved[:-1]) + " and " + saved[-1]
    messages.success(request, f"Saved {text} for {group.name}.")


def _save_steps(request):
    unchecked = []                                   # asked for a second person with no step for them to take
    for code, label in DOC_TYPES:
        cfg = LayerWorkflowConfig.for_doc(code)
        cfg.require_verify = f"verify_{code}" in request.POST
        cfg.require_approve = f"approve_{code}" in request.POST
        wanted = f"separate_{code}" in request.POST
        cfg.separate_checker = wanted and (cfg.require_verify or cfg.require_approve)
        if wanted and not cfg.separate_checker:
            unchecked.append(str(label))
        cfg.save()
    if unchecked:
        messages.error(request, "A different person can be required only where there is a Verification or "
                                f"Approval step, so it was left off for: {', '.join(unchecked)}.")
    messages.success(request, "Approval steps saved.")


def _chosen_account(post, field):
    from account.models import ChartOfAccount

    raw = post.get(field, "")
    return ChartOfAccount.objects.filter(pk=raw, is_postable=True).first() if raw.isdigit() else None


def _save_accounts(request):
    from inventory.models import Item

    post = request.POST
    stock = LayerStockSettings.get_solo()
    for field in ("feed_account", "medicine_account", "egg_account", "packing_account"):
        setattr(stock, field, _chosen_account(post, field))
    raw_item = post.get("ungraded_egg_item", "")
    stock.ungraded_egg_item = Item.objects.filter(pk=raw_item).first() if raw_item.isdigit() else None
    try:
        limit = Decimal(post.get("max_defect_pct", "") or stock.max_defect_pct)
        if 0 <= limit <= 100:
            stock.max_defect_pct = limit
    except InvalidOperation:
        pass
    stock.save()
    messages.success(request, "Stock and egg settings saved.")


def _save_posting(request):
    post = request.POST
    posting = LayerPostingSettings.get_solo()
    posting.enabled = "posting_enabled" in post
    raw_cutoff = (post.get("posting_cutoff") or "").strip()
    try:
        posting.cutoff_date = date.fromisoformat(raw_cutoff) if raw_cutoff else None
    except ValueError:
        messages.error(request, "The posting cutoff date was not a valid date; it was left as it was.")
    posting.post_costs = "post_costs" in post
    raw_costs = (post.get("costs_cutoff") or "").strip()
    try:
        posting.costs_cutoff_date = date.fromisoformat(raw_costs) if raw_costs else None
    except ValueError:
        messages.error(request, "The cost cutoff date was not a valid date; it was left as it was.")
    for field in ("egg_sales_account", "bird_sales_account", "returns_account", "tax_account", "freight_account",
                  "expense_credit_account", "chick_cost_account", "chick_credit_account", "feed_cost_account",
                  "feed_stock_account", "medicine_cost_account", "medicine_stock_account"):
        setattr(posting, field, _chosen_account(post, field))
    posting.save()
    messages.success(request, "Ledger posting settings saved.")


def _save_summary(request):
    post = request.POST
    cfg = LayerSummarySettings.get_solo()
    cfg.enabled = "summary_enabled" in post
    cfg.recipients = (post.get("summary_recipients") or "").strip()
    cfg.template_key = (post.get("summary_template_key") or "").strip() or cfg.template_key
    try:
        cfg.send_at = datetime.time.fromisoformat((post.get("summary_send_at") or "").strip() or str(cfg.send_at))
    except ValueError:
        messages.error(request, "The summary time was not a valid time; it was left as it was.")
    cfg.save()
    messages.success(request, "WhatsApp summary settings saved.")


SECTIONS = {"steps": _save_steps, "accounts": _save_accounts, "posting": _save_posting, "summary": _save_summary}


@login_required
@require_POST
def workflow_settings_save(request):
    """Save one tab of the page. Only that tab's settings are read, so saving one never clears another; a
    request that does not say which tab it is changes nothing."""
    section = request.POST.get("section")
    if section == "access":
        group = get_object_or_404(Group, pk=parse_int(request.POST.get("group"), 0))
        with transaction.atomic():
            _save_access(request, group)
        return _back("access", group)
    if section in SECTIONS:
        with transaction.atomic():
            SECTIONS[section](request)
        return _back(section)
    messages.error(request, "Nothing was saved. Reload the page and try again.")
    return _back("access")


# ==========================================================================
# permission templates
# ==========================================================================
def _read_ticks(items):
    """The ticks the page sends for a new template, keeping only ones that exist."""
    tabs_ok = {code: set(actions) for _s, code, _l, actions in layer_tabs()}
    docs_ok = {code: set(workflow_actions(code)) for code, _ in PERMISSION_TYPES}
    tabs, flows = {}, {}
    for item in items:
        parts = item.split(":")
        if len(parts) != 3:
            continue
        kind, code, action = parts
        target, ok = (tabs, tabs_ok) if kind == "tab" else (flows, docs_ok) if kind == "wf" else (None, None)
        if target is not None and action in ok.get(code, ()):
            target.setdefault(code, []).append(action)
    return tabs, flows


@login_required
@require_POST
def permission_template_save(request):
    group = Group.objects.filter(pk=parse_int(request.POST.get("group"), 0)).first()
    name = " ".join((request.POST.get("name") or "").split())[:80]
    tabs, flows = _read_ticks(request.POST.getlist("items"))
    taken = {t["name"].lower() for t in starter_templates()}
    if not name:
        messages.error(request, "Give the template a name.")
    elif name.lower() in taken or LayerPermissionTemplate.objects.filter(name__iexact=name).exists():
        messages.error(request, f"A template called {name} already exists. Choose another name.")
    elif not tabs and not flows:
        messages.error(request, "Tick at least one permission before saving a template.")
    else:
        LayerPermissionTemplate.objects.create(
            name=name, description=(request.POST.get("description") or "").strip()[:200], tabs=tabs, workflow=flows,
            created_by=request.user, modified_by=request.user)
        messages.success(request, f"Template {name} saved. It changes no group until it is applied and saved.")
    return _back("access", group)


@login_required
@require_POST
def permission_template_delete(request, pk):
    template = get_object_or_404(LayerPermissionTemplate, pk=pk)
    group = Group.objects.filter(pk=parse_int(request.POST.get("group"), 0)).first()
    name = template.name
    template.delete()
    messages.success(request, f"Template {name} deleted. Groups it was applied to keep their permissions.")
    return _back("access", group)


@login_required
@require_POST
def summary_send(request):
    """Send today's daily summary now, to the saved recipients (works even while it is switched off)."""
    out = summary_svc.send(timezone.localdate(), force=True)
    if out["skipped"]:
        messages.warning(request, out["skipped"])
    elif out["sent"]:
        messages.success(request, f"Summary sent to {out['sent']} recipient(s)."
                                  + (f" {out['failed']} could not be reached - see WhatsApp history." if out["failed"] else ""))
    else:
        messages.error(request, "Nothing could be sent. Check the WhatsApp settings; see WhatsApp history for the reason.")
    return _back("summary")
