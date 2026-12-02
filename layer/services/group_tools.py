"""Two read-only views of Layer's group rights: Compare Groups (where two or three groups differ) and Change
History (who changed whose rights, and when).

Nothing here writes anything. Compare reads the same rows the Group Permissions tab shows. History reads the ERP's
audit log (``alerts.AuditLog``), which records every row of the rights models as it is added, changed or removed.

What the log cannot say: a row that is *added* is logged without its contents, so the rights a new row held at
that moment are not in the log (a later change to it, or its removal, is). The history says so rather than
guessing.
"""
from collections import OrderedDict

from django.contrib.auth.models import Group

from layer.models import (LayerBranchAccess, LayerFarm, LayerFarmAccess, LayerShed, LayerShedAccess,
                          LayerBranch, LayerWorkflowPermission)

MAX_COMPARED = 3
HISTORY_LIMIT = 150
EVERYTHING = "Everything"


# ==========================================================================
# Compare Groups
# ==========================================================================
def _screens(group, tabs):
    """``{tab code: set of rights}`` for the Layer screens, or ``None`` when nothing is saved for the group
    (which, in the Web-Access matrix, lets it open everything)."""
    from user.access import ACTIONS
    from user.models import GroupAccessProfile, GroupTabPermission

    rows = list(GroupTabPermission.objects.filter(group=group))
    if not rows and not GroupAccessProfile.objects.filter(group=group).exists():
        return None
    shown = {a for a, _ in COLUMNS_FOR_COMPARE}
    out = {}
    for row in rows:
        held = {a for a in shown if getattr(row, f"can_{a}")}
        if held or any(getattr(row, f"can_{a}") for a in ACTIONS):
            out[row.tab_code] = held | {"view"}
    return out


COLUMNS_FOR_COMPARE = [("view", "View"), ("add", "Create"), ("edit", "Edit"), ("delete", "Delete"),
                       ("print", "Export")]


def _words(rights, order):
    """``rights`` as words in the table's own order; a dash for none."""
    names = [label for key, label in order if key in rights]
    return ", ".join(names) if names else "None"


def _reach(model, field, group):
    row = model.objects.filter(group=group).first()
    return None if row is None else sorted(getattr(row, field).values_list("name", flat=True))


def compare(group_ids):
    """The comparison of up to ``MAX_COMPARED`` groups: ``{"groups", "sections", "same", "total"}``. Only the
    rows where the groups differ are listed; ``same`` counts those they agree on."""
    from layer.views_settings import (WORKFLOW_LABELS, STANDARD_LABELS, STANDARD_DOC, doc_type_tabs, layer_tabs,
                                      workflow_actions, _is_admin_group)

    chosen = list(Group.objects.filter(pk__in=group_ids[:MAX_COMPARED]).order_by("name"))
    tabs = layer_tabs()
    docs = doc_type_tabs()
    doc_of_tab = docs
    cards, sections = [], OrderedDict()
    state = []
    for group in chosen:
        admin = _is_admin_group(group)
        screens = _screens(group, tabs)
        flows = {p.doc_type: {a for a in LayerWorkflowPermission.ACTIONS if getattr(p, f"can_{a}")}
                 for p in LayerWorkflowPermission.objects.filter(group=group)}
        reach = {"Unit access": _reach(LayerBranchAccess, "branches", group),
                 "Farm access": _reach(LayerFarmAccess, "farms", group),
                 "Shed access": _reach(LayerShedAccess, "sheds", group)}
        state.append({"group": group, "admin": admin, "screens": screens, "flows": flows, "reach": reach})
        note = ("Administrator: can always do everything" if admin
                else "Nothing saved yet: can open every screen" if screens is None else "")
        cards.append({"name": group.name, "pk": group.pk, "note": note})

    def everything(group_state):
        return group_state["admin"] or group_state["screens"] is None

    same = total = 0
    for section, code, label, applicable in tabs:
        values = []
        for s in state:
            if everything(s):
                values.append(EVERYTHING)
            else:
                values.append(_words(s["screens"].get(code, set()), [c for c in COLUMNS_FOR_COMPARE if c[0] in applicable]))
        total += 1
        if len(set(values)) > 1:
            sections.setdefault(section, []).append({"label": label, "values": values})
        else:
            same += 1
        if code in doc_of_tab:
            doc = doc_of_tab[code]
            labels = STANDARD_LABELS if doc == STANDARD_DOC else WORKFLOW_LABELS
            order = [(a, labels[a]) for a in workflow_actions(doc)]
            flow_values = [EVERYTHING if s["admin"] else _words(s["flows"].get(doc, set()), order) for s in state]
            total += 1
            if len(set(flow_values)) > 1:
                sections.setdefault(section, []).append({"label": f"{label}: approval and posted entries",
                                                         "values": flow_values})
            else:
                same += 1
    reach_rows = []
    for level in ("Unit access", "Farm access", "Shed access"):
        values = []
        for s in state:
            names = s["reach"][level]
            values.append("All" if names is None else ", ".join(names) if names else "None")
        total += 1
        if len(set(values)) > 1:
            reach_rows.append({"label": level, "values": values})
        else:
            same += 1
    if reach_rows:
        sections["Which units, farms and sheds"] = reach_rows
    return {"groups": cards, "sections": [{"label": k, "rows": v} for k, v in sections.items()],
            "same": same, "total": total, "differences": total - same}


# ==========================================================================
# Change History
# ==========================================================================
GROUP_TAB = "user.GroupTabPermission"
WORKFLOW = "layer.LayerWorkflowPermission"
PLACES = {"layer.LayerBranchAccess": ("Unit access", LayerBranch, "unit"),
          "layer.LayerFarmAccess": ("Farm access", LayerFarm, "farm"),
          "layer.LayerShedAccess": ("Shed access", LayerShed, "shed")}
USER_TAB = "user.UserTabPermission"
USER_SCREEN = "layer.LayerUserScreenPermission"
USER_FLOW = "layer.LayerUserWorkflowPermission"
USER_ACCESS = "layer.LayerUserAccess"
MODELS = [GROUP_TAB, WORKFLOW, *PLACES, USER_TAB, USER_SCREEN, USER_FLOW, USER_ACCESS]

RIGHTS = dict(COLUMNS_FOR_COMPARE, save="Save", update="Update", favorite="Favourite", upload="Upload",
              whatsapp="WhatsApp", sms="SMS")


def _tab_labels():
    from layer.views_settings import layer_tabs
    return {code: label for _section, code, label, _a in layer_tabs()}


def _doc_labels():
    from layer.models import PERMISSION_TYPES
    return dict(PERMISSION_TYPES)


def _yes(value):
    return value in (True, "True", "true", "yes", "Yes")


def _held(snapshot, order):
    return [label for key, label in order if _yes(snapshot.get(f"can_{key}"))]


def _right_label(field, flow):
    from layer.views_settings import WORKFLOW_LABELS
    key = field[4:] if field.startswith("can_") else field
    return (WORKFLOW_LABELS if flow else RIGHTS).get(key, key.replace("_", " ").title())


def _subject_and_what(row, tabs, docs):
    """``(kind, subject, thing)`` for one audit row: whether it is about a group or a person, which one, and
    which screen, document or list. ``thing`` may be empty."""
    shown = row.object_display or ""
    snap = row.after or row.before or {}
    model = row.model_name
    if model == GROUP_TAB:
        code = snap.get("tab_code") or shown.rsplit(" · ", 1)[-1]
        return "group", shown.rsplit(" · ", 1)[0], tabs.get(code, code)
    if model == USER_TAB:
        code = snap.get("tab_code") or shown.rsplit(" · ", 1)[-1]
        return "person", shown.rsplit(" · ", 1)[0], tabs.get(code, code)
    if model in (WORKFLOW, USER_FLOW):
        who, _, doc = shown.rpartition(" / ")
        return ("group" if model == WORKFLOW else "person"), who, f"{doc}: approval and posted entries"
    if model == USER_SCREEN:
        who, _, code = shown.rpartition(" / ")
        return "person", who, tabs.get(code, code)
    if model in PLACES:
        return "group", shown.split(" -> ")[0], PLACES[model][0]
    if model == USER_ACCESS:
        return "person", shown.replace("Layer access of ", "", 1), "Own access settings"
    return "", shown, ""


def _line(row, thing, tabs):
    """The one sentence an audit row becomes."""
    flow = row.model_name in (WORKFLOW, USER_FLOW)
    order = ([(a, _right_label(a, True)) for a in LayerWorkflowPermission.ACTIONS] if flow else
             [(k, v) for k, v in RIGHTS.items()])
    if row.model_name in PLACES:
        meta = row.metadata or {}
        if meta.get("m2m"):
            kind = PLACES[row.model_name][2]
            names = _names_of(PLACES[row.model_name][1], meta.get("related_ids") or [])
            more = f": {', '.join(names)}" if names else ""
            return f"{thing}: {meta['m2m']} {len(meta.get('related_ids') or [])} {kind}(s){more}"
        return f"{thing}: limited list {'set up' if row.action == 'create' else 'removed (back to all)'}"
    if row.action == "create":
        return f"{thing}: added"
    if row.action == "delete":
        held = _held(row.before or {}, order)
        return f"{thing}: removed" + (f" (had {', '.join(held)})" if held else "")
    moves = []
    for field, info in (row.changed_fields or {}).items():
        if not field.startswith("can_") and field not in ("own_screens", "own_approvals", "own_places"):
            continue
        label = _right_label(field, flow) if field.startswith("can_") else field.replace("_", " ").capitalize()
        moves.append(f"{label} {'yes' if _yes(info.get('old')) else 'no'} -> {'yes' if _yes(info.get('new')) else 'no'}")
    return f"{thing}: " + ("; ".join(moves) if moves else "changed")


def _names_of(model, ids):
    pks = [int(i) for i in ids if str(i).isdigit()]
    return list(model.objects.filter(pk__in=pks).order_by("name").values_list("name", flat=True)) if pks else []


def history(query="", limit=HISTORY_LIMIT):
    """The latest saves of Layer rights, newest first: ``[{"when", "who", "kind", "subject", "lines"}]``, each
    the rows one request changed for one group or person. ``query`` keeps those naming it."""
    from alerts.models import AuditLog

    tabs, docs = _tab_labels(), _doc_labels()
    wanted_tabs = set(tabs)
    rows = AuditLog.objects.filter(model_name__in=MODELS).order_by("-created_at", "-id")
    entries = OrderedDict()
    for row in rows.iterator():
        if row.model_name in (GROUP_TAB, USER_TAB):
            snap = row.after or row.before or {}
            code = snap.get("tab_code") or (row.object_display or "").rsplit(" · ", 1)[-1]
            if code not in wanted_tabs:
                continue                                           # another module's screen
        kind, subject, thing = _subject_and_what(row, tabs, docs)
        if query and query.lower() not in subject.lower():
            continue
        stamp = row.request_id or f"{row.performed_by_id}-{row.created_at:%Y%m%d%H%M%S}"
        key = (stamp, kind, subject)
        entry = entries.get(key)
        if entry is None:
            if len(entries) >= limit:
                continue
            who = row.actor_label or (row.performed_by.get_username() if row.performed_by_id else "") or "system"
            entry = entries[key] = {"when": row.created_at, "who": who, "kind": kind, "subject": subject, "lines": [],
                                    "added": False}
        entry["lines"].append(_line(row, thing, tabs))
        entry["added"] = entry["added"] or (row.action == "create" and row.model_name not in PLACES)
        entry["when"] = min(entry["when"], row.created_at)
    out = list(entries.values())
    for entry in out:
        entry["lines"].sort()
    return out
