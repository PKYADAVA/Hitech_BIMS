"""Entering several records in one go, as other modules do: shared fields once, then a table of rows.

Each row goes through the tab's own form, so it is checked exactly as a single entry is, and becomes its own
record (a document with its own number, workflow, and later edit or delete). A batch is all or nothing:
rows are saved - and for "Save & post", posted one after another - inside one transaction, so two rows can
never both use up the same shed space, birds or stock, and a failure in any row leaves nothing behind.

Which tabs have it, and which fields are entered once for the whole batch, is ``MULTI`` in the registry.
"""
import json
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum
from django.urls import reverse
from django.shortcuts import redirect

from layer import duplicates, formats
from layer import workflow
from layer.models import LayerBirdLedger, LayerVaccinationSchedule
from layer.registry import MULTI
from layer.services import flock as flock_svc
from layer.ui import page

MAX_ROWS = 100
START_ROWS = 1                              # like the other modules' tables: one row, then Add row

#: The columns whose total down the page means something, shown under the table as the rows are typed. Kept to
#: counts and amounts that add up across rows; a column whose unit changes from row to row (a medicine's
#: quantity, a packing material's) is left out. Display only: nothing is saved from it.
TOTAL_COLUMNS = {
    "daily_record": ("mortality", "culls"),
    "feed_consumption": ("quantity_kg",),
    "egg_collection": ("good", "dirty", "floor", "double_yolk", "cracked", "broken", "soft_shell", "abnormal",
                       "rejected"),
    "egg_packing": ("packs",),
    "placement": ("quantity",),
    "bird_transfer": ("quantity", "dead_in_transit"),
    "flock_expense": ("amount",),
    "customer_receipt": ("amount",),
    "shed": ("capacity",),
    "flock_budget": ("chicks", "feed", "medicine", "other", "eggs", "revenue"),
}

#: Documents about birds already in a shed: once a flock is chosen, only the sheds it occupies are offered
#: (as the single forms do). A bird transfer's destination can be any shed of the farm.
OCCUPIED_ONLY = {"daily_record": ("shed",), "feed_consumption": ("shed",), "weight_record": ("shed",),
                 "health_event": ("shed",), "egg_collection": ("shed",), "egg_inspection": ("shed",),
                 "bird_transfer": ("from_shed",)}


class _RowFailed(Exception):
    """Carries which row failed out of the transaction, so that the whole batch is rolled back."""

    def __init__(self, row, texts):
        super().__init__(texts)
        self.row, self.texts = row, texts


def _config(key):
    from layer import views

    spec = MULTI[key]
    cfg = (views.DOCS if spec["kind"] == "doc" else views.MASTERS)[key]
    return spec, cfg


def _make_form(spec, cfg, user, data=None, prefix=None):
    kwargs = {"prefix": prefix}
    if spec["kind"] == "doc" or cfg.get("wants_user"):
        kwargs["user"] = user
    form = cfg["form"](data, **kwargs)
    for field in form.fields.values():
        if isinstance(field.widget, forms.Textarea):                 # one line is enough inside a table
            field.widget = forms.TextInput(attrs={"class": "form-control"})
    return form


def _row_names(form, spec):
    """The table's columns: every field but the shared ones, uploads and any the tab leaves to its own page."""
    left_out = set(spec["common"]) | set(spec.get("skip", ()))
    return [n for n, f in form.fields.items() if n not in left_out and not isinstance(f, forms.FileField)]


def _touched(form, name):
    field = form.fields[name]
    return field.has_changed(form.get_initial_for_field(field, name),
                             field.widget.value_from_datadict(form.data, form.files, form.add_prefix(name)))


def _narrowing(form, name, field):
    """Same rule as the phone: a shed (or flock) picker is limited by the farm, or the chosen flock's farm."""
    from layer.api import _narrowing as rule

    return rule(form, name, field)


def _occupancy():
    """``{shed id: [ids of the flocks with birds in it]}`` from the bird ledger."""
    out = {}
    for row in LayerBirdLedger.objects.values("shed_id", "flock_id").annotate(n=Sum("quantity")).filter(n__gt=0):
        out.setdefault(row["shed_id"], []).append(str(row["flock_id"]))
    return out


def _label(key, name, obj):
    """The picker's text; a placement also shows the room left in a shed and the birds left on a receipt."""
    if key == "placement" and name == "shed":
        held = flock_svc.shed_birds(obj.pk)
        room = f"{formats.number(max(obj.capacity - held, 0))} free" if obj.capacity else "no limit"
        return f"{obj} ({formats.number(held)} held, {room})"
    if key == "placement" and name == "receipt":
        return f"{obj} - {formats.number(obj.net_birds - obj.placed_birds())} left"
    return str(obj)


def _options(key, field, cache, name):
    """The choices of a model picker, each with what the page narrows by; worked out once however many rows."""
    if name not in cache:
        occupied = _occupancy() if name in OCCUPIED_ONLY.get(key, ()) else None
        cache[name] = [{"value": o.pk, "label": _label(key, name, o), "farm": getattr(o, "farm_id", None) or "",
                        "farms": " ".join(str(i) for i in sorted(flock_svc.farm_ids_on(o))) if name == "flock" else "",
                        "flock": getattr(o, "flock_id", None) or "",
                        "flocks": " ".join(occupied.get(o.pk, [])) if occupied is not None else ""}
                       for o in field.queryset]
    return cache[name]


def _cell(key, form, name, cache):
    bound, field = form[name], form.fields[name]
    cell = {"bf": bound, "name": name, "options": None, "narrow": None, "errors": bound.errors}
    if isinstance(field, forms.ModelChoiceField):
        chosen = str(bound.value() or "")
        cell["options"] = [dict(o, selected=str(o["value"]) == chosen) for o in _options(key, field, cache, name)]
        if name in OCCUPIED_ONLY.get(key, ()):
            cell["narrow"] = {"field": "flock", "from": "occupied"}
        elif key == "placement" and name == "receipt":
            cell["narrow"] = {"field": "flock", "from": "flock"}
        else:
            cell["narrow"] = _narrowing(form, name, field)
    return cell


def _row(key, spec, form, index, cache, errors=()):
    return {"index": index, "cells": [_cell(key, form, n, cache) for n in _row_names(form, spec)],
            "errors": list(errors)}


def fills(key):
    """What choosing one field fills in elsewhere on the row. A scheduled vaccination brings its product,
    route and **egg withdrawal days** with it, as on the single form - without that a scheduled vaccine could
    be saved with no withdrawal, and the egg-sale hold would not apply."""
    if key != "health_event":
        return {}
    return {"schedule": {str(s.pk): {"kind": "vaccination", "item": s.item_id or "", "route": s.route,
                                     "withdrawal_days": s.withdrawal_days}
                         for s in LayerVaccinationSchedule.objects.filter(is_active=True)}}


def _messages_of(form, skip=()):
    """A row's problems that are not shown under one of its own cells."""
    out = [str(e) for e in form.non_field_errors()]
    return out + [f"{form.fields[n].label or n}: {' '.join(str(e) for e in errs)}"
                  for n, errs in form.errors.items() if n != "__all__" and n in skip]


def _save_one(spec, cfg, form, user, then_post):
    from layer import views

    inst = form.save(commit=False)
    views._stamp(inst, user, creating=True)
    inst.full_clean()                       # again, now that the earlier rows exist: catches clashes inside the batch
    inst.save()
    if hasattr(form, "save_related"):
        form.save_related(inst)
    elif hasattr(form, "save_m2m"):
        form.save_m2m()
    if then_post:
        workflow.transition(inst, "submit", user)
        inst = workflow.transition(type(inst).objects.get(pk=inst.pk), "post", user)
    return inst


def multi_view(key):
    spec = MULTI[key]

    @login_required
    def view(request):
        spec_, cfg = _config(key)
        common = spec_["common"]
        tab, is_doc = cfg["tab"], spec_["kind"] == "doc"
        may_post = bool(is_doc and cfg.get("quick_post") and workflow.can(request.user, cfg["doc_type"], "submit")
                        and workflow.can(request.user, cfg["doc_type"], "post"))
        cache, problems, rows = {}, [], []

        if request.method == "POST":
            then_post = is_doc and request.POST.get("then") == "post"
            indexes = [i for i in request.POST.getlist("row") if i.isdigit()][:MAX_ROWS]
            filled = []
            for i in dict.fromkeys(indexes):
                data = request.POST.copy()
                for name in common:                                  # the shared fields, under this row's names
                    if name in request.POST:
                        data.setlist(f"r{i}-{name}", request.POST.getlist(name))
                form = _make_form(spec_, cfg, request.user, data, prefix=f"r{i}")
                if any(_touched(form, n) for n in _row_names(form, spec_)):
                    filled.append((i, form))
            row_errors = {}
            for i, form in filled:
                if not form.is_valid():
                    row_errors[i] = _messages_of(form, skip=common)
            if not filled:
                problems.append("Fill in at least one row.")
            elif then_post and not may_post:
                problems.append("You do not have the right to post these. Save them as drafts instead.")
            elif not row_errors:
                try:
                    with transaction.atomic():
                        saved = []
                        for i, form in filled:
                            try:
                                saved.append(_save_one(spec_, cfg, form, request.user, then_post))
                            except ValidationError as e:
                                raise _RowFailed(i, [str(m) for m in e.messages])
                            except PermissionDenied as e:
                                raise _RowFailed(i, [str(e)])
                except _RowFailed as failure:
                    row_errors[failure.row] = failure.texts
                else:
                    if is_doc:
                        numbers = ", ".join(str(getattr(s, cfg["number"])) for s in saved)
                        how = "posted" if then_post else "saved as drafts"
                        messages.success(request, f"{len(saved)} {cfg['title']} entries {how}: {numbers}.")
                    else:
                        messages.success(request, f"{len(saved)} {cfg['title']} records saved.")
                    return redirect(tab)
            if row_errors:
                problems.append("Nothing was saved. Correct the rows marked below and save again.")
            # show everything the user typed, blank rows included, with each row's problems against it
            for i in dict.fromkeys(indexes):
                form = next((f for j, f in filled if j == i), None)
                if form is None:
                    data = request.POST.copy()
                    for name in common:
                        if name in request.POST:
                            data.setlist(f"r{i}-{name}", request.POST.getlist(name))
                    form = _make_form(spec_, cfg, request.user, data, prefix=f"r{i}")
                    form._errors = forms.utils.ErrorDict()           # an untouched row has nothing to report
                rows.append(_row(key, spec_, form, i, cache, row_errors.get(i, ())))
        if not rows:
            rows = [_row(key, spec_, _make_form(spec_, cfg, request.user, prefix=f"r{i}"), str(i), cache)
                    for i in range(START_ROWS)]

        blank = _make_form(spec_, cfg, request.user, prefix="r__i__")
        top = _make_form(spec_, cfg, request.user, request.POST if request.method == "POST" else None)
        if request.method == "POST":
            top._errors = forms.utils.ErrorDict()
        common_cells = [_cell(key, top, n, cache) for n in common if n in top.fields]
        headings = [{"label": blank.fields[n].label or n.replace("_", " ").capitalize(), "required": blank.fields[n].required,
                     "name": n, "total": n in TOTAL_COLUMNS.get(key, ())}
                    for n in _row_names(blank, spec_)]
        return page(request, "layer_multi_form.html", tab, {
            "title": cfg["title"], "icon": cfg["icon"], "back": tab, "is_doc": is_doc, "may_post": may_post,
            "common_cells": common_cells,
            "headings": headings, "totals_on": any(h["total"] for h in headings), "rows": rows, "blank": _row(key, spec_, blank, "__i__", cache), "problems": problems,
            "fills": fills(key),
            "next_index": max([int(r["index"]) for r in rows] + [0]) + 1, "max_rows": MAX_ROWS,
            "single_url": reverse(tab.replace("_list", "_add")),
            "dup_key": key if is_doc else "",
            "dup_fields": json.dumps(duplicates.fields_for(key)) if is_doc and duplicates.fields_for(key) else ""})

    return view
