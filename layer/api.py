"""The Layer module's phone API (mounted under ``/api/v1/layer/``).

Built so the phone app never has to be rebuilt when Layer changes. The app holds no copy of
Layer's screens: it asks ``manifest`` what to show and draws it. Everything in that answer is
read from the same definitions the web screens use - the document registry in ``layer.views``
and the Django forms - so a field added to a form, a label renamed, a new document registered
or a tab switched off for a group reaches every phone the next time it asks.

What the app has to understand is a small fixed vocabulary of field types (``FIELD_TYPES``);
a form that only uses those needs no new app. Saving goes through the same forms, model checks,
workflow and stock/posting services as the web, so a rule is written once.

Permissions are the web matrix and the Mobile Access switch, both of which must agree, and then
the Layer workflow rights and branch scoping on top, exactly as on the web.

Endpoints
---------
manifest                        GET   menu + the schema of every document the user may open
docs/<key>/                     GET   register (filters: status, flock, from, to, q, page)
docs/<key>/                     POST  create (``then: "post"`` also submits and posts)
docs/<key>/<id>/                GET   one document, with its values, actions and history
docs/<key>/<id>/                PUT   change a draft, or correct a posted one (``amend_reason``)
docs/<key>/<id>/                DELETE remove (``reason`` required once it is past draft)
docs/<key>/<id>/action          POST  workflow step: submit, verify, approve, post, reject, cancel
docs/<key>/options/<field>      GET   choices for a select (``q``, ``ids``, ``limit``)
masters/<key>/                  GET   a master's list (read-only here)
reports/<tab>/                  GET   a report as data, same filters as the web report
lookups/<name>/                 GET   units, farms, sheds, flocks, customers, breeds, statuses (report filters)
<kind>/<key>/batch           POST  several records at once, all or none ({"rows": [...], "then": "post"})
<kind>/<key>/<id>/attachments   GET   a record's files; POST (multipart ``files``, ``caption``, ``kind``) uploads
                                DELETE ?attachment=<id> removes one (documents, and the farm master)
pages/dashboard                 GET   the dashboard, as blocks (see ``layer.phone_pages``)
pages/flock/<id>                GET   one flock's page, as blocks

A new document may carry ``entry_latitude``, ``entry_longitude``, ``entry_accuracy`` and
``entry_located_at``; the manifest says which documents ask for them (``location``).
"""
from __future__ import annotations

import datetime
import hashlib
import json
from decimal import Decimal

from django import forms as dj_forms
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import models, transaction
from django.db.models import ProtectedError, Q
from django.db.models.fields.files import FieldFile
from django.http import QueryDict
from django.urls import path, resolve, reverse
from django.utils.datastructures import MultiValueDict
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.viewsets import V1ViewMixin
from layer import attachments as attach_svc
from layer import multi, phone_pages, workflow
from layer.models import LayerDocumentLog, LayerFlock, LayerWorkflowConfig, WorkflowDocument
from layer.registry import LOCATION_DOCS, MODULE, MULTI
from layer.services import location as location_svc
from layer.services import overview

#: The field types the app knows how to draw. A form field outside this list is described as
#: ``text`` so the app still shows something; adding a genuinely new type is the one Layer
#: change that needs a new app build.
FIELD_TYPES = ("text", "textarea", "number", "decimal", "date", "time", "boolean", "select", "photo", "file")

PAGE_SIZE = 25
OPTION_LIMIT = 300

#: Tile icons (MaterialCommunityIcons names, which the app draws) by document/master key or report
#: tab. Anything not listed gets its kind's default, so a new document still gets a tile.
KIND_ICONS = {"doc": "file-document-outline", "master": "database-outline", "report": "chart-bar"}
ITEM_ICONS = {
    "branch": "sitemap-outline", "farm": "barn", "shed": "warehouse", "breed": "dna", "flock": "bird",
    "collection_round": "clock-outline", "egg_grade": "egg-outline", "pack_unit": "package-variant-closed",
    "vaccination_schedule": "needle", "shed_sensor": "thermometer", "egg_rate": "cash", "expense_category": "tag-outline",
    "flock_budget": "calculator-variant-outline", "feed_schedule": "grain", "equipment": "fan",
    "chick_receipt": "truck-delivery-outline", "placement": "home-import-outline", "bird_transfer": "swap-horizontal",
    "flock_closure": "flag-checkered", "flock_expense": "cash-minus", "daily_record": "clipboard-text-outline",
    "feed_consumption": "silo", "weight_record": "scale", "health_event": "medical-bag",
    "egg_collection": "egg", "egg_grading": "sort-variant", "egg_inspection": "magnify", "egg_packing": "package-variant",
    "egg_transfer": "tray-arrow-up", "stock_verification": "clipboard-check-outline",
    "egg_sale": "cart-outline", "egg_sale_return": "cart-arrow-down", "customer_receipt": "cash-multiple",
    "bird_sale": "bird", "sales_order": "text-box-check-outline", "egg_dispatch": "truck-fast-outline",
    # Reports are keyed by their tab code; without one of its own each is the same chart.
    "layer_flock_register_report": "book-open-variant", "layer_placement_report": "map-marker-check-outline",
    "layer_population_report": "counter", "layer_mortality_report": "skull-outline", "layer_feed_report": "corn",
    "layer_weight_report": "scale-balance", "layer_vaccination_due_report": "calendar-alert",
    "layer_egg_production_report": "chart-line", "layer_egg_grading_report": "chart-pie",
    "layer_egg_stock_report": "archive-outline", "layer_egg_wastage_report": "egg-off-outline",
    "layer_reconciliation_report": "compare-horizontal", "layer_sales_report": "receipt",
    "layer_customer_outstanding_report": "account-cash-outline", "layer_flock_cost_ledger_report": "notebook-outline",
    "layer_flock_profit_report": "finance", "layer_weekly_cost_report": "calendar-week",
    "layer_budget_report": "target", "layer_feed_plan_report": "chart-timeline-variant",
}
#: Icons for the module's sections (the side list on the hub), by the section's label in the registry.
SECTION_ICONS = {"Dashboard": "view-dashboard-outline", "Master": "database-cog-outline", "Egg Production": "egg",
                 "Flock & Rearing": "bird", "Sales": "cart-outline", "Reports": "chart-bar", "Settings": "cog-outline"}
TAGLINE = "Egg production and flock management"
#: What the module's bottom bar and header offer first: the thing done most often in the shed.
PRIMARY_DOC = ("daily_record", "New Entry")
SHORTCUT_DOC = ("daily_record", "Daily Record")
#: Entered every day: all the bottom bar's New button offers.
EVERYDAY_DOCS = ("daily_record", "egg_collection")


# ==========================================================================
# permissions
# ==========================================================================
def _perms(user, tab):
    """``{view, add, edit, delete}`` for a tab, as the phone asks it: Mobile Access decides on its own
    for a group set up there, the web matrix for one that is not (``user_can`` in phone mode)."""
    from user.access import user_can
    from user.services.mobile_access import mobile_can

    def allowed(action):
        return bool(user_can(user, tab, action) and mobile_can(user, tab, action))

    if not allowed("view"):
        return {"view": False, "add": False, "edit": False, "delete": False}
    return {"view": True, **{a: allowed(a) for a in ("add", "edit", "delete")}}


def _require(user, tab, action):
    if not _perms(user, tab)[action]:
        raise PermissionDenied("You do not have permission to do that.")


def _views():
    from layer import views          # late: layer.views imports a great deal
    return views


def _has_layer_rights(user):
    """Whether the user may open any Layer screen at all."""
    return any(_perms(user, tab)["view"] for section in MODULE["sections"] for tab, *_ in section["tabs"])


def _unknown(user, message):
    """404 for something that does not exist; but someone with no Layer rights at all is refused instead, so an
    answer never tells them which documents, masters or ids exist."""
    if _has_layer_rights(user):
        raise NotFound(message)
    raise PermissionDenied("You do not have permission to do that.")


def _doc_cfg(key, user):
    cfg = _views().DOCS.get(key)
    if cfg is None:
        _unknown(user, "Unknown document.")
    return cfg


def _master_cfg(key, user):
    cfg = _master_configs().get(key)
    if cfg is None:
        _unknown(user, "Unknown master.")
    return cfg


def _flock_master():
    """The flock list is not a generic master in the web app; give it the same shape here."""
    from layer.forms import LayerFlockForm, scoped_flocks
    from layer.scoping import scope

    return dict(
        form=LayerFlockForm, wants_user=True, title="Flock Master", tab="layer_flock_list", icon="fa-feather",
        headers=["Code", "Flock", "Farm", "Breed", "Status", "Live birds", "Age (weeks)"],
        row=lambda o: [o.code, o.name, o.farm_label(), o.breed.name, o.get_status_display(),
                       o.live_birds(), o.age_weeks()],
        change_queryset=lambda u: scope(u, LayerFlock.objects.all(), change=True),
        queryset=scoped_flocks, search=("code", "name", "farm__name"), model=LayerFlock)


def _standard_form_class():
    """The web's production-standard form plus one text box for the weekly rows, so the phone needs no
    grid widget: the rows are typed or pasted as lines of numbers, exactly as on the web page."""
    from layer.forms import LayerStandardForm

    class StandardApiForm(LayerStandardForm):
        rows = dj_forms.CharField(
            required=False, widget=dj_forms.Textarea(attrs={"rows": 12}),
            label="Weekly values: age, hen-day %, eggs per hen housed, egg weight g, body weight g, "
                  "feed g per bird per day, cumulative mortality %, lighting hours (one line per week)",
            help_text="One line per week, values separated by commas. Leave empty to keep the saved rows.")

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._parsed = None
            if self.instance.pk:
                self.initial.setdefault("rows", _views()._lines_as_text(self.instance))

        def clean_rows(self):
            text = self.cleaned_data.get("rows") or ""
            if text.strip():
                self._parsed = _views().parse_standard_rows(text)      # raises ValidationError with row messages
            return text

        def save_related(self, instance):
            if self._parsed is None:
                return
            from layer.models import LayerProductionStandardLine
            columns = _views().STANDARD_COLUMNS
            instance.lines.all().delete()
            LayerProductionStandardLine.objects.bulk_create(
                [LayerProductionStandardLine(standard=instance, **{c: getattr(l, c) for c in columns})
                 for l in self._parsed])

    return StandardApiForm


def _standard_master():
    from django.utils import timezone

    from layer.models import LayerProductionStandard as Std
    from layer.models import LayerProductionStandardLine

    def row(o):
        return [o.breed.name, f"v{o.version}", o.name or "-", o.get_status_display(), o.lines.count(),
                o.effective_from or "-"]

    from layer.services import standards as std_svc

    def guard_edit(o, user):
        if not o.is_editable and not std_svc.may_change_in_use(user, "edit"):
            return (f"{o} is {o.get_status_display().lower()}. You do not have the right to edit a standard that is "
                    "in use. Create a new version instead.")

    def guard_delete(o, user):
        if not o.is_editable and not std_svc.may_change_in_use(user, "delete"):
            return "You do not have the right to delete a standard that is in use."

    def needs_reason(o):
        return not o.is_editable

    def actions(o, user):
        out = []
        if o.status == Std.DRAFT and o.lines.exists():
            out.append({"name": "activate", "label": "Activate"})
        out.append({"name": "new_version", "label": "New version"})
        return out

    def do_action(o, name, user):
        if name == "activate":
            with transaction.atomic():
                std = Std.objects.select_for_update().get(pk=o.pk)
                if std.status != Std.DRAFT:
                    raise DjangoValidationError("Only a draft standard can be activated.")
                if not std.lines.exists():
                    raise DjangoValidationError("Enter the weekly values before activating.")
                Std.objects.filter(breed=std.breed, status=Std.ACTIVE).update(status=Std.RETIRED)
                std.status = Std.ACTIVE
                std.activated_at = timezone.now()
                std.modified_by = user
                std.save()
            return std
        if name == "new_version":
            columns = _views().STANDARD_COLUMNS
            with transaction.atomic():
                new = Std.objects.create(
                    breed=o.breed, name=o.name, remarks=o.remarks, created_by=user, modified_by=user,
                    brooding_weeks=o.brooding_weeks, laying_start_week=o.laying_start_week,
                    transfer_age_weeks=o.transfer_age_weeks, min_uniformity_pct=o.min_uniformity_pct,
                    weight_tolerance_pct=o.weight_tolerance_pct)
                LayerProductionStandardLine.objects.bulk_create(
                    [LayerProductionStandardLine(standard=new, **{c: getattr(l, c) for c in columns})
                     for l in o.lines.all()])
            return new
        raise ValueError(name)

    return dict(
        model=Std, form=_standard_form_class(), wants_user=False, title="Production Standard",
        tab="layer_standard_list", icon="fa-chart-line",
        headers=["Breed", "Version", "Source", "Status", "Weeks", "Effective from"],
        row=row, queryset=lambda u: Std.objects.select_related("breed").order_by("breed__name", "-version"),
        search=("breed__name", "name"), guard_edit=guard_edit, guard_delete=guard_delete,
        needs_reason=needs_reason, warnings=std_svc.in_use_warnings, change_in_use=std_svc.change_in_use,
        remove_in_use=std_svc.remove_in_use,
        actions=actions, do_action=do_action, action_rights={"activate": "edit", "new_version": "add"})


def _master_configs():
    configs = dict(_views().MASTERS)
    configs["flock"] = _flock_master()
    configs["standard"] = _standard_master()
    return configs


# ==========================================================================
# turning a Django form into a field description
# ==========================================================================
def _plain(value):
    """A value as JSON can carry it."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, models.Model):
        return value.pk
    if isinstance(value, FieldFile):                              # asking an empty one for its url raises
        return value.url if value else ""
    if isinstance(value, (list, tuple, set)):
        return [_plain(v) for v in value]
    return str(value)


def _field_type(field):
    if isinstance(field, dj_forms.ModelChoiceField) or isinstance(field, dj_forms.ChoiceField):
        return "select"
    if isinstance(field, dj_forms.BooleanField):
        return "boolean"
    if isinstance(field, (dj_forms.DecimalField, dj_forms.FloatField)):
        return "decimal"
    if isinstance(field, dj_forms.IntegerField):
        return "number"
    if isinstance(field, dj_forms.DateTimeField):
        return "text"
    if isinstance(field, dj_forms.DateField):
        return "date"
    if isinstance(field, dj_forms.TimeField):
        return "time"
    if isinstance(field, dj_forms.ImageField):
        return "photo"
    if isinstance(field, dj_forms.FileField):
        return "file"
    if isinstance(field.widget, dj_forms.Textarea):
        return "textarea"
    return "text"


def _fk_refs(obj):
    """The foreign keys of an option row, so the app can narrow one picker by another
    (sheds of the chosen flock's farm) without a request per keystroke."""
    refs = {f.name: getattr(obj, f.attname) for f in obj._meta.concrete_fields
            if f.many_to_one and getattr(obj, f.attname) is not None}
    if isinstance(obj, LayerFlock):
        from layer.services.flock import farm_ids_on
        refs["farms"] = sorted(farm_ids_on(obj))       # it can be on two while it is being moved
    return refs


def _narrowing(form, name, field):
    """Which other field's choice limits this picker, by farm. Declared once here; the server
    re-checks every value on save, so this only makes the pickers pleasant."""
    model = getattr(getattr(field, "queryset", None), "model", None)
    # "to_shed" and "to_flock": birds may be moved to any shed, on any farm, and into any flock
    if model is None or name in ("farm", "flock", "to_shed", "to_flock") or not any(f.name == "farm" and f.many_to_one
                                                          for f in model._meta.concrete_fields):
        return None
    if "farm" in form.fields and isinstance(form.fields["farm"], dj_forms.ModelChoiceField):
        return {"field": "farm", "match": "farm", "from": "value"}
    if "flock" in form.fields:
        # "list" names the flock's ref that holds every farm it is on
        return {"field": "flock", "match": "farm", "from": "refs", "list": "farms"}
    return None


def _initial(form, name, field):
    value = form.get_initial_for_field(field, name)
    return _plain(value)


def describe_form(form, base):
    """The fields of ``form`` as the app draws them. ``base`` is the API path of the form's owner,
    which the options links hang from."""
    out = []
    for name, field in form.fields.items():
        kind = _field_type(field)
        spec = {"name": name, "label": str(field.label or name), "type": kind,
                "required": bool(field.required), "help": str(field.help_text or ""),
                "initial": _initial(form, name, field)}
        if isinstance(field, dj_forms.ModelChoiceField):
            spec["options_url"] = f"{base}/options/{name}"
            narrow = _narrowing(form, name, field)
            if narrow:
                spec["narrow"] = narrow
        elif isinstance(field, dj_forms.ChoiceField):
            spec["options"] = [{"value": str(v), "label": str(label)} for v, label in field.choices if v not in ("", None)]
        if kind in ("number", "decimal"):
            for attr, key in (("min_value", "min"), ("max_value", "max")):
                v = getattr(field, attr, None)
                if v is not None:
                    spec[key] = _plain(v)
            if kind == "decimal" and getattr(field, "decimal_places", None) is not None:
                spec["decimals"] = field.decimal_places
        if getattr(field, "max_length", None):
            spec["max_length"] = field.max_length
        if name in ("latitude", "longitude") and {"latitude", "longitude"} <= set(form.fields):
            spec["gps"] = name
        # Optional layout hints: a heading to sit under, and a box this one waits for. An app that does not
        # know them draws every box in order, as it always did.
        if name in getattr(form, "phone_groups", {}):
            spec["group"] = form.phone_groups[name]
        if name in getattr(form, "phone_only_with", {}):
            spec["only_with"] = form.phone_only_with[name]
        out.append(spec)
    return out


def _doc_form(cfg, user, **kwargs):
    return cfg["form"](user=user, **kwargs)


def _master_form(cfg, user, **kwargs):
    form_class = cfg.get("form")
    if form_class is None:
        return None
    return form_class(**({"user": user} if cfg.get("wants_user") else {}), **kwargs)


def _form_data(request):
    """The request body as a form would receive it. JSON values become one-item lists, a null
    is left out (so the field reads as empty), and booleans use the strings a checkbox sends."""
    return _as_form_data(request.data)


def _as_form_data(data):
    if isinstance(data, QueryDict):
        return data
    out = MultiValueDict()
    for key, value in (data or {}).items():
        if value is None:
            continue
        if isinstance(value, (list, tuple)):
            out.setlist(key, [str(v) for v in value])
        else:
            out[key] = str(value)
    return out


def _errors(form):
    fields = {}
    for name, errs in form.errors.items():
        fields["non_field_errors" if name == "__all__" else name] = [str(e) for e in errs]
    return ValidationError(fields)


def _django_error(exc):
    """A Django ValidationError as an API one, keeping any per-field messages."""
    if hasattr(exc, "error_dict"):
        return ValidationError({("non_field_errors" if k == "__all__" else k): [str(m) for m in v]
                                for k, v in exc.message_dict.items()})
    return ValidationError({"non_field_errors": list(exc.messages)})


# ==========================================================================
# the manifest
# ==========================================================================
def _report_items():
    """``(tab, title)`` for every report in the registry, in menu order."""
    for section in MODULE["sections"]:
        if section["label"] == "Reports":
            return list(section["tabs"])
    return []


def phone_tabs():
    """``[(tab, kind)]`` for every Layer tab the phone shows, in menu order: ``kind`` is doc, master, report or
    dashboard. The same sources ``build_manifest`` draws from, without a user, so the Mobile Access page can list
    Layer's screens from the server's own description of them instead of from a copy that needs an app rebuild."""
    v = _views()
    kinds = {cfg["tab"]: "doc" for cfg in v.DOCS.values()}
    kinds.update({cfg["tab"]: "master" for cfg in _master_configs().values()})
    kinds.update({tab: "report" for tab, *_ in _report_items()})
    kinds["layer_dashboard"] = "dashboard"
    return [(tab, kinds[tab]) for section in MODULE["sections"] for tab, *_ in section["tabs"] if tab in kinds]


def _multi_rules(kind, key, fields):
    """How the app offers "several at once" on this tab, as the web's table does; None if it does not."""
    spec = MULTI.get(key)
    if not spec or spec["kind"] != kind:
        return None
    left_out = set(spec["common"]) | set(spec.get("skip", ()))
    drawn = [f["name"] for f in fields if f["type"] not in ("file", "photo")]
    return {"path": f"layer/{kind}s/{key}/batch", "common": [n for n in drawn if n in spec["common"]],
            "rows": [n for n in drawn if n not in left_out], "max_rows": multi.MAX_ROWS}


def build_manifest(user):
    """The menu and schema this user's phone should show. Pure function of the code and the
    user's rights, so it can be hashed for a version."""
    v = _views()
    by_tab = {}
    for key, cfg in v.DOCS.items():
        by_tab[cfg["tab"]] = ("doc", key, cfg)
    for key, cfg in _master_configs().items():
        by_tab[cfg["tab"]] = ("master", key, cfg)
    for tab, _title in _report_items():
        by_tab[tab] = ("report", tab, None)

    sections = []
    for section in MODULE["sections"]:
        items = []
        for tab, label, *_ in section["tabs"]:
            entry = by_tab.get(tab)
            if entry is None:
                continue
            perms = _perms(user, tab)
            if not perms["view"]:
                continue
            kind, key, cfg = entry
            item = {"kind": kind, "key": key, "title": label, "tab": tab,
                    "app_icon": ITEM_ICONS.get(key, KIND_ICONS[kind])}
            if kind == "doc":
                form = _doc_form(cfg, user)
                item.update(
                    icon=cfg["icon"], columns=cfg["headers"], number_field=cfg["number"],
                    actions={a: perms[a] for a in ("add", "edit", "delete")},
                    quick_post=bool(cfg.get("quick_post")),
                    may_post=bool(workflow.can(user, cfg["doc_type"], "submit")
                                  and workflow.can(user, cfg["doc_type"], "post")),
                    fields=describe_form(form, f"layer/docs/{key}"),
                    attachments=_attach_rules(attach_svc.DocumentStore),
                    preview_narration=hasattr(cfg["model"], "build_narration") and "narration" not in form.fields,
                    # Whether the form can show the figures of the flock, shed or day it is about (the app asks
                    # layer/docs/<key>/context as it is filled in). An older app never asks.
                    context=key in _views().CONTEXT_BUILDERS,
                    location=key in LOCATION_DOCS,
                    # What choosing one field fills in elsewhere (a scheduled vaccine's withdrawal days).
                    fills=multi.fills(key),
                    # Questions to put before a save, e.g. before two flocks are mixed.
                    confirms=cfg["confirms"](user) if cfg.get("confirms") else [])
                if perms["add"]:
                    item["multi"] = _multi_rules("doc", key, item["fields"])
            elif kind == "master":
                item.update(icon=cfg["icon"], columns=cfg["headers"],
                            actions={a: perms[a] for a in ("add", "edit", "delete")},
                            fields=describe_form(_master_form(cfg, user), f"layer/masters/{key}"))
                if perms["add"]:
                    item["multi"] = _multi_rules("master", key, item["fields"])
                if key == "farm":
                    item["attachments"] = _attach_rules(attach_svc.FarmStore)
                if key == "flock":
                    item["record_page"] = "layer/pages/flock/{id}"
            else:
                item.update(icon="fa-chart-column", actions={"add": False, "edit": False, "delete": False})
            items.append(item)
        if items:
            sections.append({"label": section["label"], "app_icon": SECTION_ICONS.get(section["label"], "folder-outline"),
                             "items": items})
    docs = {i["key"]: i for s in sections for i in s["items"] if i["kind"] == "doc"}
    primary = None
    if PRIMARY_DOC[0] in docs and docs[PRIMARY_DOC[0]]["actions"]["add"]:
        primary = {"key": PRIMARY_DOC[0], "label": PRIMARY_DOC[1]}
    shortcut = None
    if SHORTCUT_DOC[0] in docs:
        shortcut = {"kind": "doc", "key": SHORTCUT_DOC[0], "label": SHORTCUT_DOC[1],
                    "icon": docs[SHORTCUT_DOC[0]]["app_icon"]}
    body = {"module": "layer", "title": MODULE["label"], "tagline": TAGLINE, "icon": "egg-outline",
            "primary": primary, "shortcut": shortcut, "sections": sections,
            "everyday": [key for key in EVERYDAY_DOCS if key in docs and docs[key]["actions"]["add"]],
            "field_types": list(FIELD_TYPES), "page_size": PAGE_SIZE,
            "dashboard": ({"title": "Dashboard", "path": "layer/pages/dashboard"}
                          if _perms(user, "layer_dashboard")["view"] else None),
            "block_types": list(phone_pages.BLOCK_TYPES),
            "statuses": [[k, str(label)] for k, label in WorkflowDocument.STATUSES]}
    body["version"] = hashlib.sha1(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:16]
    return body


class ManifestView(V1ViewMixin, APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        body = build_manifest(request.user)
        # An app that already holds this version needs nothing but the version back.
        if request.query_params.get("have") == body["version"]:
            return Response({"module": "layer", "version": body["version"], "unchanged": True})
        return Response(body)


# ==========================================================================
# documents
# ==========================================================================
def _attach_rules(store_class):
    """What the app needs to offer an upload, so a changed limit needs no new app."""
    return {"max_mb": attach_svc.MAX_BYTES // (1024 * 1024), "max_files": attach_svc.MAX_FILES,
            "kinds": [{"value": k, "label": str(label)} for k, label in (store_class.kinds or [])],
            "default_kind": getattr(store_class, "default_kind", ""),
            # A new document may be sent with its files in the same request. An app must not do that unless
            # told so: a server that does not say it would drop them without a word.
            "with_entry": store_class is attach_svc.DocumentStore}


def _attach_state(store, user, tab):
    perms = _perms(user, tab)
    return {"attachments": store.items(), "can_attach": perms[store.add_right],
            "can_detach": perms[store.remove_right]}


def _scoped(cfg, user, change=False):
    return _views().doc_queryset(cfg, user, change=change)


def _get_doc(cfg, user, pk, change=False):
    obj = _scoped(cfg, user).filter(pk=pk).first()
    if obj is None:
        raise NotFound("Document not found.")
    if change and not _views().may_change(cfg, user, obj):
        raise PermissionDenied(f"You can see {obj} but not change it: it needs access to a farm or shed "
                               "outside yours.")
    return obj


#: The one column of each register that a phone shows beside the status, so a row says what it holds without being
#: opened. It is the register's own column (the website's table has it), picked by its heading; a register with no
#: entry shows none. An app that does not know ``figure`` ignores it.
KEY_FIGURE = {
    "chick_receipt": "Net live", "placement": "Birds", "daily_record": "Dead", "feed_consumption": "Kg",
    "weight_record": "Avg (g)", "health_event": "Birds", "egg_collection": "For grading", "egg_grading": "Graded",
    "egg_inspection": "Defects %", "egg_packing": "Eggs", "egg_sale": "Amount", "egg_sale_return": "Credit amount",
    "customer_receipt": "Amount", "bird_sale": "Amount", "flock_expense": "Amount", "bird_transfer": "Birds",
    "egg_transfer": "Eggs", "stock_verification": "Net difference", "sales_order": "Value", "egg_dispatch": "Eggs",
}


def _key_figure(cfg, cells):
    """``{"label", "value"}`` from the register's own column, or ``None``."""
    tab = cfg.get("tab") or ""                                     # "layer_<key>_list"
    label = KEY_FIGURE.get(tab[len("layer_"):-len("_list")] if tab.startswith("layer_") and tab.endswith("_list") else "")
    headers = cfg.get("headers") or []
    if label not in headers or len(cells) != len(headers):
        return None
    value = cells[headers.index(label)]
    return None if value in (None, "", "-") else {"label": label, "value": value}


def _row(cfg, obj):
    cells = [_plain(c) for c in cfg["cells"](obj)]
    return {"id": obj.pk, "number": getattr(obj, cfg["number"]), "date": _plain(getattr(obj, "date", None)),
            "status": obj.status, "status_label": obj.get_status_display(), "cells": cells,
            "figure": _key_figure(cfg, cells)}


def _stamps(obj):
    out = []
    for label, when, who in (("Created", obj.created_at, obj.created_by), ("Submitted", obj.submitted_at, obj.submitted_by),
                             ("Verified", obj.verified_at, obj.verified_by), ("Approved", obj.approved_at, obj.approved_by),
                             ("Posted", obj.posted_at, obj.posted_by), ("Cancelled", obj.cancelled_at, obj.cancelled_by)):
        if when:
            out.append({"label": label, "at": when.isoformat(), "by": who.get_username() if who else ""})
    return out


def _detail(key, cfg, obj, user):
    form = _doc_form(cfg, user, instance=obj)
    v = _views()
    values, display = {}, {}
    for name, field in form.fields.items():
        raw = form.get_initial_for_field(field, name)
        values[name] = _plain(raw)
        display[name] = v._shown(field, raw)
    changeable = v.may_change(cfg, user, obj)
    perms = _perms(user, cfg["tab"])
    if not changeable:
        perms = {**perms, "add": False, "edit": False, "delete": False}
    rows = [[str(a), "" if b is None else str(b)] for a, b in (cfg["detail_rows"](obj) if cfg.get("detail_rows") else [])]
    if cfg.get("detail_rows"):
        # The record's own summary is the whole record, as on the web. The phone also lists every form value in
        # ``display``, which showed most of them twice; ``values`` still fills the form when it is edited.
        display = {}
        extra = cfg["summary_lines"](obj) if cfg.get("summary_lines") else []
        rows = [["Date", f"{obj.date:%d-%b-%Y}"]] + [[str(a), str(b)] for a, b in extra] + rows
        if getattr(obj, "remarks", "") and not any(r[0] == "Remarks" for r in rows):
            rows.append(["Remarks", obj.remarks])
    links = [{"kind": l.get_kind_display(), "document": str(l.stock_document), "item": l.item.description or l.item.item_code,
              "quantity": _plain(l.quantity), "rate": _plain(l.rate)}
             for l in (obj.stock_links() if hasattr(obj, "stock_links") else [])]
    history = [{"action": h.get_action_display(), "at": h.at.isoformat(), "by": h.user.get_username() if h.user else "",
                "reason": h.reason, "detail": h.detail}
               for h in LayerDocumentLog.objects.filter(doc_type=cfg["doc_type"], doc_id=obj.pk).select_related("user")]
    where = location_svc.describe(obj)
    if where:
        rows.append(["Entry location", where["text"]])
    note = workflow.checker_note(obj, user) if perms["view"] and changeable else ""
    if note:                                    # a row, so a phone says why the button is not there with no build
        rows.append(["Checking", note])
    return {
        "location": None if not where else {"text": where["text"], "map_url": where["map_url"]},
        **_row(cfg, obj), "key": key, "title": cfg["title"], "tab": cfg["tab"],
        "values": values, "display": display, "rows": rows, "narration": getattr(obj, "narration", "") or "",
        "stamps": _stamps(obj), "stock_links": links, "history": history,
        "actions": workflow.available_actions(obj, user) if perms["view"] and changeable else [],
        "can_edit": bool(obj.is_draft and perms["edit"]),
        "can_amend": bool(perms["edit"] and workflow.can_amend(obj, user)),
        "can_remove": bool(perms["delete"] and (obj.is_draft or workflow.can_remove(obj, user))),
        **_attach_state(attach_svc.DocumentStore(obj), user, cfg["tab"]),
        **({} if changeable else {"can_attach": False, "can_detach": False}),
    }


def _pages(request):
    try:
        page = max(1, int(request.query_params.get("page", 1)))
    except ValueError:
        page = 1
    return page


def _paged(qs, request, make, warm=None):
    """One page of rows. ``warm(records)`` works out in bulk what each row would otherwise ask for one by one."""
    page = _pages(request)
    total = qs.count()
    start = (page - 1) * PAGE_SIZE
    records = list(qs[start:start + PAGE_SIZE])
    if warm:
        warm(records)
    return {"results": [make(o) for o in records],
            "_pagination": {"page": page, "page_size": PAGE_SIZE, "total": total,
                            "has_next": start + PAGE_SIZE < total}}


class DocListView(V1ViewMixin, APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get(self, request, key):
        cfg = _doc_cfg(key, request.user)
        _require(request.user, cfg["tab"], "view")
        qs, _f = _views().doc_filter(cfg, _scoped(cfg, request.user), request.query_params)
        return Response(_paged(qs, request, lambda o: _row(cfg, o), cfg.get("warm")))

    def post(self, request, key):
        cfg = _doc_cfg(key, request.user)
        _require(request.user, cfg["tab"], "add")
        return _save(request, key, cfg, None)


class DocDetailView(V1ViewMixin, APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get(self, request, key, pk):
        cfg = _doc_cfg(key, request.user)
        _require(request.user, cfg["tab"], "view")
        return Response(_detail(key, cfg, _get_doc(cfg, request.user, pk), request.user))

    def put(self, request, key, pk):
        cfg = _doc_cfg(key, request.user)
        _require(request.user, cfg["tab"], "edit")
        return _save(request, key, cfg, _get_doc(cfg, request.user, pk, change=True))

    patch = put

    def delete(self, request, key, pk):
        cfg = _doc_cfg(key, request.user)
        _require(request.user, cfg["tab"], "delete")
        obj = _get_doc(cfg, request.user, pk, change=True)
        label = str(obj)
        if obj.is_draft:
            try:
                obj.delete()
            except DjangoValidationError as e:
                raise _django_error(e)
            except ProtectedError:
                raise ValidationError({"non_field_errors": [f"{label} is referenced elsewhere and cannot be deleted."]})
        else:
            reason = request.data.get("reason", "") if hasattr(request.data, "get") else ""
            reason = reason or request.query_params.get("reason", "")
            try:
                workflow.remove(obj, request.user, reason)
            except DjangoPermissionDenied as e:
                raise PermissionDenied(str(e))
            except DjangoValidationError as e:
                raise _django_error(e)
        return Response({"deleted": True, "number": label})


def _save(request, key, cfg, obj):
    """Create a document, change a draft, or correct a posted one - the web form's own steps."""
    v = _views()
    user = request.user
    amending = bool(obj and not obj.is_draft)
    if amending and not workflow.can_amend(obj, user):
        if obj.status == WorkflowDocument.POSTED:
            raise PermissionDenied(f"{obj} is posted. You do not have the right to edit a posted document.")
        raise PermissionDenied(f"{obj} is {obj.get_status_display().lower()}; return it to draft before editing it.")

    data, files = _form_data(request), request.FILES or None
    form = cfg["form"](data, files, instance=obj, user=user)
    if not form.is_valid():
        raise _errors(form)

    if amending:
        if not v._changed_names(form):
            return Response({**_detail(key, cfg, obj, user), "changed": False})
        inst = form.save(commit=False)
        v._stamp(inst, user, creating=False)

        def persist():
            inst.save()
            if hasattr(form, "save_related"):
                form.save_related(inst)

        reason = data.get("amend_reason", "")
        try:
            workflow.amend(inst, user, reason, persist, changes=v._changes(form))
        except DjangoPermissionDenied as e:
            raise PermissionDenied(str(e))
        except DjangoValidationError as e:
            raise _django_error(e)
        return Response({**_detail(key, cfg, type(inst).objects.get(pk=inst.pk), user), "changed": True})

    inst = form.save(commit=False)
    v._stamp(inst, user, creating=obj is None)
    # Files may come with a new entry, so that one filed with no signal arrives whole.
    uploads = request.FILES.getlist("files") if obj is None else []
    left_out = []
    try:
        with transaction.atomic():
            inst.full_clean()
            inst.save()
            if hasattr(form, "save_related"):
                form.save_related(inst)
            if obj is None and key in LOCATION_DOCS:
                location_svc.record_from(inst, data, user)
            if uploads:
                # In the entry's own transaction: if storage fails, nothing is saved and the phone's retry
                # sends both again, rather than finding the entry there and its photos lost. A file that is
                # not acceptable is a different matter - the entry is kept and the answer says which.
                _saved, refused = attach_svc.add_files(
                    attach_svc.DocumentStore(inst), uploads, str(data.get("attachment_caption", "")), user)
                left_out = [f"Not attached - {why}" for why in refused]
    except DjangoValidationError as e:
        raise _django_error(e)

    warnings = []
    if cfg.get("quick_post") and str(data.get("then", "")) == "post":
        try:
            workflow.transition(inst, "submit", user)
            inst = workflow.transition(inst, "post", user)
        except (DjangoPermissionDenied, DjangoValidationError) as e:
            warnings = e.messages if isinstance(e, DjangoValidationError) else [str(e)]
            inst = type(inst).objects.get(pk=inst.pk)
            if inst.status == WorkflowDocument.SUBMITTED:
                # Submitted but would not post: hand it back for correction rather than
                # leave it locked in a state nobody can edit.
                try:
                    inst = workflow.transition(inst, "reject", user, reason="Could not be posted; returned to draft.")
                except (DjangoPermissionDenied, DjangoValidationError):
                    inst = type(inst).objects.get(pk=inst.pk)
    body = _detail(key, cfg, type(inst).objects.get(pk=inst.pk), user)
    body["warnings"] = [*warnings, *left_out]
    body["not_posted"] = bool(warnings)
    return Response(body, status=200 if obj else 201)


class BatchView(V1ViewMixin, APIView):
    """Several records in one go: the web's table for the phone. ``rows`` is a list of records, each with
    every field (the shared ones repeated). All of them are saved, or none."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    def post(self, request, kind, key):
        spec = MULTI.get(key)
        if spec is None or kind != f"{spec['kind']}s":
            _unknown(request.user, "That takes one record at a time.")
        is_doc = spec["kind"] == "doc"
        cfg = _doc_cfg(key, request.user) if is_doc else _master_cfg(key, request.user)
        _require(request.user, cfg["tab"], "add")
        body = request.data if hasattr(request.data, "get") else {}
        rows = body.get("rows")
        if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
            raise ValidationError({"non_field_errors": ["Fill in at least one row."]})
        if len(rows) > multi.MAX_ROWS:
            raise ValidationError({"non_field_errors": [f"At most {multi.MAX_ROWS} rows at a time."]})

        data = [_as_form_data(row) for row in rows]
        make = _doc_form if is_doc else _master_form
        forms_ = [make(cfg, request.user, data=d) for d in data]
        problems = {}
        for number, form in enumerate(forms_, 1):
            if not form.is_valid():
                problems[number] = [str(e) if name == "__all__" else f"{form.fields[name].label or name}: {e}"
                                    for name, errs in form.errors.items() for e in errs]
        if problems:
            raise _row_errors(problems)

        saved = []
        try:
            with transaction.atomic():
                for number, (form, row) in enumerate(zip(forms_, data), 1):
                    try:
                        inst = multi._save_one(spec, cfg, form, request.user, then_post=False)
                    except DjangoValidationError as e:
                        raise _BatchRowFailed(number, [str(m) for m in e.messages])
                    if is_doc and key in LOCATION_DOCS:
                        location_svc.record_from(inst, row, request.user)
                    saved.append(inst)
        except _BatchRowFailed as failure:
            raise _row_errors({failure.row: failure.texts})

        warnings, posted = [], False
        if is_doc and cfg.get("quick_post") and str(body.get("then", "")) == "post":
            # All posted or none, as on the web. But a phone's entries may have waited hours for a signal and
            # nobody is looking at the form, so what cannot be posted is kept as drafts, with the reason.
            try:
                with transaction.atomic():
                    for number, inst in enumerate(saved, 1):
                        try:
                            workflow.transition(inst, "submit", request.user)
                            workflow.transition(type(inst).objects.get(pk=inst.pk), "post", request.user)
                        except DjangoValidationError as e:
                            raise _BatchRowFailed(number, [str(m) for m in e.messages])
                        except DjangoPermissionDenied as e:
                            raise _BatchRowFailed(number, [str(e)])
                posted = True
            except _BatchRowFailed as failure:
                warnings = [f"Row {failure.row}: {' '.join(failure.texts)}",
                            f"Nothing was posted: all {len(saved)} are saved as drafts."]

        out = []
        for inst in saved:
            fresh = type(inst).objects.get(pk=inst.pk)
            out.append({"id": fresh.pk, "title": str(getattr(fresh, cfg["number"]) if is_doc else fresh)})
        return Response({"saved": out, "count": len(out), "posted": posted, "warnings": warnings}, status=201)


class _BatchRowFailed(Exception):
    """Carries which row failed out of the transaction, so that it is rolled back."""

    def __init__(self, row, texts):
        super().__init__(texts)
        self.row, self.texts = row, texts


def _row_errors(problems):
    """``{row number: [problems]}`` as an API error: per row for the form, and in one line each for the
    phone's list of entries that could not be sent."""
    lines = [f"Row {number}: {' '.join(texts)}" for number, texts in sorted(problems.items())]
    fields = {f"row_{number}": texts for number, texts in problems.items()}
    return ValidationError({**fields, "non_field_errors": ["Nothing was saved. " + " ".join(lines)]})


class DocActionView(V1ViewMixin, APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, key, pk):
        cfg = _doc_cfg(key, request.user)
        _require(request.user, cfg["tab"], "view")
        obj = _get_doc(cfg, request.user, pk, change=True)
        action = str(request.data.get("action", ""))
        try:
            done = workflow.transition(obj, action, request.user, reason=str(request.data.get("reason", "")))
        except DjangoPermissionDenied as e:
            raise PermissionDenied(str(e))
        except DjangoValidationError as e:
            raise _django_error(e)
        except ValueError:
            raise ValidationError({"action": ["Unknown action."]})
        return Response(_detail(key, cfg, type(done).objects.get(pk=done.pk), request.user))


class OptionsView(V1ViewMixin, APIView):
    """The choices of one select field of a document or master form, narrowed to what the user may use."""
    permission_classes = [IsAuthenticated]

    def get(self, request, kind, key, field):
        if kind not in ("docs", "masters"):
            _unknown(request.user, "Unknown resource.")
        # "record" asks for the choices of a saved record's own form, which still offers what it already names.
        record = request.query_params.get("record", "")
        record = int(record) if record.isdigit() else None
        if kind == "docs":
            cfg = _doc_cfg(key, request.user)
            _require(request.user, cfg["tab"], "view")
            saved = {"instance": _get_doc(cfg, request.user, record)} if record else {}
            form = _doc_form(cfg, request.user, **saved)
        else:
            cfg = _master_cfg(key, request.user)
            _require(request.user, cfg["tab"], "view")
            saved = {"instance": _get_master(cfg, request.user, record)} if record else {}
            form = _master_form(cfg, request.user, **saved)
        if form is None or field not in form.fields or not isinstance(form.fields[field], dj_forms.ModelChoiceField):
            raise NotFound("No such field.")
        qs = form.fields[field].queryset
        ids = [int(i) for i in request.query_params.get("ids", "").split(",") if i.strip().isdigit()]
        q = request.query_params.get("q", "").strip().lower()
        try:
            limit = max(1, min(OPTION_LIMIT, int(request.query_params.get("limit", OPTION_LIMIT))))
        except ValueError:
            limit = OPTION_LIMIT
        out = []
        for o in qs[:2000]:
            label = str(o)
            if ids and o.pk not in ids:
                continue
            if q and q not in label.lower():
                continue
            out.append({"value": o.pk, "label": label, "refs": _fk_refs(o)})
            if len(out) >= limit:
                break
        return Response(out)


class ContextView(V1ViewMixin, APIView):
    """The figures an entry form shows about its flock, shed or day while it is filled in (age, birds before
    and after, what is already recorded, the standard), worked out from the form as it stands, as the website's
    page does. Nothing is saved. ``?pk=`` is the record being corrected."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, FormParser]

    def post(self, request, key):
        cfg = _doc_cfg(key, request.user)
        views = _views()
        if key not in views.CONTEXT_BUILDERS:
            _unknown(request.user, "That form shows no figures.")
        _require(request.user, cfg["tab"], "view")
        pk = request.query_params.get("pk", "")
        answer = views.preview_answer(request.user, key, _form_data(request), int(pk) if pk.isdigit() else None,
                                      lambda tab, action: _perms(request.user, tab)[action])
        return Response({"context": answer.get("context")})


class AttachmentsView(V1ViewMixin, APIView):
    """One record's files, with the web's checks and rights (and the Mobile Access switch)."""
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def _store(self, request, kind, key, pk):
        if kind == "docs":
            cfg = _doc_cfg(key, request.user)
            _require(request.user, cfg["tab"], "view")
            return cfg["tab"], attach_svc.DocumentStore(
                _get_doc(cfg, request.user, pk, change=request.method != "GET"))
        if kind == "masters" and key == "farm":
            cfg = _master_cfg(key, request.user)
            _require(request.user, cfg["tab"], "view")
            return cfg["tab"], attach_svc.FarmStore(_get_master(cfg, request.user, pk), for_api=True)
        _unknown(request.user, "That record takes no attachments.")

    def get(self, request, kind, key, pk):
        tab, store = self._store(request, kind, key, pk)
        return Response(_attach_state(store, request.user, tab))

    def post(self, request, kind, key, pk):
        tab, store = self._store(request, kind, key, pk)
        _require(request.user, tab, store.add_right)
        uploads = request.FILES.getlist("files")
        if not uploads:
            raise ValidationError({"files": ["Choose at least one file."]})
        saved, refused = attach_svc.add_files(store, uploads, str(request.data.get("caption", "")), request.user,
                                              str(request.data.get("kind", "")))
        if not saved:
            raise ValidationError({"files": refused})
        _tab, fresh = self._store(request, kind, key, pk)                  # read again, with the new files
        return Response({**_attach_state(fresh, request.user, tab), "saved": saved, "refused": refused}, status=201)

    def delete(self, request, kind, key, pk):
        tab, store = self._store(request, kind, key, pk)
        _require(request.user, tab, store.remove_right)
        if not store.remove(request.query_params.get("attachment", "")):
            raise NotFound("That attachment is not on this record.")
        _tab, fresh = self._store(request, kind, key, pk)
        return Response(_attach_state(fresh, request.user, tab))


# ==========================================================================
# masters and reports
# ==========================================================================
def _master_detail(key, cfg, obj, user):
    form = _master_form(cfg, user, instance=obj)
    v = _views()
    values, display = {}, {}
    for name, field in form.fields.items():
        raw = form.get_initial_for_field(field, name)
        values[name] = _plain(raw)
        display[name] = v._shown(field, raw)
    perms = _perms(user, cfg["tab"])
    if not _may_change_master(cfg, user, obj):
        perms = {**perms, "edit": False, "delete": False}
    closed = getattr(obj, "status", None) == "closed" and key == "flock"
    locked = bool(cfg.get("guard_edit") and cfg["guard_edit"](obj, user))
    undeletable = bool(cfg.get("guard_delete") and cfg["guard_delete"](obj, user))
    # A record in use may be changed by those allowed to, but only with a reason and after a warning.
    reasoned = bool(cfg.get("needs_reason") and cfg["needs_reason"](obj))
    extra = []
    if cfg.get("actions"):
        extra = [a for a in cfg["actions"](obj, user) if perms[cfg["action_rights"].get(a["name"], "edit")]]
    files = _attach_state(attach_svc.FarmStore(obj, for_api=True), user, cfg["tab"]) if key == "farm" else {}
    return {**files, "id": obj.pk, "key": key, "title": str(obj), "tab": cfg["tab"], "values": values,
            "display": display,
            "can_edit": bool(perms["edit"] and not closed and not locked),
            "can_remove": bool(perms["delete"] and not undeletable), "actions": extra,
            "needs_reason": reasoned,
            "note": (cfg["guard_edit"](obj, user) or "") if locked
                    else (" ".join(cfg["warnings"](obj, "edit")) if reasoned else ""),
            "delete_note": " ".join(cfg["warnings"](obj, "delete")) if reasoned and not undeletable else ""}


def _get_master(cfg, user, pk, change=False):
    obj = cfg["queryset"](user).filter(pk=pk).first()
    if obj is None:
        raise NotFound("Not found.")
    if change and not _may_change_master(cfg, user, obj):
        raise PermissionDenied(f"You can see {obj} but not change it: it is on a farm outside yours.")
    return obj


def _may_change_master(cfg, user, obj):
    return not cfg.get("change_queryset") or cfg["change_queryset"](user).filter(pk=obj.pk).exists()


def _save_master(request, key, cfg, obj):
    """Create or change a master through its web form (same validation, same stamping)."""
    if obj is not None and key == "flock" and obj.status == "closed":
        raise PermissionDenied("A closed flock cannot be edited.")
    if obj is not None and cfg.get("guard_edit") and cfg["guard_edit"](obj, request.user):
        raise PermissionDenied(cfg["guard_edit"](obj, request.user))
    reasoned = bool(obj is not None and cfg.get("needs_reason") and cfg["needs_reason"](obj))
    data = _form_data(request)
    form = _master_form(cfg, request.user, data=data, instance=obj)
    if not form.is_valid():
        raise _errors(form)
    inst = form.save(commit=False)
    _views()._stamp(inst, request.user, creating=obj is None)
    def persist():
        inst.full_clean()
        inst.save()
        form.save_m2m()
        if hasattr(form, "save_related"):
            form.save_related(inst)

    try:
        if reasoned:
            cfg["change_in_use"](inst.pk, request.user, data.get("amend_reason", ""), persist)
        else:
            with transaction.atomic():
                persist()
    except DjangoPermissionDenied as e:
        raise PermissionDenied(str(e))
    except DjangoValidationError as e:
        raise _django_error(e)
    return Response(_master_detail(key, cfg, type(inst).objects.get(pk=inst.pk), request.user),
                    status=200 if obj else 201)


class MasterDetailView(V1ViewMixin, APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def get(self, request, key, pk):
        cfg = _master_cfg(key, request.user)
        _require(request.user, cfg["tab"], "view")
        return Response(_master_detail(key, cfg, _get_master(cfg, request.user, pk), request.user))

    def put(self, request, key, pk):
        cfg = _master_cfg(key, request.user)
        _require(request.user, cfg["tab"], "edit")
        return _save_master(request, key, cfg, _get_master(cfg, request.user, pk, change=True))

    patch = put

    def delete(self, request, key, pk):
        cfg = _master_cfg(key, request.user)
        _require(request.user, cfg["tab"], "delete")
        obj = _get_master(cfg, request.user, pk, change=True)
        label = str(obj)
        if cfg.get("guard_delete") and cfg["guard_delete"](obj, request.user):
            raise PermissionDenied(cfg["guard_delete"](obj, request.user))
        if cfg.get("needs_reason") and cfg["needs_reason"](obj):
            reason = request.data.get("reason", "") if hasattr(request.data, "get") else ""
            try:
                cfg["remove_in_use"](obj.pk, request.user, reason or request.query_params.get("reason", ""))
            except DjangoPermissionDenied as e:
                raise PermissionDenied(str(e))
            except DjangoValidationError as e:
                raise _django_error(e)
            return Response({"deleted": True, "title": label})
        try:
            obj.delete()
        except ProtectedError:
            raise ValidationError({"non_field_errors": [f"{label} is in use and cannot be deleted. Make it inactive instead."]})
        except DjangoValidationError as e:
            raise _django_error(e)
        return Response({"deleted": True, "title": label})


class MasterActionView(V1ViewMixin, APIView):
    """A step a master offers beyond plain edit (a production standard's Activate and New version)."""
    permission_classes = [IsAuthenticated]

    def post(self, request, key, pk):
        cfg = _master_cfg(key, request.user)
        name = str(request.data.get("action", ""))
        if not cfg.get("do_action") or name not in cfg.get("action_rights", {}):
            raise ValidationError({"action": ["Unknown action."]})
        _require(request.user, cfg["tab"], cfg["action_rights"][name])
        obj = _get_master(cfg, request.user, pk, change=True)
        try:
            done = cfg["do_action"](obj, name, request.user)
        except DjangoValidationError as e:
            raise _django_error(e)
        return Response(_master_detail(key, cfg, type(done).objects.get(pk=done.pk), request.user))


class MasterListView(V1ViewMixin, APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser, MultiPartParser, FormParser]

    def post(self, request, key):
        cfg = _master_cfg(key, request.user)
        _require(request.user, cfg["tab"], "add")
        return _save_master(request, key, cfg, None)

    def get(self, request, key):
        cfg = _master_cfg(key, request.user)
        _require(request.user, cfg["tab"], "view")
        qs = cfg["queryset"](request.user)
        q = request.query_params.get("q", "").strip()
        if q:
            cond = Q()
            for f in cfg["search"]:
                cond |= Q(**{f"{f}__icontains": q})
            qs = qs.filter(cond)
        status = request.query_params.get("status", "")
        if status in ("active", "inactive") and hasattr(cfg["model"], "is_active"):
            qs = qs.filter(is_active=(status == "active"))
        return Response({**_paged(qs, request, lambda o: {"id": o.pk, "title": str(o), "cells": [_plain(c) for c in cfg["row"](o)]}),
                         })


def _report_view(tab):
    """The web view function behind a report tab, or None if it is not a Layer report."""
    if tab not in dict(_report_items()):
        return None
    return resolve(reverse(tab)).func


class ReportView(V1ViewMixin, APIView):
    """A report's rows as data, from the web report itself (so the two never disagree)."""
    permission_classes = [IsAuthenticated]

    def get(self, request, tab):
        func = _report_view(tab)
        if func is None:
            raise NotFound("Unknown report.")
        _require(request.user, tab, "view")
        django_request = request._request
        django_request.user = request.user
        params = django_request.GET.copy()
        params["export"] = "json"
        django_request.GET = params
        response = func(django_request)
        if response.status_code != 200:
            raise NotFound("Report unavailable.")
        body = json.loads(response.content)
        # The report is read in full (like its Excel download); the app pages it locally.
        body["filters"] = _report_filters(body.get("filters", []))
        return Response(body)


FILTER_DEFS = {
    "unit": {"name": "unit", "label": "Unit", "type": "select", "options_url": "layer/lookups/units"},
    "shed": {"name": "shed", "label": "Shed", "type": "select", "options_url": "layer/lookups/sheds"},
    "farm": {"name": "farm", "label": "Farm", "type": "select", "options_url": "layer/lookups/farms"},
    "flock": {"name": "flock", "label": "Flock", "type": "select", "options_url": "layer/lookups/flocks"},
    "customer": {"name": "customer", "label": "Customer", "type": "select", "options_url": "layer/lookups/customers"},
    "breed": {"name": "breed", "label": "Breed", "type": "select", "options_url": "layer/lookups/breeds"},
    "status": {"name": "status", "label": "Status", "type": "select", "options_url": "layer/lookups/statuses"},
    "as_of": {"name": "as_of", "label": "As of", "type": "date"},
}


def _report_filters(show):
    out = []
    for name in show:
        if name == "dates":
            out += [{"name": "from", "label": "From", "type": "date"}, {"name": "to", "label": "To", "type": "date"}]
        elif name in FILTER_DEFS:
            out.append(FILTER_DEFS[name])
    return out


class LookupView(V1ViewMixin, APIView):
    """Choices for a report's filters, within the user's Layer access. They are only for someone who may
    open a Layer report on the phone; the customer list only for the report that filters by customer."""
    permission_classes = [IsAuthenticated]

    def get(self, request, name):
        from layer.forms import scoped_farms, scoped_flocks
        from layer.models import LayerBranch, LayerBreed, LayerShed
        from layer.scoping import scope

        user = request.user
        needed = ("layer_sales_report",) if name == "customers" else tuple(tab for tab, *_ in _report_items())
        if not any(_perms(user, tab)["view"] for tab in needed):
            raise PermissionDenied("You do not have permission to do that.")
        if name == "farms":
            rows = [{"value": o.pk, "label": str(o), "refs": _fk_refs(o)} for o in scoped_farms(user)]
        elif name == "units":
            rows = [{"value": o.pk, "label": str(o), "refs": {}} for o in scope(user, LayerBranch.objects.order_by("name"))]
        elif name == "sheds":
            rows = [{"value": o.pk, "label": f"{o.name} ({o.farm.name})", "refs": _fk_refs(o)}
                    for o in scope(user, LayerShed.objects.select_related("farm").order_by("farm__name", "name"))]
        elif name == "flocks":
            rows = [{"value": o.pk, "label": str(o), "refs": _fk_refs(o)} for o in scoped_flocks(user)]
        elif name == "breeds":
            rows = [{"value": o.pk, "label": str(o), "refs": {}} for o in LayerBreed.objects.all()]
        elif name == "customers":
            from sales.models import Customer
            rows = [{"value": o.pk, "label": str(o), "refs": {}} for o in Customer.objects.order_by("name")[:OPTION_LIMIT]]
        elif name == "statuses":
            rows = [{"value": k, "label": str(label), "refs": {}} for k, label in LayerFlock.STATUSES]
        else:
            raise NotFound("Unknown lookup.")
        return Response(rows)


class SummaryView(V1ViewMixin, APIView):
    """The few headline figures under the module's header: live, so not part of the cached manifest.
    Each figure is shown only to someone who may open the screen it comes from."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from django.db.models import Sum
        from django.utils import timezone

        from layer.forms import scoped_flocks
        from layer.models import LayerBirdLedger, LayerEggCollection
        from layer.scoping import allowed_shed_ids, scope

        user, out = request.user, []
        if _perms(user, "layer_flock_list")["view"]:
            flocks = scoped_flocks(user).filter(status=LayerFlock.ACTIVE)
            held = LayerBirdLedger.objects.filter(flock__in=flocks)
            my_sheds = allowed_shed_ids(user)
            if my_sheds is not None:
                held = held.filter(shed_id__in=my_sheds)
            birds = held.aggregate(t=Sum("quantity"))["t"] or 0
            out += [{"label": "Active Flocks", "value": flocks.count()}, {"label": "Live Birds", "value": birds}]
        if _perms(user, "layer_egg_collection_list")["view"]:
            today = timezone.localdate()
            rows = scope(user, LayerEggCollection.objects.filter(status=WorkflowDocument.POSTED, date=today))
            out.append({"label": "Eggs Today", "value": sum(c.gradeable for c in rows)})
        waiting = self.awaiting_action(user)
        if waiting:                                          # a signal, so shown only when there is something to do
            out.append({"label": "Awaiting Action", "value": waiting})
        return Response(out)

    @staticmethod
    def awaiting_action(user):
        """Entries submitted, verified or approved but not yet posted, in the registers the user may open and
        within their access. The dashboard and the registers' own chips count the same entries."""
        from layer.register_totals import AWAITING_STATUSES

        total = 0
        for cfg in _views().DOCS.values():
            if cfg.get("doc_type") and _perms(user, cfg["tab"])["view"]:
                total += _scoped(cfg, user).filter(status__in=AWAITING_STATUSES).count()
        return total


# ==========================================================================
# block pages
# ==========================================================================
class DashboardPageView(V1ViewMixin, APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        _require(request.user, "layer_dashboard", "view")
        day = overview.chosen_day(request.query_params.get("date"))
        return Response(phone_pages.dashboard_page(request.user, lambda tab: _perms(request.user, tab), day))


class FlockPageView(V1ViewMixin, APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        from layer.forms import scoped_flocks

        _require(request.user, "layer_flock_list", "view")
        flock = scoped_flocks(request.user).filter(pk=pk).first()
        if flock is None:
            raise NotFound("Flock not found.")
        return Response(phone_pages.flock_page(request.user, flock, lambda tab: _perms(request.user, tab)))


# ==========================================================================
# wiring
# ==========================================================================
def layer_urls():
    """URL patterns for the Layer API; ``api.urls`` mounts them (before the router)."""
    return [
        path("layer/manifest", ManifestView.as_view(), name="layer-manifest"),
        path("layer/summary", SummaryView.as_view(), name="layer-summary"),
        path("layer/pages/dashboard", DashboardPageView.as_view(), name="layer-page-dashboard"),
        path("layer/pages/flock/<int:pk>", FlockPageView.as_view(), name="layer-page-flock"),
        path("layer/<str:kind>/<str:key>/batch", BatchView.as_view(), name="layer-batch"),
        path("layer/docs/<str:key>/", DocListView.as_view(), name="layer-docs"),
        path("layer/docs/<str:key>/<int:pk>/", DocDetailView.as_view(), name="layer-doc"),
        path("layer/docs/<str:key>/<int:pk>/action", DocActionView.as_view(), name="layer-doc-action"),
        path("layer/docs/<str:key>/context", ContextView.as_view(), name="layer-doc-context"),
        path("layer/<str:kind>/<str:key>/options/<str:field>", OptionsView.as_view(), name="layer-options"),
        path("layer/<str:kind>/<str:key>/<int:pk>/attachments", AttachmentsView.as_view(),
             name="layer-attachments"),
        path("layer/masters/<str:key>/", MasterListView.as_view(), name="layer-master"),
        path("layer/masters/<str:key>/<int:pk>/", MasterDetailView.as_view(), name="layer-master-detail"),
        path("layer/masters/<str:key>/<int:pk>/action", MasterActionView.as_view(), name="layer-master-action"),
        path("layer/reports/<str:tab>/", ReportView.as_view(), name="layer-report"),
        path("layer/lookups/<str:name>/", LookupView.as_view(), name="layer-lookup"),
    ]
