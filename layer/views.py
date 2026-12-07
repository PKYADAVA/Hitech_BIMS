"""Layer module views.

Masters and the two workflow documents are built from small factories so each
entity gets the same list / form / delete behaviour, permission naming and
data scoping without being written out four times. The url-names the factories
register are the contract with the Web-Access matrix - see ``layer.registry``.
"""
import json
import csv
import datetime
import io
import logging
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Max, Min, Prefetch, ProtectedError, Q, Sum
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from layer import dashboard_page, duplicates, formats, record_page, register_totals, workflow
from layer.formats import number as grouped
from layer.record_page import line_row
from layer.exports import excel_response
from layer import attachments as attach_svc
from layer.forms import (LayerBranchForm, LayerBreedForm, LayerChickReceiptForm,
                         LayerCollectionRoundForm, LayerDailyRecordForm, LayerEggCollectionForm,
                         LayerEggGradeForm, LayerEggGradingForm, LayerEggInspectionForm,
                         LayerEggPackingForm, LayerPackUnitForm, LayerFarmForm,
                         LayerFeedConsumptionForm,
                         LayerFlockForm, LayerHealthEventForm, LayerPlacementForm, LayerShedForm,
                         LayerShedSensorForm, LayerStandardForm, LayerVaccinationScheduleForm,
                         LayerWeightRecordForm, scoped_branches, scoped_farms, scoped_flocks, writable_flocks)
from layer.forms import LayerExpenseCategoryForm, LayerFlockExpenseForm
from layer.forms import LayerBirdTransferForm, LayerEggTransferForm, LayerStockVerificationForm
from layer.forms import LayerSalesOrderForm, LayerFlockBudgetForm
from layer.forms import LayerEquipmentForm, LayerFeedScheduleForm
from layer.models import LayerEquipment, LayerFeedSchedule
from layer.exports import document_pdf_response, pdf_response
from layer.services import feedplan
from layer.models import LayerFlockBudget
from layer.models import SALES_ORDER, LayerSalesOrder
from layer.models import EGG_DISPATCH, LayerEggDispatch
from layer.forms import LayerEggDispatchForm
from layer.models import (BIRD_TRANSFER, EGG_TRANSFER, STOCK_VERIFICATION, LayerBirdTransfer, LayerEggTransfer,
                          LayerStockVerification)
from layer.models import FLOCK_EXPENSE, LayerExpenseCategory, LayerFlockExpense
from layer.services import costing
from layer.services import farm_status
from layer.services import day_context, egg_context, overview, rearing_context, schedule_check
from layer.services import location as location_svc
from layer.forms import (LayerBirdSaleForm, LayerCustomerReceiptForm, LayerEggRateForm, LayerEggSaleForm,
                         LayerEggSaleReturnForm, LayerFlockClosureForm)
from layer.models import (BIRD_SALE, CUSTOMER_RECEIPT, EGG_SALE, EGG_SALE_RETURN, FLOCK_CLOSURE,
                          LayerBirdSale, LayerCustomerReceipt, LayerEggRate, LayerEggSale,
                          LayerEggSaleReturn, LayerFlockClosure, LayerPostingSettings)
from layer.models import (CHICK_RECEIPT, DAILY_RECORD, DOC_TYPES, EGG_COLLECTION, EGG_GRADING,
                          EGG_INSPECTION, EGG_PACKING, FEED_CONSUMPTION, HEALTH_EVENT,
                          PLACEMENT, WEIGHT_RECORD, LayerBirdLedger, LayerBranch,
                          LayerCollectionRound, LayerEggCollection, LayerEggGrade, LayerEggGrading,
                          LayerEggInspection, LayerEggPacking, LayerPackUnit,
                          LayerBreed, LayerChickReceipt, LayerDailyRecord,
                          LayerDocumentLog,
                          LayerFarm, LayerFeedConsumption, LayerHealthEvent, LayerShedSensor,
                          LayerStockLink, LayerStockSettings, LayerVaccinationSchedule,
                          LayerWeightRecord, LayerFlock,
                          LayerPlacement, LayerProductionStandard,
                          LayerProductionStandardLine, LayerShed,
                          LayerWorkflowConfig,
                          WorkflowDocument)
from layer.scoping import allowed_shed_ids, scope
from layer.services import flock as flock_svc
from layer.services import figures
from layer.services import posting
from layer.services import eggs as egg_svc
from layer.services import rearing
from layer.services.standards import (FEED_TOLERANCE_PCT, StandardsInForce, beyond_feed_tolerance, line_for,
                                      standard_for, variance_pct)
from layer.registry import MULTI
from layer.services import standards as std_svc
from layer.models import PERMISSION_TYPES, STANDARD_DOC
from layer import ui
from layer.ui import flash_validation, listed, page, parse_day, parse_int

PAGE_SIZE = 25
logger = logging.getLogger(__name__)


def _scoped_sheds(user):
    return scope(user, LayerShed.objects.select_related("farm__branch"))


def _paginate(request, qs):
    return Paginator(qs, PAGE_SIZE).get_page(request.GET.get("page"))


def _stamp(obj, user, creating):
    if creating:
        obj.created_by = user
    obj.modified_by = user


# ==========================================================================
# masters: farm, shed, breed
# ==========================================================================
def _farm_row(o):
    sheds = list(o.sheds.all())                       # prefetched by the queryset below
    return [o.code, o.name, o.branch.name, o.get_farm_type_display(), len(sheds),
            sum(s.capacity for s in sheds),
            o.manager.full_name if o.manager_id else "-"]


def _branch_row(o):
    return [o.code, o.name, len(o.farms.all()), o.manager.full_name if o.manager_id else "-",
            o.address or "-"]


def _shed_row(o):
    held = flock_svc.shed_stats([o.pk])[o.pk]
    return [o.code, o.name, o.farm.name, o.farm.branch.name, o.get_shed_type_display(), o.capacity or "No limit",
            held["housed"], held["live"], ", ".join(f["flock"].name for f in held["flocks"]) or "-"]


MASTERS = {
    "branch": dict(
        model=LayerBranch, form=LayerBranchForm, tab="layer_branch_list", title="Layer Unit",
        icon="fa-sitemap", headers=["Code", "Unit", "Farms", "Manager", "Address"],
        row=_branch_row, wants_user=True,
        queryset=lambda u: scoped_branches(u).prefetch_related(
            Prefetch("farms", queryset=scope(u, LayerFarm.objects.all()))).select_related("manager"),
        search=("code", "name", "address")),
    "farm": dict(
        model=LayerFarm, form=LayerFarmForm, tab="layer_farm_list", title="Layer Farm",
        icon="fa-tractor", headers=["Code", "Name", "Unit", "Type", "Sheds", "Capacity", "Manager"],
        row=_farm_row, wants_user=True,
        queryset=lambda u: scoped_farms(u).prefetch_related(
            Prefetch("sheds", queryset=scope(u, LayerShed.objects.all()))).select_related("manager", "supervisor"),
        search=("code", "name", "branch__name", "district", "state")),
    "shed": dict(
        model=LayerShed, form=LayerShedForm, tab="layer_shed_list", title="Layer Shed",
        icon="fa-warehouse",
        headers=["Code", "Shed", "Farm", "Unit", "Type", "Capacity", "Birds housed", "Live birds", "Flock(s)"],
        row=_shed_row,
        wants_user=True, queryset=_scoped_sheds, search=("code", "name", "farm__name")),
    "breed": dict(
        model=LayerBreed, form=LayerBreedForm, tab="layer_breed_list", title="Layer Breed",
        icon="fa-dna", headers=["Code", "Breed", "Strain", "Egg colour"],
        row=lambda o: [o.code, o.name, o.strain or "-", o.get_egg_colour_display()],
        wants_user=False, queryset=lambda u: LayerBreed.objects.all(), search=("code", "name", "strain")),
}


def _master_cards(cfg, qs):
    """The totals above a master list: how many records, how many are active, and what the master adds."""
    total = qs.count()
    active = qs.filter(is_active=True).count()
    cards = [["Records", grouped(total)], ["Active", grouped(active)], ["Inactive", grouped(total - active)]]
    return cards + [list(card) for card in cfg["cards"](qs)] if cfg.get("cards") else cards


def _equipment_cards(qs):
    repair = qs.filter(status=LayerEquipment.REPAIR).count()
    return [["Needs repair", grouped(repair), bool(repair)]]


def _master_views(key, cfg):
    model, tab = cfg["model"], cfg["tab"]
    changeable = cfg.get("change_queryset") or cfg["queryset"]

    @login_required
    def list_view(request):
        qs = cfg["queryset"](request.user)
        q = (request.GET.get("q") or "").strip()
        if q:
            cond = Q()
            for f in cfg["search"]:
                cond |= Q(**{f"{f}__icontains": q})
            qs = qs.filter(cond)
        status = request.GET.get("status", "")
        if status in ("active", "inactive"):
            qs = qs.filter(is_active=(status == "active"))
        cards = _master_cards(cfg, qs)
        notes = cfg["notes"](request.user) if cfg.get("notes") else []
        pg, more = listed(qs)
        mine = None
        if cfg.get("change_queryset"):
            mine = set(cfg["change_queryset"](request.user).values_list("pk", flat=True))
        marks = cfg["marks"]() if callable(cfg.get("marks")) else cfg.get("marks", {})
        rows = []
        for o in pg:
            cells = cfg["row"](o)
            rows.append({"obj": o, "cells": cells, "pairs": [(c, marks.get(c, "")) for c in cells],
                         "locked": mine is not None and o.pk not in mine})
        return page(request, "layer_master_list.html", tab, {
            "cfg": cfg, "key": key, "rows": rows, "cards": cards, "notes": notes, "page_obj": pg, "more": more,
            "q": q, "status": status, "multi_url": reverse(f"layer_{key}_multi") if key in MULTI else ""})

    @login_required
    def form_view(request, pk=None):
        obj = get_object_or_404(changeable(request.user), pk=pk) if pk else None
        kwargs = {"user": request.user} if cfg["wants_user"] else {}
        form = cfg["form"](request.POST or None, instance=obj, **kwargs)
        if request.method == "POST" and form.is_valid():
            inst = form.save(commit=False)
            _stamp(inst, request.user, creating=obj is None)
            inst.save()
            form.save_m2m()
            messages.success(request, f"{cfg['title']} {inst} saved.")
            return redirect(tab)
        return page(request, "layer_form.html", tab, {
            "form": form, "title": f"{'Edit' if obj else 'Add'} {cfg['title']}",
            "back": tab, "icon": cfg["icon"], "obj": obj})

    @login_required
    @require_POST
    def toggle_view(request, pk):
        obj = get_object_or_404(changeable(request.user), pk=pk)
        obj.is_active = not obj.is_active
        _stamp(obj, request.user, creating=False)
        obj.save()
        messages.success(request, f"{obj} is now {'active' if obj.is_active else 'inactive'}.")
        if isinstance(obj, LayerFarm) and not obj.is_active:
            birds = farm_status.birds_on(obj.pk)
            left = f"{grouped(birds)} birds" if birds else ("eggs in stock" if farm_status.has_eggs(obj) else "")
            if left:
                messages.warning(request, f"{obj.name} still has {left}. Work on what is there, selling and moving "
                                          "it out stay open; nothing new can be sent to this farm.")
        return redirect(tab)

    @login_required
    @require_POST
    def delete_view(request, pk):
        obj = get_object_or_404(changeable(request.user), pk=pk)
        try:
            label = str(obj)
            obj.delete()
            messages.success(request, f"{label} deleted.")
        except ProtectedError:
            messages.error(request, f"{obj} is in use and cannot be deleted. Make it inactive instead.")
        return redirect(tab)

    return list_view, form_view, toggle_view, delete_view


def _sensor_row(o):
    s = o.sensor
    reading = (f"{s.temperature_c} C / {s.humidity_pct}%" if s.temperature_c is not None else "-")
    return [o.shed.farm.name, o.shed.name, s.alias or s.device_id, reading,
            f"{s.last_update:%d-%b-%Y %H:%M}" if s.last_update else "-"]


MASTERS["collection_round"] = dict(
    model=LayerCollectionRound, form=LayerCollectionRoundForm, tab="layer_collection_round_list",
    title="Collection Round", icon="fa-clock",
    headers=["Round", "Starts at", "Order"],
    row=lambda o: [o.name, f"{o.start_time:%H:%M}" if o.start_time else "-", o.sort_order],
    wants_user=False, queryset=lambda u: LayerCollectionRound.objects.all(), search=("name",))
MASTERS["egg_grade"] = dict(
    model=LayerEggGrade, form=LayerEggGradeForm, tab="layer_egg_grade_list",
    title="Egg Grade", icon="fa-egg",
    headers=["Code", "Grade", "Weight band (g)", "Inventory item", "Order"],
    row=lambda o: [o.code, o.name, f"{o.min_weight_g} - {o.max_weight_g or 'and above'}",
                   f"{o.item.item_code} - {o.item.description}", o.sort_order],
    wants_user=False, queryset=lambda u: LayerEggGrade.objects.select_related("item"),
    search=("code", "name", "item__description"))
MASTERS["pack_unit"] = dict(
    model=LayerPackUnit, form=LayerPackUnitForm, tab="layer_pack_unit_list",
    title="Pack Unit", icon="fa-box",
    headers=["Pack", "Eggs it holds"], row=lambda o: [o.name, o.eggs_per_unit],
    wants_user=False, queryset=lambda u: LayerPackUnit.objects.all(), search=("name",))
MASTERS["vaccination_schedule"] = dict(
    model=LayerVaccinationSchedule, form=LayerVaccinationScheduleForm, tab="layer_vaccination_schedule_list",
    title="Vaccination Schedule", icon="fa-syringe",
    headers=["Vaccination", "Breed", "Due at (days)", "Route", "Usual product", "Withdrawal (days)"],
    row=lambda o: [o.name, o.breed.name if o.breed_id else "All breeds", o.age_days, o.get_route_display(),
                   (o.item.description or o.item.item_code) if o.item_id else "-", o.withdrawal_days],
    wants_user=False, queryset=lambda u: LayerVaccinationSchedule.objects.select_related("breed", "item"),
    search=("name", "breed__name", "item__description"))
MASTERS["shed_sensor"] = dict(
    model=LayerShedSensor, form=LayerShedSensorForm, tab="layer_shed_sensor_list",
    title="Shed Sensor", icon="fa-temperature-half",
    headers=["Farm", "Shed", "Sensor", "Latest reading", "Updated"],
    row=_sensor_row, wants_user=True,
    queryset=lambda u: scope(u, LayerShedSensor.objects.select_related("shed__farm", "sensor")),
    search=("shed__name", "shed__farm__name", "sensor__alias", "sensor__device_id"))

branch_list, branch_form, branch_toggle, branch_delete = _master_views("branch", MASTERS["branch"])
_generic_farm_list, _generic_farm_form, farm_toggle, farm_delete = _master_views("farm", MASTERS["farm"])
from layer.views_farm import (farm_detail, farm_document_add, farm_document_delete, farm_document_download,  # noqa: E402
                              farm_form, farm_list, farm_photo_add, farm_photo_delete)
_generic_shed_list, _generic_shed_form, shed_toggle, shed_delete = _master_views("shed", MASTERS["shed"])
from layer.views_shed import shed_detail, shed_form, shed_list  # noqa: E402
breed_list, breed_form, breed_toggle, breed_delete = _master_views("breed", MASTERS["breed"])
(collection_round_list, collection_round_form, collection_round_toggle,
 collection_round_delete) = _master_views("collection_round", MASTERS["collection_round"])
egg_grade_list, egg_grade_form, egg_grade_toggle, egg_grade_delete = _master_views(
    "egg_grade", MASTERS["egg_grade"])
pack_unit_list, pack_unit_form, pack_unit_toggle, pack_unit_delete = _master_views(
    "pack_unit", MASTERS["pack_unit"])
(vaccination_schedule_list, vaccination_schedule_form, vaccination_schedule_toggle,
 vaccination_schedule_delete) = _master_views("vaccination_schedule", MASTERS["vaccination_schedule"])
shed_sensor_list, shed_sensor_form, shed_sensor_toggle, shed_sensor_delete = _master_views(
    "shed_sensor", MASTERS["shed_sensor"])


# ==========================================================================
# production standards (versioned)
# ==========================================================================
STANDARD_COLUMNS = ["age_weeks", "hen_day_pct", "hen_housed_eggs", "egg_weight_g",
                    "body_weight_g", "feed_g_per_bird_day", "cum_mortality_pct", "lighting_hours"]


@login_required
def standard_list(request):
    qs = (LayerProductionStandard.objects.select_related("breed")
          .annotate(n=Count("lines"), first_week=Min("lines__age_weeks"), last_week=Max("lines__age_weeks"))
          .order_by("breed__name", "-version"))
    breed = parse_int(request.GET.get("breed"))
    if breed:
        qs = qs.filter(breed_id=breed)
    status = request.GET.get("status", "")
    if status in dict(LayerProductionStandard.STATUSES):
        qs = qs.filter(status=status)
    pg, more = listed(qs)
    # The cards describe every standard, whatever is filtered below them.
    totals = dict(LayerProductionStandard.objects.values_list("status").annotate(c=Count("pk")).order_by())
    uncovered = list(LayerBreed.objects.filter(is_active=True)
                     .exclude(standards__status=LayerProductionStandard.ACTIVE).values_list("name", flat=True))
    may_edit, may_delete = (std_svc.may_change_in_use(request.user, a) for a in ("edit", "delete"))
    for s in pg:
        s.may_edit = s.is_editable or may_edit
        s.may_delete = s.is_editable or may_delete
        s.delete_warning = "" if s.is_editable or not may_delete else " ".join(std_svc.in_use_warnings(s, "delete"))
    return page(request, "layer_standard_list.html", "layer_standard_list", {
        "page_obj": pg, "more": more, "breeds": LayerBreed.objects.all(), "breed": breed,
        "statuses": LayerProductionStandard.STATUSES, "status": status,
        "kpis": {"active": totals.get("active", 0), "draft": totals.get("draft", 0),
                 "retired": totals.get("retired", 0), "uncovered": uncovered},
        "history": std_svc.change_history()})


@login_required
def standard_form(request, pk=None):
    obj = get_object_or_404(LayerProductionStandard, pk=pk) if pk else None
    in_use = bool(obj and not obj.is_editable)
    if in_use and not std_svc.may_change_in_use(request.user, "edit"):
        messages.error(request, f"{obj} is {obj.get_status_display().lower()}. You do not have the right to edit a "
                                "standard that is in use. Create a new version instead.")
        return redirect("layer_standard_list")
    warnings = std_svc.in_use_warnings(obj, "edit") if in_use else []
    form = LayerStandardForm(request.POST or None, instance=obj)
    if request.method == "POST" and form.is_valid() and in_use:
        inst = form.save(commit=False)
        _stamp(inst, request.user, creating=False)
        try:
            changed = std_svc.change_in_use(inst.pk, request.user, request.POST.get("amend_reason", ""), inst.save)
        except PermissionDenied as e:
            messages.error(request, str(e))
        except ValidationError as e:
            flash_validation(request, e)
        else:
            messages.success(request, f"{inst} updated." if changed else "Nothing was changed.")
            return redirect("layer_standard_lines", pk=inst.pk)
    elif request.method == "POST" and form.is_valid():
        inst = form.save(commit=False)
        _stamp(inst, request.user, creating=obj is None)
        inst.save()
        messages.success(request, f"{inst} saved. Now enter its weekly values.")
        return redirect("layer_standard_lines", pk=inst.pk)
    return page(request, "layer_form.html", "layer_standard_list", {
        "form": form, "title": f"{'Edit' if obj else 'Add'} Production Standard",
        "back": "layer_standard_list", "icon": "fa-chart-line", "obj": obj,
        "amending": in_use, "amend_warnings": warnings, "amend_reason": request.POST.get("amend_reason", "")})


def _num(text, label, row):
    text = (text or "").strip()
    if text in ("", "-", "NA", "na", "N/A"):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        raise ValidationError(f"Row {row}: {label} '{text}' is not a number.")


def parse_standard_rows(text):
    """Turn pasted/typed rows into line objects (unsaved), or raise ValidationError."""
    lines, seen, errors = [], set(), []
    reader = csv.reader(io.StringIO(text.replace("\t", ",")), skipinitialspace=True)
    for n, cells in enumerate(reader, start=1):
        cells = [c.strip() for c in cells]
        if not any(cells):
            continue
        if not cells[0].replace(".", "", 1).isdigit():
            if n == 1:
                continue                      # a header row
            errors.append(f"Row {n}: the first value must be the age in weeks.")
            continue
        cells += [""] * (len(STANDARD_COLUMNS) - len(cells))
        try:
            week = int(Decimal(cells[0]))
            values = {c: _num(v, c, n) for c, v in zip(STANDARD_COLUMNS[1:], cells[1:len(STANDARD_COLUMNS)])}
        except ValidationError as e:
            errors.extend(e.messages)
            continue
        if week in seen:
            errors.append(f"Row {n}: week {week} appears twice.")
            continue
        seen.add(week)
        if all(v is None for v in values.values()):
            errors.append(f"Row {n}: week {week} has no values.")
            continue
        line = LayerProductionStandardLine(age_weeks=week, **values)
        try:
            line.full_clean(exclude=["standard"])
        except ValidationError as e:
            for field, msgs in e.message_dict.items():
                errors.extend(f"Row {n}: {field.replace('_', ' ')} - {m}" for m in msgs)
            continue
        lines.append(line)
    if errors:
        raise ValidationError(errors)
    if not lines:
        raise ValidationError("Enter at least one weekly row.")
    return lines


def _lines_as_text(standard):
    def f(v):
        return "" if v is None else format(v.normalize(), "f")
    return "\n".join(",".join([str(l.age_weeks)] + [f(getattr(l, c)) for c in STANDARD_COLUMNS[1:]])
                     for l in standard.lines.all())


@login_required
def standard_lines(request, pk):
    std = get_object_or_404(LayerProductionStandard.objects.select_related("breed"), pk=pk)
    text = _lines_as_text(std)
    in_use = not std.is_editable
    may_edit = std.is_editable or std_svc.may_change_in_use(request.user, "edit")
    reason = ""
    if request.method == "POST":
        if not may_edit:
            messages.error(request, "You do not have the right to edit a standard that is in use.")
            return redirect("layer_standard_lines", pk=std.pk)
        reason = request.POST.get("amend_reason", "")
        text = request.POST.get("rows", "")
        try:
            new_lines = parse_standard_rows(text)
        except ValidationError as e:
            for m in e.messages[:10]:
                messages.error(request, m)
        else:
            def replace_rows():
                std.lines.all().delete()
                LayerProductionStandardLine.objects.bulk_create(
                    [LayerProductionStandardLine(standard=std, **{
                        c: getattr(l, c) for c in STANDARD_COLUMNS}) for l in new_lines])
                std.modified_by = request.user
                std.save()

            try:
                if in_use:
                    changed = std_svc.change_in_use(std.pk, request.user, reason, replace_rows)
                else:
                    with transaction.atomic():
                        replace_rows()
                    changed = True
            except PermissionDenied as e:
                messages.error(request, str(e))
            except ValidationError as e:
                flash_validation(request, e)
            else:
                messages.success(request, f"{len(new_lines)} weekly rows saved." if changed else "Nothing was changed.")
                return redirect("layer_standard_lines", pk=std.pk)
    return page(request, "layer_standard_lines.html", "layer_standard_list", {
        "std": std, "rows_text": text, "lines": std.lines.all(), "columns": STANDARD_COLUMNS,
        "in_use": in_use, "may_edit": may_edit, "amend_reason": reason,
        "amend_warnings": std_svc.in_use_warnings(std, "edit") if in_use and may_edit else [],
        "history": std_svc.change_history(std.pk)})


@login_required
@require_POST
def standard_activate(request, pk):
    with transaction.atomic():
        std = get_object_or_404(LayerProductionStandard.objects.select_for_update(), pk=pk)
        if std.status != LayerProductionStandard.DRAFT:
            messages.error(request, "Only a draft standard can be activated.")
        elif not std.lines.exists():
            messages.error(request, "Enter the weekly values before activating.")
        else:
            LayerProductionStandard.objects.filter(
                breed=std.breed, status=LayerProductionStandard.ACTIVE).update(
                status=LayerProductionStandard.RETIRED)
            std.status = LayerProductionStandard.ACTIVE
            std.activated_at = timezone.now()
            std.modified_by = request.user
            std.save()
            messages.success(request, f"{std} is now the standard in force for {std.breed.name}.")
    return redirect("layer_standard_list")


@login_required
@require_POST
def standard_new_version(request, pk):
    src = get_object_or_404(LayerProductionStandard, pk=pk)
    with transaction.atomic():
        new = LayerProductionStandard.objects.create(
            breed=src.breed, name=src.name, remarks=src.remarks, created_by=request.user,
            modified_by=request.user, brooding_weeks=src.brooding_weeks,
            laying_start_week=src.laying_start_week, transfer_age_weeks=src.transfer_age_weeks,
            min_uniformity_pct=src.min_uniformity_pct, weight_tolerance_pct=src.weight_tolerance_pct)
        LayerProductionStandardLine.objects.bulk_create(
            [LayerProductionStandardLine(standard=new, **{c: getattr(l, c) for c in STANDARD_COLUMNS})
             for l in src.lines.all()])
    messages.success(request, f"{new} created as a draft copy of {src}.")
    return redirect("layer_standard_lines", pk=new.pk)


@login_required
@require_POST
def standard_delete(request, pk):
    std = get_object_or_404(LayerProductionStandard, pk=pk)
    if std.status == LayerProductionStandard.DRAFT:
        std.delete()
        messages.success(request, "Draft standard deleted.")
        return redirect("layer_standard_list")
    label = str(std)
    try:
        std_svc.remove_in_use(std.pk, request.user, request.POST.get("reason", ""))
    except PermissionDenied as e:
        messages.error(request, str(e))
    except ValidationError as e:
        flash_validation(request, e)
    else:
        messages.success(request, f"{label} deleted. What it said is kept in the change history.")
    return redirect("layer_standard_list")


# ==========================================================================
# flocks
# ==========================================================================
@login_required
def flock_list(request):
    qs = scoped_flocks(request.user)
    f = {k: request.GET.get(k, "") for k in ("farm", "breed", "status", "q")}
    if parse_int(f["farm"]):
        qs = flock_svc.flocks_on_farm(qs, int(f["farm"]))
    if parse_int(f["breed"]):
        qs = qs.filter(breed_id=int(f["breed"]))
    if f["status"] in dict(LayerFlock.STATUSES):
        qs = qs.filter(status=f["status"])
    if f["q"].strip():
        qs = qs.filter(Q(name__icontains=f["q"].strip()) | Q(code__icontains=f["q"].strip()))
    by_status = dict(qs.values_list("status").annotate(n=Count("pk")).order_by())
    live = LayerBirdLedger.objects.filter(flock__in=qs).aggregate(t=Sum("quantity"))["t"] or 0
    cards = [["Flocks", grouped(sum(by_status.values()))]] + [
        [label, grouped(by_status.get(code, 0))] for code, label in LayerFlock.STATUSES] + [
        ["Live birds", grouped(live)]]
    pg, more = listed(qs)
    mine = set(writable_flocks(request.user).values_list("pk", flat=True))
    rows = [{"obj": o, "live": o.live_birds(), "weeks": o.age_weeks(), "locked": o.pk not in mine} for o in pg]
    return page(request, "layer_flock_list.html", "layer_flock_list", {
        "rows": rows, "cards": cards, "page_obj": pg, "more": more, "f": f, "farms": scoped_farms(request.user),
        "breeds": LayerBreed.objects.all(), "statuses": LayerFlock.STATUSES})


@login_required
def flock_form(request, pk=None):
    obj = get_object_or_404(writable_flocks(request.user), pk=pk) if pk else None
    if obj and obj.status == LayerFlock.CLOSED:
        messages.error(request, "A closed flock cannot be edited.")
        return redirect("layer_flock_detail", pk=obj.pk)
    form = LayerFlockForm(request.POST or None, instance=obj, user=request.user)
    if request.method == "POST" and form.is_valid():
        inst = form.save(commit=False)
        _stamp(inst, request.user, creating=obj is None)
        inst.save()
        messages.success(request, f"Flock {inst.name} saved.")
        return redirect("layer_flock_detail", pk=inst.pk)
    return page(request, ["layer_flock_form.html", "layer_form.html"], "layer_flock_list", {
        "form": form, "title": f"{'Edit' if obj else 'Add'} Flock", "back": "layer_flock_list",
        "icon": "fa-feather", "obj": obj})


@login_required
def flock_detail(request, pk):
    flock = get_object_or_404(scoped_flocks(request.user), pk=pk)
    extra = {}
    if not writable_flocks(request.user).filter(pk=flock.pk).exists():
        from user.access import tab_action_perms
        extra["tp"] = {**tab_action_perms(request.user, "layer_flock_list"), "edit": False, "delete": False}
        extra["flock_gone"] = True
    shown = overview.flock_overview(request.user, flock)
    if extra and shown["stage_line"]["next"]:                       # no way in to a flock that is not theirs now
        shown["stage_line"]["next"]["url"] = ""
    return page(request, "layer_flock_detail.html", "layer_flock_list", {**shown, **extra})


@login_required
@require_POST
def flock_delete(request, pk):
    flock = get_object_or_404(writable_flocks(request.user), pk=pk)
    if flock.receipts.exists() or flock.placements.exists() or flock.ledger.exists():
        messages.error(request, "This flock has receipts or placements and cannot be deleted.")
        return redirect("layer_flock_detail", pk=flock.pk)
    flock.delete()
    messages.success(request, "Flock deleted.")
    return redirect("layer_flock_list")


# ==========================================================================
# workflow documents: chick receipt, placement
# ==========================================================================
def _receipt_cells(o):
    return [o.receipt_no, f"{o.date:%d-%b-%Y}", o.flock.name, o.supplier.name,
            o.qty_received, o.net_birds, o.amount]


def _placement_cells(o):
    return [o.placement_no, f"{o.date:%d-%b-%Y}", o.flock.name, o.shed.name,
            o.get_kind_display(), o.quantity]


DOCS = {
    "chick_receipt": dict(
        model=LayerChickReceipt, form=LayerChickReceiptForm, tab="layer_chick_receipt_list",
        doc_type=CHICK_RECEIPT, title="Chick Receipt", icon="fa-truck-ramp-box",
        headers=["Receipt No", "Date", "Flock", "Supplier", "Received", "Net live", "Amount"],
        cells=_receipt_cells, number="receipt_no",
        select=("flock", "supplier")),
    "placement": dict(
        model=LayerPlacement, form=LayerPlacementForm, tab="layer_placement_list",
        doc_type=PLACEMENT, title="Placement", icon="fa-house-user",
        headers=["Placement No", "Date", "Flock", "Shed", "Kind", "Birds"],
        cells=_placement_cells, number="placement_no",
        select=("flock", "shed", "receipt")),
}


def _shown(field, value):
    """A form value as the user would read it (a foreign key by name, not by id)."""
    if value in (None, "", []):
        return "-"
    queryset = getattr(field, "queryset", None)
    if queryset is not None and not isinstance(value, (list, tuple)):
        found = queryset.model.objects.filter(pk=getattr(value, "pk", value)).first()
        if found is not None:
            return str(found)
    return str(value)


def _changed_names(form):
    """The fields whose submitted value differs from what the document held.

    Compared directly rather than through ``form.changed_data``: a field whose model
    default is a callable (a date defaulting to today) is only reported there when the
    page also posted a hidden "initial" copy, which must not decide whether an edit
    counts as a change."""
    return [name for name, field in form.fields.items()
            if field.has_changed(form.get_initial_for_field(field, name),
                                 field.widget.value_from_datadict(form.data, form.files, form.add_prefix(name)))]


def _changes(form):
    """What an edit changed, one line per field, for the document log."""
    lines = []
    for name in _changed_names(form):
        field = form.fields[name]
        lines.append(f"{field.label or name}: {_shown(field, form.initial.get(name))} "
                     f"-> {_shown(field, form.cleaned_data.get(name))}")
    return "\n".join(lines)


# Documents whose narration the user may type and which have no narration to preview, but which still show
# the figures of what is being entered.
CONTEXT_ONLY = ("chick_receipt", "placement")


def _preview_url(key, cfg, form, obj):
    """Where the page asks for a live narration - only for documents whose narration is written
    for the user (not the two that let the user type their own) - and for the figures of the entry."""
    from django.urls import reverse
    narrated = hasattr(cfg["model"], "build_narration") and "narration" not in form.fields
    if not (narrated or key in CONTEXT_ONLY):
        return ""
    return reverse("layer_narration_preview", args=[key]) + (f"?pk={obj.pk}" if obj else "")


#: The entry forms that show the figures of the flock, shed or day they are about while they are filled in, and
#: the function that works them out. The website's page and the phone's form both ask for them.
CONTEXT_BUILDERS = {
    "daily_record": lambda user, form, docs: day_context.of_form(user, form),
    "feed_consumption": lambda user, form, docs: day_context.of_feed_form(user, form),
    "weight_record": lambda user, form, docs: rearing_context.of_weight_form(user, form),
    "flock_closure": lambda user, form, docs: rearing_context.of_closure_form(user, form, docs),
    "bird_transfer": lambda user, form, docs: rearing_context.of_transfer_form(user, form),
    "health_event": lambda user, form, docs: rearing_context.of_health_form(user, form),
    "chick_receipt": lambda user, form, docs: rearing_context.of_receipt_form(user, form),
    "placement": lambda user, form, docs: rearing_context.of_placement_form(user, form),
    "egg_collection": lambda user, form, docs: egg_context.of_collection_form(user, form),
    "egg_inspection": lambda user, form, docs: egg_context.of_inspection_form(user, form),
    "egg_packing": lambda user, form, docs: egg_context.of_packing_form(user, form),
}


def preview_answer(user, key, data, pk, can):
    """The narration a document would get, and the figures and context of the entry, from a form as it stands
    (``data`` is what the form would be sent), without saving anything. ``can(tab, action)`` says what this
    caller may do: the website asks the web matrix, the phone adds its own switch."""
    cfg = DOCS[key]
    obj = None
    if pk:
        obj = get_object_or_404(doc_queryset(cfg, user, change=True), pk=pk)
    form = cfg["form"](data, instance=obj, user=user)
    form.is_valid()                                   # builds form.instance from whatever is valid so far
    try:
        if hasattr(form, "preview_lines"):
            form.instance.preview_lines = form.preview_lines()
        text = form.instance.build_narration() or "" if hasattr(form.instance, "build_narration") else ""
    except Exception:
        text = ""
    answer = {"narration": text}
    # Stock and rates are for someone entering or correcting: seeing the register is not enough.
    if can(cfg["tab"], "add") or can(cfg["tab"], "edit"):
        try:
            answer["figures"] = figures.grid_figures(form)
            if key in CONTEXT_BUILDERS:
                answer["context"] = CONTEXT_BUILDERS[key](user, form, DOCS)
        except Exception:                                 # a half-typed form must never break the page
            logger.exception("Layer figures could not be worked out for %s", key)
    return answer


@login_required
@require_POST
def narration_preview(request, key):
    """The narration a document would get, from the form as it stands, lines and all, without saving
    anything."""
    cfg = DOCS.get(key)
    if cfg is None or not (hasattr(cfg["model"], "build_narration") or key in CONTEXT_ONLY):
        raise Http404
    # The address is shared by every document type, so the type's own screen is checked here: a
    # preview of a sale shows the rates from the rate master.
    from user.access import user_can
    if not user_can(request.user, cfg["tab"], "view"):
        raise PermissionDenied
    return JsonResponse(preview_answer(request.user, key, request.POST, parse_int(request.GET.get("pk")),
                                       lambda tab, action: user_can(request.user, tab, action)))


def doc_queryset(cfg, user, change=False):
    """Every document of this type the user may see (unit, farm and shed limits) - or, with ``change``, may
    edit, act on or delete. Shared by the web, the phone API and the attachments."""
    return scope(user, cfg["model"].objects.select_related(*cfg["select"]), change=change)


def may_change(cfg, user, obj):
    return doc_queryset(cfg, user, change=True).filter(pk=obj.pk).exists()


def doc_filter(cfg, qs, params):
    """The register's filters (status, flock, dates, number search); ``params`` is any mapping."""
    f = {k: params.get(k, "") or "" for k in ("status", "flock", "from", "to", "q")}
    for name in ("from", "to"):
        day = parse_day(f[name])
        f[name] = day.isoformat() if day else ""
    if f["status"] in dict(WorkflowDocument.STATUSES):
        qs = qs.filter(status=f["status"])
    elif f["status"] == register_totals.AWAITING:
        qs = qs.filter(status__in=register_totals.AWAITING_STATUSES)
    if parse_int(f["flock"]) and cfg.get("has_flock", True):
        qs = qs.filter(flock_id=int(f["flock"]))
    if f["from"]:
        qs = qs.filter(date__gte=f["from"])
    if f["to"]:
        qs = qs.filter(date__lte=f["to"])
    if f["q"].strip():
        qs = qs.filter(**{f"{cfg['number']}__icontains": f["q"].strip()})
    return qs, f


def delete_note(obj):
    """What deleting this entry will really undo, in words, for the panel that asks."""
    if obj.status == WorkflowDocument.CANCELLED:
        return ("What it had posted was reversed when it was cancelled. It is removed from the register; "
                "a log line stays on record.")
    if obj.status != WorkflowDocument.POSTED:
        return "It has not been posted, so there is nothing to reverse. It is removed; a log line stays on record."
    if isinstance(obj, LayerFlockClosure):
        return "The flock is reopened, then the closure is removed. A log line stays on record."
    undone = []
    ct = ContentType.objects.get_for_model(type(obj))
    if LayerBirdLedger.objects.filter(source_content_type=ct, source_object_id=obj.pk).exists():
        undone.append("bird counts")
    if hasattr(obj, "stock_links") and obj.stock_links():
        undone.append("stock")
    if posting.vouchers_for(obj).filter(status="Posted").exists():
        undone.append("the accounts")
    if not undone:
        return "It changed no bird counts, stock or accounts. It is removed; a log line stays on record."
    named = " and ".join([", ".join(undone[:-1]), undone[-1]]) if len(undone) > 1 else undone[0]
    return (f"Its effect on {named} is reversed first, then it is removed. "
            "The reversal and a log line stay on record.")


def _doc_views(key, cfg):
    model, tab = cfg["model"], cfg["tab"]
    doc_type = cfg["doc_type"]

    def scoped(user, change=False):
        return doc_queryset(cfg, user, change=change)

    @login_required
    def list_view(request):
        qs, f = doc_filter(cfg, scoped(request.user), request.GET)
        pg, more = listed(qs)
        may_amend = workflow.can(request.user, doc_type, "edit")
        may_remove = workflow.can(request.user, doc_type, "delete")
        files = attach_svc.by_object(pg)
        mine = set(scoped(request.user, change=True).filter(pk__in=[o.pk for o in pg]).values_list("pk", flat=True))
        # a record type may give the website a fuller register than the phone's, built for all its rows at once
        if "register" in cfg:
            columns, cells = cfg["register"](request.user, pg)
        else:
            if cfg.get("warm"):
                cfg["warm"](pg)
            columns, cells = [(h, False) for h in cfg["headers"]], [cfg["cells"](o) for o in pg]
        rows = [{"obj": o, "cells": shown, "files": files.get(o.pk, []), "locked": o.pk not in mine,
                 "amend": may_amend and o.status == WorkflowDocument.POSTED,
                 "remove": may_remove and o.status != WorkflowDocument.DRAFT} for o, shown in zip(pg, cells)]
        return page(request, "layer_doc_list.html", tab, {
            "columns": columns,
            "multi_url": reverse(f"layer_{key}_multi") if key in MULTI else "",
            "cfg": cfg, "key": key, "rows": rows, "page_obj": pg, "more": more, "f": f,
            "totals": register_totals.totals(key, model, qs, f["status"]),
            "active_filters": sum(1 for value in f.values() if value.strip()),
            "flocks": scoped_flocks(request.user),
            "statuses": [*WorkflowDocument.STATUSES, (register_totals.AWAITING, "Awaiting action")]})

    @login_required
    def form_view(request, pk=None):
        obj = get_object_or_404(scoped(request.user, change=True), pk=pk) if pk else None
        amending = bool(obj and not obj.is_draft)
        if amending and not workflow.can_amend(obj, request.user):
            if obj.status == WorkflowDocument.POSTED:
                messages.error(request, f"{obj} is posted. You do not have the right to edit a posted document.")
            else:
                messages.error(request, f"{obj} is {obj.get_status_display().lower()}; "
                                        "return it to draft before editing it.")
            return redirect(f"layer_{key}_detail", pk=obj.pk)
        initial = {} if obj else {k: v for k, v in request.GET.items()
                                  if k in ("flock", "farm", "order", "dispatch") and v.isdigit()}
        form = cfg["form"](request.POST or None, request.FILES or None, instance=obj,
                           user=request.user, initial=initial)
        if amending and request.method == "POST" and form.is_valid():
            if not _changed_names(form):
                # adding a file alone is not a correction: nothing is reversed and no reason is asked
                if not attach_svc.attach_from_form(request, obj, tab):
                    messages.info(request, "Nothing was changed.")
                return redirect(f"layer_{key}_detail", pk=obj.pk)
            inst = form.save(commit=False)
            _stamp(inst, request.user, creating=False)

            def persist():
                inst.save()
                if hasattr(form, "save_related"):
                    form.save_related(inst)

            try:
                workflow.amend(inst, request.user, request.POST.get("amend_reason", ""), persist,
                               changes=_changes(form))
            except PermissionDenied as e:
                messages.error(request, str(e))
            except ValidationError as e:
                flash_validation(request, e)
            else:
                messages.success(request, f"{cfg['title']} {getattr(inst, cfg['number'])} corrected. "
                                          "Its earlier entries were reversed and the new figures posted.")
                attach_svc.attach_from_form(request, inst, tab)
                return redirect(f"layer_{key}_detail", pk=inst.pk)
        elif request.method == "POST" and not amending and form.is_valid():
            inst = form.save(commit=False)
            _stamp(inst, request.user, creating=obj is None)
            try:
                with transaction.atomic():
                    inst.full_clean()
                    inst.save()
                    if hasattr(form, "save_related"):
                        form.save_related(inst)
            except ValidationError as e:
                flash_validation(request, e)
            else:
                label = getattr(inst, cfg["number"])
                attach_svc.attach_from_form(request, inst, tab)
                if cfg.get("quick_post") and request.POST.get("then") == "post":
                    try:
                        workflow.transition(inst, "submit", request.user)
                        inst = workflow.transition(inst, "post", request.user)
                    except (PermissionDenied, ValidationError) as e:
                        flash_validation(request, e)
                        inst = type(inst).objects.get(pk=inst.pk)
                        if inst.status == WorkflowDocument.SUBMITTED:
                            # Submitted but would not post: hand it back for correction
                            # instead of leaving it locked in a state nobody can edit.
                            try:
                                inst = workflow.transition(inst, "reject", request.user,
                                                           reason="Could not be posted; returned to draft.")
                            except (PermissionDenied, ValidationError):
                                inst = type(inst).objects.get(pk=inst.pk)
                        messages.warning(
                            request, f"{label} was saved as {inst.get_status_display().lower()}; "
                                     "it has not been posted.")
                    else:
                        messages.success(request, f"{cfg['title']} {label} posted.")
                else:
                    messages.success(request, f"{cfg['title']} {label} saved as a draft.")
                return redirect(f"layer_{key}_detail", pk=inst.pk)
        extra = cfg["context"](request) if cfg.get("context") else {}
        return page(request, [f"layer_{key}_form.html", "layer_form.html"], tab, {
            "form": form, "title": f"{'Correct posted' if amending else 'Edit' if obj else 'Add'} {cfg['title']}",
            "back": tab, "amending": amending, "amend_reason": request.POST.get("amend_reason", ""),
            "preview_url": _preview_url(key, cfg, form, obj), "context_only": key in CONTEXT_ONLY,
            "icon": cfg["icon"], "obj": obj, "key": key, "quick_post": cfg.get("quick_post"),
            "dup_fields": json.dumps(duplicates.fields_for(key)) if duplicates.fields_for(key) else "",
            "attach_box": True, "att_list": attach_svc.DocumentStore(obj).items() if obj else [],
            "can_quick_post": workflow.can(request.user, cfg["doc_type"], "submit")
            and workflow.can(request.user, cfg["doc_type"], "post"), **extra})

    @login_required
    def detail_view(request, pk):
        obj = get_object_or_404(scoped(request.user), pk=pk)
        if (request.GET.get("export") or "").lower() == "pdf":
            detail = cfg["detail_rows"](obj) if cfg.get("detail_rows") else []
            stamps = [(label, f"{when:%d-%b-%Y %H:%M}" + (f" by {who.get_username()}" if who else ""))
                      for label, when, who in (("Created", obj.created_at, obj.created_by),
                                               ("Submitted", obj.submitted_at, obj.submitted_by),
                                               ("Verified", obj.verified_at, obj.verified_by),
                                               ("Approved", obj.approved_at, obj.approved_by),
                                               ("Posted", obj.posted_at, obj.posted_by),
                                               ("Cancelled", obj.cancelled_at, obj.cancelled_by)) if when]
            links = [(l.get_kind_display(), f"{l.stock_document} - {l.item.description or l.item.item_code} "
                                            f"x {l.quantity} @ {l.rate}")
                     for l in (obj.stock_links() if hasattr(obj, "stock_links") else [])]
            who = obj.flock.name if getattr(obj, "flock_id", None) else getattr(getattr(obj, "farm", None), "name", "")
            return document_pdf_response(cfg["title"], str(obj), obj.get_status_display(),
                                         f"{who} - {obj.date:%d-%b-%Y}".strip(" -"), detail,
                                         narration=getattr(obj, "narration", ""), stamps=stamps, links=links)
        extra = {}
        detail_rows = cfg["detail_rows"](obj) if cfg.get("detail_rows") else []
        cards, shown_rows, lines_table = record_page.arrange(key, obj, detail_rows)
        changeable = may_change(cfg, request.user, obj)
        if not changeable:
            # seen from the other end of a move, or a flock that has since left: look, do not touch
            from user.access import tab_action_perms
            extra["tp"] = {**tab_action_perms(request.user, tab), "add": False, "edit": False, "delete": False}
        return page(request, [f"layer_{key}_detail.html", "layer_doc_detail.html"], tab, {
            "cfg": cfg, "key": key, "obj": obj, "att_list": attach_svc.DocumentStore(obj).items(),
            "view_only": not changeable,
            "entry_location": location_svc.describe(obj),
            "detail_rows": detail_rows,
            "figure_cards": cards, "shown_rows": shown_rows, "lines_table": lines_table,
            "day": day_context.of_record(request.user, obj) if key == "daily_record" else None,
            "stock_links": obj.stock_links() if hasattr(obj, "stock_links") else [],
            "actions": workflow.available_actions(obj, request.user) if changeable else [],
            "checker_note": workflow.checker_note(obj, request.user) if changeable else "",
            "wf": LayerWorkflowConfig.for_doc(cfg["doc_type"]),
            "delete_note": delete_note(obj),
            "can_edit": obj.is_draft and changeable,
            "can_amend": changeable and workflow.can_amend(obj, request.user),
            "can_remove": changeable and workflow.can_remove(obj, request.user),
            "history": LayerDocumentLog.objects.filter(doc_type=doc_type, doc_id=obj.pk).select_related("user"),
            **extra})

    @login_required
    @require_POST
    def action_view(request, pk):
        obj = get_object_or_404(scoped(request.user, change=True), pk=pk)
        action = request.POST.get("action", "")
        try:
            done = workflow.transition(obj, action, request.user, reason=request.POST.get("reason", ""))
        except PermissionDenied as e:
            messages.error(request, str(e))
        except ValidationError as e:
            flash_validation(request, e)
        except ValueError:
            messages.error(request, "Unknown action.")
        else:
            messages.success(request, f"{done} is now {done.get_status_display().lower()}.")
        return redirect(f"layer_{key}_detail", pk=obj.pk)

    @login_required
    @require_POST
    def delete_view(request, pk):
        obj = get_object_or_404(scoped(request.user, change=True), pk=pk)
        if not obj.is_draft:
            label = str(obj)
            try:
                workflow.remove(obj, request.user, request.POST.get("reason", ""))
            except PermissionDenied as e:
                messages.error(request, str(e))
            except ValidationError as e:
                flash_validation(request, e)
            else:
                messages.success(request, f"{label} deleted. Its effects were reversed first; "
                                          "the reversing entries and a log entry remain.")
                return redirect(tab)
            return redirect(f"layer_{key}_detail", pk=obj.pk)
        try:
            label = str(obj)
            obj.delete()
        except ValidationError as e:
            flash_validation(request, e)
            return redirect(f"layer_{key}_detail", pk=obj.pk)
        except ProtectedError:
            messages.error(request, f"{obj} is referenced elsewhere and cannot be deleted.")
            return redirect(f"layer_{key}_detail", pk=obj.pk)
        messages.success(request, f"{label} deleted.")
        return redirect(tab)

    return list_view, form_view, detail_view, action_view, delete_view


def _date(o):
    return f"{o.date:%d-%b-%Y}"


def _health_context(request):
    import json
    return {"schedule_defaults_json": json.dumps({
        str(sc.pk): {"item": sc.item_id or "", "route": sc.route, "withdrawal": sc.withdrawal_days}
        for sc in LayerVaccinationSchedule.objects.filter(is_active=True)})}


DOCS["daily_record"] = dict(
    model=LayerDailyRecord, form=LayerDailyRecordForm, tab="layer_daily_record_list",
    doc_type=DAILY_RECORD, title="Daily Record", icon="fa-clipboard-list", quick_post=True,
    headers=["Record No", "Date", "Flock", "Shed", "Dead", "Culled", "Closing birds"],
    cells=lambda o: [o.record_no, _date(o), o.flock.name, o.shed.name, o.mortality, o.culls,
                     o.closing_birds],
    register=day_context.register, warm=day_context.warm_birds,
    number="record_no", select=("flock", "shed"),
    detail_rows=lambda o: [
        ("Flock", f"{o.flock.name} ({o.flock.breed.name})"), ("Shed", f"{o.shed.farm.name} / {o.shed.name}"),
        ("Opening birds", o.opening_birds), ("Mortality", o.mortality), ("Culling", o.culls),
        ("Closing birds", o.closing_birds),
        ("Dead and culled % of opening", f"{o.mortality_pct}%" if o.mortality_pct is not None else "-"),
        ("Water (litres)", o.water_litres if o.water_litres is not None else "-"),
        ("Temperature (C)", f"{o.temp_min_c} - {o.temp_max_c}" if o.temp_min_c is not None else "-"),
        ("Humidity", f"{o.humidity_pct}%" if o.humidity_pct is not None else "-"),
        ("Lighting (hours)", o.lighting_hours if o.lighting_hours is not None else "-"),
        ("Supervisor", o.supervisor.full_name if o.supervisor_id else "-")])
DOCS["feed_consumption"] = dict(
    model=LayerFeedConsumption, form=LayerFeedConsumptionForm, tab="layer_feed_consumption_list",
    doc_type=FEED_CONSUMPTION, title="Feed Consumption", icon="fa-seedling", quick_post=True,
    headers=["Consumption No", "Date", "Flock", "Shed", "Feed", "Kg", "g / bird"],
    cells=lambda o: [o.consumption_no, _date(o), o.flock.name, o.shed.name,
                     o.item.description or o.item.item_code, o.quantity_kg,
                     o.grams_per_bird if o.grams_per_bird is not None else "-"],
    number="consumption_no", select=("flock", "shed", "item"), warm=day_context.warm_birds,
    detail_rows=lambda o: [
        ("Flock", f"{o.flock.name} ({o.flock.breed.name})"), ("Shed", f"{o.shed.farm.name} / {o.shed.name}"),
        ("Feed item", f"{o.item.item_code} - {o.item.description}"), ("Quantity (kg)", o.quantity_kg),
        ("Birds in shed", o.birds_in_shed()),
        ("Grams per bird", o.grams_per_bird if o.grams_per_bird is not None else "-"),
        ("Issued from", o.farm.feed_store or "-")])
DOCS["weight_record"] = dict(
    model=LayerWeightRecord, form=LayerWeightRecordForm, tab="layer_weight_record_list",
    doc_type=WEIGHT_RECORD, title="Weight Monitoring", icon="fa-weight-scale", quick_post=True,
    headers=["Record No", "Date", "Flock", "Shed", "Sample", "Avg (g)", "Uniformity %"],
    cells=lambda o: [o.record_no, _date(o), o.flock.name, o.shed.name, o.sample_size, o.avg_weight_g,
                     o.uniformity_pct if o.uniformity_pct is not None else "-"],
    number="record_no", select=("flock", "shed"),
    detail_rows=lambda o: _weight_rows(o))
DOCS["health_event"] = dict(
    model=LayerHealthEvent, form=LayerHealthEventForm, tab="layer_health_event_list",
    doc_type=HEALTH_EVENT, title="Vaccination & Medicine", icon="fa-syringe", quick_post=True,
    headers=["Event No", "Date", "Flock", "Shed", "Kind", "Product", "Birds"],
    cells=lambda o: [o.event_no, _date(o), o.flock.name, o.shed.name, o.get_kind_display(),
                     o.item.description or o.item.item_code, o.birds_treated],
    number="event_no", select=("flock", "shed", "item"), context=_health_context,
    detail_rows=lambda o: [
        ("Flock", f"{o.flock.name} ({o.flock.breed.name})"), ("Shed", f"{o.shed.farm.name} / {o.shed.name}"),
        ("Kind", o.get_kind_display()), ("Scheduled vaccination", o.schedule or "-"),
        ("Product", f"{o.item.item_code} - {o.item.description}"), ("Quantity", o.quantity),
        ("Birds treated", o.birds_treated), ("Route", o.get_route_display()),
        ("Reason", o.reason or "-"), ("Veterinarian", o.veterinarian or "-"),
        ("Batch no", o.batch_no or "-"),
        ("Egg withdrawal",
         f"{o.withdrawal_days} days, until {o.withdrawal_until:%d-%b-%Y}" if o.withdrawal_days else "None")])


def _weight_rows(o):
    line, var = rearing.weight_vs_standard(o)
    std = standard_for(o.flock.breed, o.date)
    rows = [("Flock", f"{o.flock.name} ({o.flock.breed.name})"),
            ("Shed", f"{o.shed.farm.name} / {o.shed.name}"),
            ("Age at weighing", f"{o.flock.age_weeks(o.date)} weeks"),
            ("Birds weighed", o.sample_size), ("Average weight (g)", o.avg_weight_g),
            ("Lightest / heaviest (g)", f"{o.min_weight_g or '-'} / {o.max_weight_g or '-'}"),
            ("Uniformity", f"{o.uniformity_pct}%" if o.uniformity_pct is not None else "-")]
    if line and line.body_weight_g:
        rows.append(("Standard weight (g)", f"{line.body_weight_g} ({std})"))
        rows.append(("Against standard", f"{var:+}%" if var is not None else "-"))
    else:
        rows.append(("Standard weight (g)", "No standard row for this age"))
    return rows


def _egg_collection_rows(o):
    rows = [("Flock", f"{o.flock.name} ({o.flock.breed.name})"), ("Shed", f"{o.shed.farm.name} / {o.shed.name}"),
            ("Round", o.round.name)]
    rows += [(f.replace("_", " ").capitalize() + " eggs", getattr(o, f)) for f in
             LayerEggCollection.GRADEABLE + LayerEggCollection.WASTAGE]
    rows += [("For grading", o.gradeable), ("Wasted", f"{o.wastage} ({o.wastage_pct}%)" if o.total else 0),
             ("Total laid", o.total),
             ("Birds in the shed that day", o.birds_laying()),
             ("Supervisor", o.supervisor.full_name if o.supervisor_id else "-")]
    return rows


def _grading_rows(o):
    rows = [("Farm", o.farm.name), ("Egg store", o.farm.egg_store or "-"),
            ("Ungraded eggs used", o.ungraded_used)]
    rows += [line_row(f"Grade {l.grade.code} - {l.grade.name}", l.quantity) for l in o.lines.select_related("grade")]
    rows += [("Graded in total", o.graded_total), ("Wasted in grading", o.wastage),
             ("Unaccounted", o.unaccounted)]
    return rows


DOCS["egg_collection"] = dict(
    model=LayerEggCollection, form=LayerEggCollectionForm, tab="layer_egg_collection_list",
    doc_type=EGG_COLLECTION, title="Egg Collection", icon="fa-egg", quick_post=True,
    headers=["Collection No", "Date", "Flock", "Shed", "Round", "For grading", "Wasted"],
    cells=lambda o: [o.collection_no, _date(o), o.flock.name, o.shed.name, o.round.name, o.gradeable, o.wastage],
    number="collection_no", select=("flock", "shed", "round"),
    detail_rows=_egg_collection_rows)
DOCS["egg_grading"] = dict(
    model=LayerEggGrading, form=LayerEggGradingForm, tab="layer_egg_grading_list",
    doc_type=EGG_GRADING, title="Egg Grading", icon="fa-sort", quick_post=True, has_flock=False,
    headers=["Grading No", "Date", "Farm", "Eggs used", "Graded", "Wasted"],
    cells=lambda o: [o.grading_no, _date(o), o.farm.name, o.ungraded_used, o.graded_total, o.wastage],
    number="grading_no", select=("farm",), detail_rows=_grading_rows)
DOCS["egg_inspection"] = dict(
    model=LayerEggInspection, form=LayerEggInspectionForm, tab="layer_egg_inspection_list",
    doc_type=EGG_INSPECTION, title="Egg Inspection", icon="fa-magnifying-glass", quick_post=True,
    headers=["Inspection No", "Date", "Flock", "Shed", "Sample", "Defects %", "Result"],
    cells=lambda o: [o.inspection_no, _date(o), o.flock.name, o.shed.name, o.sample_size,
                     o.defect_pct, "Pass" if o.passed else "Fail"],
    number="inspection_no", select=("flock", "shed"),
    detail_rows=lambda o: [
        ("Flock", f"{o.flock.name} ({o.flock.breed.name})"), ("Shed", f"{o.shed.farm.name} / {o.shed.name}"),
        ("Eggs inspected", o.sample_size), ("Cracked", o.cracked), ("Dirty", o.dirty),
        ("Blood spots", o.blood_spots), ("Weak shell", o.weak_shell), ("Defective in all", o.defects),
        ("Defect rate", f"{o.defect_pct}% (limit {LayerStockSettings.get_solo().max_defect_pct}%)"),
        ("Result", "Pass" if o.passed else "Fail"),
        ("Average egg weight (g)", o.avg_egg_weight_g if o.avg_egg_weight_g is not None else "-")])
DOCS["egg_packing"] = dict(
    model=LayerEggPacking, form=LayerEggPackingForm, tab="layer_egg_packing_list",
    doc_type=EGG_PACKING, title="Egg Packing", icon="fa-box-open", quick_post=True, has_flock=False,
    headers=["Packing No", "Date", "Farm", "Grade", "Pack", "Packs", "Eggs"],
    cells=lambda o: [o.packing_no, _date(o), o.farm.name, o.grade.code, o.pack_unit.name, o.packs, o.eggs],
    number="packing_no", select=("farm", "grade", "pack_unit"),
    detail_rows=lambda o: [
        ("Farm", o.farm.name), ("Egg store", o.farm.egg_store or "-"), ("Grade", f"{o.grade.code} - {o.grade.name}"),
        ("Pack", str(o.pack_unit)), ("Packs", o.packs), ("Eggs packed", o.eggs),
        ("Packing material", f"{o.material_item.description or o.material_item.item_code} x {o.material_qty}"
         if o.material_item_id else "-")])

(receipt_list, receipt_form, receipt_detail, receipt_action, receipt_delete
 ) = _doc_views("chick_receipt", DOCS["chick_receipt"])
(egg_collection_list, egg_collection_form, egg_collection_detail, egg_collection_action,
 egg_collection_delete) = _doc_views("egg_collection", DOCS["egg_collection"])
(egg_grading_list, egg_grading_form, egg_grading_detail, egg_grading_action,
 egg_grading_delete) = _doc_views("egg_grading", DOCS["egg_grading"])
(egg_inspection_list, egg_inspection_form, egg_inspection_detail, egg_inspection_action,
 egg_inspection_delete) = _doc_views("egg_inspection", DOCS["egg_inspection"])
(egg_packing_list, egg_packing_form, egg_packing_detail, egg_packing_action,
 egg_packing_delete) = _doc_views("egg_packing", DOCS["egg_packing"])
(daily_record_list, daily_record_form, daily_record_detail, daily_record_action,
 daily_record_delete) = _doc_views("daily_record", DOCS["daily_record"])
(feed_consumption_list, feed_consumption_form, feed_consumption_detail, feed_consumption_action,
 feed_consumption_delete) = _doc_views("feed_consumption", DOCS["feed_consumption"])
(weight_record_list, weight_record_form, weight_record_detail, weight_record_action,
 weight_record_delete) = _doc_views("weight_record", DOCS["weight_record"])
(health_event_list, health_event_form, health_event_detail, health_event_action,
 health_event_delete) = _doc_views("health_event", DOCS["health_event"])
(placement_list, placement_form, placement_detail, placement_action, placement_delete
 ) = _doc_views("placement", DOCS["placement"])


@login_required
def shed_options(request):
    """Sheds of a flock's farm, with room left - feeds the placement form."""
    flock = get_object_or_404(scoped_flocks(request.user), pk=parse_int(request.GET.get("flock"), 0))
    out = []
    occupied_only = request.GET.get("occupied") == "1"
    if occupied_only:                           # where the flock's birds are, on whichever farm
        farm_ids = flock_svc.farm_ids_on(flock)
    else:                                       # where more may be placed
        farm_ids = flock_svc.farms_holding(flock) or {flock.farm_id}
    sheds = _scoped_sheds(request.user).filter(farm_id__in=farm_ids, is_active=True)
    if not occupied_only:                       # nothing new goes to an inactive farm
        sheds = sheds.filter(farm__is_active=True)
    for s in sheds.order_by("farm__name", "name"):
        held = flock_svc.shed_birds(s.pk)
        mine = (LayerBirdLedger.objects.filter(flock=flock, shed=s).aggregate(t=Sum("quantity"))["t"] or 0)
        if occupied_only and mine <= 0:
            continue
        label = str(s) if len(farm_ids) > 1 else s.name
        out.append({"id": s.pk, "label": label, "held": held, "capacity": s.capacity,
                    "free": (s.capacity - held) if s.capacity else None, "flock_birds": mine})
    return JsonResponse({"sheds": out, "opening": flock.is_opening_balance})


@login_required
def shed_climate(request):
    """Latest reading of the sensors mapped to a shed, as a hint for the daily record."""
    shed = get_object_or_404(_scoped_sheds(request.user), pk=parse_int(request.GET.get("shed"), 0))
    for m in LayerShedSensor.objects.filter(shed=shed, is_active=True).select_related("sensor"):
        s = m.sensor
        if s.temperature_c is not None:
            return JsonResponse({"found": True, "sensor": s.alias or s.device_id,
                                 "temperature": str(s.temperature_c),
                                 "humidity": str(s.humidity_pct) if s.humidity_pct is not None else None,
                                 "at": s.last_update.isoformat() if s.last_update else None})
    return JsonResponse({"found": False})


@login_required
def receipt_options(request):
    """Posted receipts of a flock that still have birds to place."""
    flock = get_object_or_404(scoped_flocks(request.user), pk=parse_int(request.GET.get("flock"), 0))
    out = []
    for r in flock.receipts.filter(status=WorkflowDocument.POSTED):
        left = r.unplaced_birds()
        if left > 0:
            out.append({"id": r.pk, "label": f"{r.receipt_no} ({r.date:%d-%b-%Y})", "left": left})
    return JsonResponse({"receipts": out})


# ==========================================================================
# dashboard
# ==========================================================================
@login_required
def dashboard(request):
    day = overview.chosen_day(request.GET.get("date"))
    data = overview.dashboard(request.user, day)
    return page(request, "layer_dashboard.html", "layer_dashboard",
                {**data, "sections": dashboard_page.sections(request.user, data)})


# ==========================================================================
# reports
# ==========================================================================
def report_payload(title, headers, rows, filters_ctx, criteria, cards=None):
    """A report as plain data: title, columns, every row as text, and the filters it offers. ``totals`` are the
    figures the screen shows above its table, so a phone can lead with them; ``rows`` is unchanged (the closing
    totals row stays in it) so an app that does not read ``totals`` shows what it always did."""
    show = filters_ctx.get("show")
    if show is None:
        show = [name for name, ctx_key in (("farm", "farms"), ("flock", "flocks"), ("customer", "customers"),
                                           ("breed", "breeds"), ("status", "statuses")) if ctx_key in filters_ctx]
    return {"title": title, "headers": list(headers), "criteria": criteria, "filters": list(show),
            "totals": [[str(head), "" if cell is None else str(cell)] for head, cell in _totals_of(headers, rows, cards)],
            "rows": [["" if c is None else str(c) for c in r] for r in rows]}


def _picked(options, pk, attr="name"):
    """The name behind a report filter, for its heading. Looked up only among what this user is offered,
    so an id typed into the address names nothing."""
    if not pk:
        return "All"
    found = options.filter(pk=pk).first()
    return getattr(found, attr) if found else "not available"


#: How a report labels the closing row it appends.
TOTAL_LABELS = ("Total", "Net")


def _heading_line(*parts):
    """A report heading: its parts set apart, so that it reads on screen, on paper and on the phone."""
    return "  |  ".join(part for part in parts if part)


def _period(first, last):
    if first and last:
        return f"Dates: {first:%d-%b-%Y} to {last:%d-%b-%Y}"
    if first:
        return f"Dates: from {first:%d-%b-%Y}"
    if last:
        return f"Dates: up to {last:%d-%b-%Y}"
    return "Dates: all"


def _asked_period(request):
    """``(first day, last day)`` from the From and To filters; ``None`` where there is none."""
    return parse_day(request.GET.get("from")), parse_day(request.GET.get("to"))


def _totals_of(headers, rows, cards):
    """The figures shown above a report: its own cards, else the non-blank cells of its closing totals row."""
    if cards is not None:
        return cards
    _lines, total = _split_total(rows)
    return [] if total is None else [
        (head, cell) for head, cell in zip(headers, total) if str(cell) not in ("", "-", *TOTAL_LABELS)]


def _split_total(rows):
    """``(lines, closing totals row or None)``. The screen shows the totals on every page, not only the last."""
    if rows and any(isinstance(c, str) and c in TOTAL_LABELS for c in rows[-1]):
        return rows[:-1], rows[-1]
    return rows, None


def _by_flock(headers, rows):
    """A report that lists one line per day for several flocks reads better with each flock's days together than
    with the flocks interleaved day by day. Only the order changes: the lines, their figures and the closing
    Total row are the same, and within a flock the days keep their order. One flock (or none) is left as it is."""
    if "Flock" not in headers:
        return rows
    at = headers.index("Flock")
    lines, total = _split_total(rows)
    if len({line[at] for line in lines if len(line) > at}) < 2:
        return rows
    ordered = sorted(lines, key=lambda line: str(line[at]).casefold())          # stable: days keep their order
    return ordered + ([total] if total is not None else [])


def _report(request, tab, title, headers, rows, filters_ctx, criteria, cards=None, method="", mark=None,
            by_flock=False):
    """``cards``: the totals shown above the table on screen, where the closing row alone does not say enough.
    ``mark(row)``: ``{column: how to show that cell}`` on screen - ``{"badge": classes}``, or words under a
    figure ``{"note": words, "tone": class, "order": number it sorts as}``. Exports and the phone are not marked.
    ``method``: how the figures are worked out - folded away on screen, printed under the heading elsewhere."""
    if by_flock:
        rows = _by_flock(headers, rows)
    kind = (request.GET.get("export") or "").lower()
    told = _heading_line(criteria, method)
    if kind == "excel":
        return excel_response(title, headers, rows, told)
    if kind == "pdf":
        return pdf_response(title, headers, rows, told)
    if kind == "json":
        # What the phone app reads: the same rows, plus which filters this report understands
        # (so the app draws them from the report itself rather than from a copy of this list).
        return JsonResponse(report_payload(title, headers, rows, filters_ctx, told, cards))
    lines, total = _split_total(rows)
    printing = request.GET.get("print") == "all"        # every line on one page, for the printer
    # Search and sorting work on what the page was sent, so they are offered only when that is every row.
    searchable = not printing and 0 < len(lines) <= ui.REPORT_LIMIT
    pg = None if printing or searchable else _paginate(request, lines)
    shown = list(lines if pg is None else pg.object_list)
    totals = _totals_of(headers, rows, cards)
    return page(request, "layer_report.html", tab, {
        "title": title, "headers": headers, "page_obj": pg, "printing": printing,
        "rows": shown + ([total] if total is not None else []), "has_total": total is not None,
        "body_rows": shown, "total_row": total, "searchable": searchable,
        "styled_rows": [[(cell, marks.get(i)) for i, cell in enumerate(row)]
                        for row, marks in ((row, mark(row) if mark else {}) for row in shown)],
        "too_long": not printing and len(lines) > ui.REPORT_LIMIT, "report_limit": ui.REPORT_LIMIT,
        "totals": totals, "line_count": len(lines), "total_rows": len(rows), "criteria": criteria,
        "method": method, **filters_ctx})


@login_required
def flock_register_report(request):
    qs = scoped_flocks(request.user)
    farm, breed, status = (parse_int(request.GET.get("farm")), parse_int(request.GET.get("breed")),
                           request.GET.get("status", ""))
    qs = _on_unit(qs, parse_int(request.GET.get("unit")))
    if farm:
        qs = flock_svc.flocks_on_farm(qs, farm)
    if breed:
        qs = qs.filter(breed_id=breed)
    if status in dict(LayerFlock.STATUSES):
        qs = qs.filter(status=status)
    rows = [[f.code, f.name, f.farm_label(), f.breed.name,
             f.hatch_date.strftime("%d-%b-%Y") if f.hatch_date else "-",
             f.age_weeks() if f.age_weeks() is not None else "-", f.birds_housed(),
             f.live_birds(), f.get_status_display()] for f in qs]
    return _report(request, "layer_flock_register_report", "Flock Register",
                   ["Code", "Flock", "Farm", "Breed", "Hatch date", "Age (wks)", "Housed", "Live", "Status"],
                   rows, {**_place_options(request.user), "breeds": LayerBreed.objects.all(),
                          "statuses": LayerFlock.STATUSES, "show": ("unit", "farm", "breed", "status"),
                          "f": request.GET},
                   _heading_line(_unit_words(request), f"Farm: {_picked(scoped_farms(request.user), farm)}",
                                 f"Breed: {_picked(LayerBreed.objects.all(), breed)}",
                                 f"Status: {dict(LayerFlock.STATUSES).get(status, 'All')}"))


@login_required
def placement_report(request):
    qs = scope(request.user, LayerPlacement.objects.select_related(
        "flock", "shed", "receipt", "shed__farm")).filter(status=WorkflowDocument.POSTED)
    d_from, d_to = _asked_period(request)
    farm = parse_int(request.GET.get("farm"))
    if d_from:
        qs = qs.filter(date__gte=d_from)
    if d_to:
        qs = qs.filter(date__lte=d_to)
    unit, _farm, one_shed = _asked_places(request)
    if unit:
        qs = qs.filter(shed__farm__branch_id=unit)
    if farm:
        qs = qs.filter(shed__farm_id=farm)
    if one_shed:
        qs = qs.filter(shed_id=one_shed)
    rows = [[p.date.strftime("%d-%b-%Y"), p.placement_no, p.flock.name, p.shed.farm.name, p.shed.name,
             p.get_kind_display(), p.receipt.receipt_no if p.receipt_id else "-", p.quantity]
            for p in qs.order_by("date", "id")]
    total = sum(r[-1] for r in rows)
    rows.append(["", "", "", "", "", "", "Total", total]) if rows else None
    return _report(request, "layer_placement_report", "Placement Report",
                   ["Date", "Placement", "Flock", "Farm", "Shed", "Kind", "Receipt", "Birds"],
                   rows, {**_place_options(request.user), "show": ("unit", "farm", "shed", "dates"),
                          "f": request.GET},
                   _heading_line(_period(d_from, d_to), _unit_words(request),
                                 f"Farm: {_picked(scoped_farms(request.user), farm)}", _shed_words(request)))


@login_required
def population_report(request):
    as_of = parse_day(request.GET.get("as_of")) or timezone.localdate()
    farm = parse_int(request.GET.get("farm"))
    qs = LayerBirdLedger.objects.filter(date__lte=as_of).filter(
        shed__in=_scoped_sheds(request.user))
    unit, _farm, one_shed = _asked_places(request)
    if unit:
        qs = qs.filter(shed__farm__branch_id=unit)
    if farm:
        qs = qs.filter(shed__farm_id=farm)
    if one_shed:
        qs = qs.filter(shed_id=one_shed)
    agg = (qs.values("shed__farm__name", "shed__name", "shed__capacity", "flock__name",
                     "flock__breed__name").annotate(birds=Sum("quantity"))
           .order_by("shed__farm__name", "shed__name", "flock__name"))
    rows = [[a["shed__farm__name"], a["shed__name"], a["flock__name"], a["flock__breed__name"],
             a["birds"], a["shed__capacity"] or "No limit"] for a in agg if a["birds"]]
    cards = []
    if rows:
        by_farm = {}
        for r in rows:
            by_farm[r[0]] = by_farm.get(r[0], 0) + r[4]
        cards = [("Live birds", sum(by_farm.values()))]
        if len(by_farm) > 1:
            cards += [(f"Birds at {name}", birds) for name, birds in by_farm.items()]
        rows.append(["", "", "", "Total", sum(r[4] for r in rows), ""])
    return _report(request, "layer_population_report", "Bird Population",
                   ["Farm", "Shed", "Flock", "Breed", "Live birds", "Shed capacity"], rows,
                   {**_place_options(request.user), "show": ("unit", "farm", "shed", "as_of"), "f": request.GET,
                    "as_of": as_of.isoformat()},
                   _heading_line(f"As of: {as_of:%d-%b-%Y}", _unit_words(request),
                                 f"Farm: {_picked(scoped_farms(request.user), farm)}", _shed_words(request)),
                   cards=cards)


def _asked_places(request):
    """``(unit, farm, shed)`` ids from the filters; ``None`` where there is none."""
    return tuple(parse_int(request.GET.get(name)) for name in ("unit", "farm", "shed"))


def _unit_options(user):
    return scope(user, LayerBranch.objects.all()).order_by("name")


def _shed_options(user):
    return _scoped_sheds(user).order_by("farm__name", "name")


def _place_options(user):
    """What the Unit, Farm and Shed filters offer: the user's own."""
    return {"units": _unit_options(user), "farms": scoped_farms(user), "sheds": _shed_options(user)}


def _unit_words(request):
    """The Unit part of a report heading: said only when one is chosen."""
    unit = parse_int(request.GET.get("unit"))
    return f"Unit: {_picked(_unit_options(request.user), unit)}" if unit else ""


def _shed_words(request):
    shed = parse_int(request.GET.get("shed"))
    if not shed:
        return ""
    found = _shed_options(request.user).filter(pk=shed).first()
    return f"Shed: {found.name} ({found.farm.name})" if found else "Shed: not available"


def _on_unit(flocks, unit):
    """``flocks`` narrowed to those on one of the unit's farms now. It chooses which flocks are listed; it never
    divides a flock's own figures."""
    if not unit:
        return flocks
    return flock_svc.flocks_on_farms(flocks, LayerFarm.objects.filter(branch_id=unit).values_list("pk", flat=True))


def _sheds_in_view(request):
    """Ids of the sheds a report's shed-by-shed figures cover: those the user may see, narrowed by the Unit,
    Farm and Shed filters. ``None``: all of them."""
    unit, farm, shed = _asked_places(request)
    if not (unit or farm or shed):
        return allowed_shed_ids(request.user)
    sheds = _scoped_sheds(request.user)
    if unit:
        sheds = sheds.filter(farm__branch_id=unit)
    if farm:
        sheds = sheds.filter(farm_id=farm)
    if shed:
        sheds = sheds.filter(pk=shed)
    return set(sheds.values_list("pk", flat=True))


def _doc_report_filters(request, qs, shed="shed"):
    """Unit / farm / shed / flock / date filters shared by the rearing reports. ``shed`` names the field the
    place is read from."""
    unit, farm, one_shed = _asked_places(request)
    flock = parse_int(request.GET.get("flock"))
    d_from, d_to = _asked_period(request)
    if unit:
        qs = qs.filter(**{f"{shed}__farm__branch_id": unit})
    if one_shed:
        qs = qs.filter(**{f"{shed}_id": one_shed})
    if farm:
        qs = qs.filter(**{f"{shed}__farm_id": farm})
    if flock:
        qs = qs.filter(flock_id=flock)
    if d_from:
        qs = qs.filter(date__gte=d_from)
    if d_to:
        qs = qs.filter(date__lte=d_to)
    crit = _heading_line(_period(d_from, d_to), _unit_words(request),
                         f"Farm: {_picked(scoped_farms(request.user), farm)}", _shed_words(request),
                         f"Flock: {_picked(scoped_flocks(request.user), flock)}")
    return qs, crit


def _rearing_ctx(request, show=("unit", "farm", "shed", "flock", "dates")):
    return {**_place_options(request.user), "flocks": scoped_flocks(request.user), "show": show, "f": request.GET}


@login_required
def mortality_report(request):
    qs = scope(request.user, LayerDailyRecord.objects.select_related("flock", "shed", "shed__farm")
               .filter(status=WorkflowDocument.POSTED))
    qs, crit = _doc_report_filters(request, qs)
    moves = scope(request.user, rearing.transit_moves().select_related(
        "flock", "from_shed__farm", "to_shed__farm"))
    moves, _ = _doc_report_filters(request, moves, shed="to_shed")
    dated, dead, culled, by_flock = [], 0, 0, {}
    records = []

    def counted(name, died, cut):
        held = by_flock.setdefault(name, [0, 0])
        held[0] += died
        held[1] += cut

    shown = list(qs.order_by("date", "id"))
    day_context.warm_birds(shown)                     # the opening and closing birds of every row, in one query
    for r in shown:
        records.append(r)
        counted(r.flock.name, r.mortality, r.culls)
        pct = r.mortality_pct
        dated.append(((r.date, 0, r.id), [r.date.strftime("%d-%b-%Y"), r.flock.name, r.shed.farm.name, r.shed.name,
                                          r.opening_birds, r.mortality, r.culls, r.closing_birds,
                                          f"{pct}%" if pct is not None else "-"]))
        dead += r.mortality
        culled += r.culls
    for m in moves:                       # no shed's morning count applies to a bird that died on the road
        counted(m.flock.name, m.dead_in_transit, 0)
        shed = f"{m.to_shed.name} (died on the way from {m.from_shed.farm.name} / {m.from_shed.name})"
        dated.append(((m.date, 1, m.id), [m.date.strftime("%d-%b-%Y"), m.flock.name, m.to_shed.farm.name, shed,
                                          "-", m.dead_in_transit, 0, "-", "-"]))
        dead += m.dead_in_transit
    rows = [row for _, row in sorted(dated, key=lambda pair: pair[0])]
    cards = []
    if rows:
        rows.append(["Total", "", "", "", "", dead, culled, "", ""])
        cards = [("Dead", dead), ("Culled", culled)]
        base = rearing.period_loss_base(records)
        if base:
            cards.append(("Dead + culled % of birds at start",
                          f"{(Decimal(dead + culled) * 100 / base).quantize(Decimal('0.01'))}%"))
        if len(by_flock) > 1:
            cards += [(name, f"{formats.whole(d)} dead, {formats.whole(c)} culled")
                      for name, (d, c) in sorted(by_flock.items())]
    return _report(request, "layer_mortality_report", "Mortality and Culling",
                   ["Date", "Flock", "Farm", "Shed", "Opening", "Dead", "Culled", "Closing", "Dead + culled %"],
                   rows, _rearing_ctx(request), crit, cards=cards,
                   method="Dead + culled % of birds at start: all the dead and culled birds shown, over the birds "
                          "in each flock and shed before its first record in these rows, plus the birds that "
                          "arrived by the last. Each row's own % is of that day's opening birds.", by_flock=True)


def _feed_mark(difference):
    """The words under a feed figure that is past the tolerance (screen only)."""
    return {"note": f"more than {FEED_TOLERANCE_PCT.normalize():f}% {'above' if difference > 0 else 'below'}",
            "tone": "text-danger", "order": difference}


@login_required
def feed_report(request):
    qs = scope(request.user, LayerFeedConsumption.objects.select_related(
        "flock", "flock__breed", "shed", "shed__farm", "item").filter(status=WorkflowDocument.POSTED))
    qs, crit = _doc_report_filters(request, qs)
    rows, total = [], Decimal("0")
    marks = {}                                           # id(row) -> the words under a figure past the tolerance
    shown = list(qs.order_by("date", "id"))
    day_context.warm_birds(shown)                        # the birds behind every row, in one query
    standards, lines, starts = StandardsInForce(), {}, {}     # asked once each, not once for every row
    for r in shown:
        std = standards.on(r.flock.breed, r.date)
        if r.flock_id not in starts:
            starts[r.flock_id] = r.flock.age_base_date()
        weeks = None if starts[r.flock_id] is None else max((r.date - starts[r.flock_id]).days, 0) // 7
        if (id(std), weeks) not in lines:
            lines[id(std), weeks] = line_for(std, weeks)
        line = lines[id(std), weeks]
        target = line.feed_g_per_bird_day if line else None
        gpb = r.grams_per_bird
        var = variance_pct(gpb, target)
        rows.append([r.date.strftime("%d-%b-%Y"), r.flock.name, r.shed.name,
                     r.item.description or r.item.item_code, r.quantity_kg, r.birds_in_shed(),
                     gpb if gpb is not None else "-", target if target is not None else "-",
                     f"{var:+}%" if var is not None else "-"])
        if beyond_feed_tolerance(var):
            marks[id(rows[-1])] = {8: _feed_mark(var)}
        total += r.quantity_kg
    if rows:
        rows.append(["Total", "", "", "", total, "", "", "", ""])
    return _report(request, "layer_feed_report", "Feed Consumption",
                   ["Date", "Flock", "Shed", "Feed", "Kg", "Birds", "g / bird", "Standard g / bird", "Against standard"],
                   rows, _rearing_ctx(request), crit, mark=lambda r: marks.get(id(r), {}),
                   method=f"A difference of more than {FEED_TOLERANCE_PCT.normalize():f}% from the standard is pointed "
                          "out on screen only; Excel, PDF and the phone are not marked.", by_flock=True)


@login_required
def weight_report(request):
    qs = scope(request.user, LayerWeightRecord.objects.select_related("flock", "flock__breed", "shed")
               .filter(status=WorkflowDocument.POSTED))
    qs, crit = _doc_report_filters(request, qs)
    rows = []
    for r in qs.order_by("date", "id"):
        line, var = rearing.weight_vs_standard(r)
        std = standard_for(r.flock.breed, r.date)
        flag = ""
        if var is not None and std and var < -std.weight_tolerance_pct:
            flag = "Below tolerance"
        rows.append([r.date.strftime("%d-%b-%Y"), r.flock.name, r.shed.name, r.flock.age_weeks(r.date),
                     r.sample_size, r.avg_weight_g, line.body_weight_g if line and line.body_weight_g else "-",
                     f"{var:+}%" if var is not None else "-",
                     r.uniformity_pct if r.uniformity_pct is not None else "-", flag])
    return _report(request, "layer_weight_report", "Weight against Standard",
                   ["Date", "Flock", "Shed", "Age (wks)", "Sample", "Avg (g)", "Standard (g)",
                    "Against standard", "Uniformity %", "Flag"], rows, _rearing_ctx(request), crit,
                   method="Flag: 'Below tolerance' means the average weight is under the breed's standard weight "
                          "for that age by more than the weight tolerance set in the standard.", by_flock=True)


@login_required
def vaccination_due_report(request):
    flocks = scoped_flocks(request.user).filter(status=LayerFlock.ACTIVE)
    farm = parse_int(request.GET.get("farm"))
    flock = parse_int(request.GET.get("flock"))
    flocks = _on_unit(flocks, parse_int(request.GET.get("unit")))
    if farm:
        flocks = flock_svc.flocks_on_farm(flocks, farm)
    if flock:
        flocks = flocks.filter(pk=flock)
    rows = []
    for fl in flocks:
        for r in rearing.vaccinations_due(fl):
            rows.append([fl.name, fl.farm_label(), fl.age_weeks(), r["schedule"].name,
                         r["schedule"].get_route_display(), r["due_date"].strftime("%d-%b-%Y"),
                         r["status"].capitalize(), r["days_late"] or "-"])
    order = {"Overdue": 0, "Due": 1, "Upcoming": 2}
    rows.sort(key=lambda r: (order.get(r[6], 3), r[5]))
    colours = {"Overdue": "bg-danger", "Due": "bg-warning text-dark", "Upcoming": "bg-secondary"}
    cards = [(name, sum(1 for r in rows if r[6] == name)) for name in order] if rows else []
    return _report(request, "layer_vaccination_due_report", "Vaccinations Due",
                   ["Flock", "Farm", "Age (wks)", "Vaccination", "Route", "Due date", "Status", "Days late"],
                   rows, _rearing_ctx(request, show=("unit", "farm", "flock")),
                   _heading_line(_unit_words(request), f"Farm: {_picked(scoped_farms(request.user), farm)}",
                                 f"Flock: {_picked(scoped_flocks(request.user), flock)}"),
                   cards=cards, mark=lambda r: {6: {"badge": colours[r[6]]}} if r[6] in colours else {})


def _collections_in_scope(request):
    qs = scope(request.user, LayerEggCollection.objects.select_related("flock", "shed", "shed__farm", "round")
               .filter(status=WorkflowDocument.POSTED))
    return _doc_report_filters(request, qs)


@login_required
def egg_production_report(request):
    """Hen-day production by flock and day, against the standard. Rounds add up;
    the birds are counted once per day."""
    qs, crit = _collections_in_scope(request)
    keys = sorted({(c.flock_id, c.date) for c in qs}, key=lambda k: (k[1], k[0]))
    flocks = LayerFlock.objects.select_related("breed").in_bulk({k[0] for k in keys})
    rows, tot_eggs = [], 0
    laid_in_all, birds_in_all = Decimal("0"), Decimal("0")
    my_sheds = _sheds_in_view(request)               # hen-day over the same sheds as the eggs counted
    parts = egg_svc.hen_day_parts_many({k[0] for k in keys}, keys, shed_ids=my_sheds)
    fields = LayerEggCollection.GRADEABLE + LayerEggCollection.WASTAGE
    shown = {}                                       # what the report's own filters leave, per flock and day
    for row in (qs.values("flock_id", "date").order_by("flock_id", "date")
                .annotate(rounds=Count("id"), **{f"s_{f}": Sum(f) for f in fields})):
        got = {f: row[f"s_{f}"] or 0 for f in fields}
        gradeable = sum(got[f] for f in LayerEggCollection.GRADEABLE)
        wastage = sum(got[f] for f in LayerEggCollection.WASTAGE)
        shown[row["flock_id"], row["date"]] = {"rounds": row["rounds"], "gradeable": gradeable,
                                               "wastage": wastage, "total": gradeable + wastage}
    standards, lines, starts = StandardsInForce(), {}, {}   # asked once each, not once for every flock-day
    for flock_id, day in keys:
        flock = flocks[flock_id]
        counts = shown[flock_id, day]
        laid, birds = parts[flock_id, day]
        hd = egg_svc.percent(laid, birds)
        if birds:
            laid_in_all += laid
            birds_in_all += birds
        standard = standards.on(flock.breed, day)
        if flock_id not in starts:
            starts[flock_id] = flock.age_base_date()
        weeks = None if starts[flock_id] is None else max((day - starts[flock_id]).days, 0) // 7
        if (id(standard), weeks) not in lines:
            lines[id(standard), weeks] = line_for(standard, weeks)
        line = lines[id(standard), weeks]
        std = line.hen_day_pct if line else None
        var = variance_pct(hd, std)
        rows.append([day.strftime("%d-%b-%Y"), flock.name, weeks, counts["rounds"],
                     counts["total"], counts["gradeable"], counts["wastage"],
                     f"{hd}%" if hd is not None else "-", f"{std}%" if std is not None else "-",
                     f"{var:+}%" if var is not None else "-"])
        tot_eggs += counts["total"]
    cards = []
    if rows:
        rows.append(["Total", "", "", "", tot_eggs, "", "", "", "", ""])
        average = egg_svc.percent(laid_in_all, birds_in_all)
        cards = [("Eggs laid", formats.number(tot_eggs)),
                 ("Average hen-day", f"{average}%" if average is not None else "-")]
    return _report(request, "layer_egg_production_report", "Egg Production and Hen-Day",
                   ["Date", "Flock", "Age (wks)", "Rounds", "Eggs laid", "For grading", "Wasted",
                    "Hen-day", "Standard", "Against standard"], rows, _rearing_ctx(request), crit,
                   cards=cards, method="Average hen-day is all the eggs on these rows divided by the birds on "
                                       "those flock-days added together. A day with no collection is not counted.", by_flock=True)


@login_required
def egg_wastage_report(request):
    qs, crit = _collections_in_scope(request)
    classes = LayerEggCollection.WASTAGE
    rows, tot = [], {c: 0 for c in classes}
    laid = 0                                             # every collection, those without waste included
    for c in qs.order_by("date", "id"):
        laid += c.total
        if not c.wastage:
            continue
        rows.append([c.date.strftime("%d-%b-%Y"), c.flock.name, c.shed.name, c.round.name]
                    + [getattr(c, f) for f in classes] + [c.wastage, f"{c.wastage_pct}%"])
        for f in classes:
            tot[f] += getattr(c, f)
    names = [f.replace("_", " ").capitalize() for f in classes]
    cards = []
    if rows:
        wasted = sum(tot.values())
        rows.append(["Total", "", "", ""] + [tot[f] for f in classes] + [wasted, ""])
        cards = [(name, tot[f]) for name, f in zip(names, classes)] + [("Total", wasted)]
        if laid:
            cards.append(("Of all eggs laid", f"{egg_svc.percent(wasted, laid, '0.01')}%"))
    return _report(request, "layer_egg_wastage_report", "Egg Breakage and Wastage",
                   ["Date", "Flock", "Shed", "Round"] + names + ["Total", "% of laid"],
                   rows, _rearing_ctx(request), crit, cards=cards,
                   method="Of all eggs laid: the eggs wasted as a share of every egg collected within these "
                          "filters, collections with no waste included.", by_flock=True)


@login_required
def egg_grading_report(request):
    qs = scope(request.user, LayerEggGrading.objects.select_related("farm").prefetch_related("lines__grade")
               .filter(status=WorkflowDocument.POSTED))
    (d_from, d_to), farm = _asked_period(request), parse_int(request.GET.get("farm"))
    if d_from:
        qs = qs.filter(date__gte=d_from)
    if d_to:
        qs = qs.filter(date__lte=d_to)
    unit = parse_int(request.GET.get("unit"))
    if unit:
        qs = qs.filter(farm__branch_id=unit)
    if farm:
        qs = qs.filter(farm_id=farm)
    grades = list(LayerEggGrade.objects.filter(is_active=True))
    rows, tot = [], {g.pk: 0 for g in grades}
    used = wasted = 0
    for g in qs.order_by("date", "id"):
        by = {l.grade_id: l.quantity for l in g.lines.all()}
        rows.append([g.date.strftime("%d-%b-%Y"), g.grading_no, g.farm.name, g.ungraded_used]
                    + [by.get(x.pk, 0) for x in grades] + [g.wastage])
        for x in grades:
            tot[x.pk] += by.get(x.pk, 0)
        used += g.ungraded_used
        wasted += g.wastage
    cards = []
    if rows:
        rows.append(["Total", "", "", used] + [tot[x.pk] for x in grades] + [wasted])
        graded = sum(tot.values())

        def share(count, of, words):
            part = egg_svc.percent(count, of)
            return formats.number(count) + (f" ({part}% of {words})" if part is not None else "")

        cards = ([("Ungraded used", used)]
                 + [(f"Grade {x.code}", share(tot[x.pk], graded, "graded")) for x in grades]
                 + [("Wasted", share(wasted, used, "eggs used"))])
    return _report(request, "layer_egg_grading_report", "Egg Grading",
                   ["Date", "Grading", "Farm", "Ungraded used"] + [f"Grade {x.code}" for x in grades] + ["Wasted"],
                   rows, {**_place_options(request.user), "show": ("unit", "farm", "dates"), "f": request.GET},
                   _heading_line(_period(d_from, d_to), _unit_words(request),
                                 f"Farm: {_picked(scoped_farms(request.user), farm)}"), cards=cards)


@login_required
def egg_stock_report(request):
    """Egg stock by grade and store: read from the inventory, not kept by Layer."""
    farm = parse_int(request.GET.get("farm"))
    stocked = scoped_farms(request.user).filter(egg_store__isnull=False)
    unit = parse_int(request.GET.get("unit"))
    if unit:
        stocked = stocked.filter(branch_id=unit)
    # An inactive farm stays while it still has eggs.
    farms = stocked.filter(pk__in=farm_status.usable_farm_ids(farm_status.EGGS))
    chosen = stocked.filter(pk=farm).first() if farm else None
    if chosen is not None:
        data = egg_svc.stock_by_grade(chosen)
    else:
        # one row per egg store the user may see
        stores = {}
        for f in farms:
            stores.setdefault(f.egg_store_id, f)
        merged = {"labels": [], "rows": [], "totals": {}}
        for f in stores.values():
            part = egg_svc.stock_by_grade(f)
            merged["labels"] = part["labels"]
            merged["rows"] += part["rows"]
            for k, v in part["totals"].items():
                merged["totals"][k] = merged["totals"].get(k, 0) + v
        data = merged
    rows = [[r["store"].name] + [formats.plain_count(c) for c in r["cells"]] for r in data["rows"]]
    if rows:
        rows.append(["Total"] + [formats.plain_count(data["totals"].get(l, 0)) for l in data["labels"]])
    return _report(request, "layer_egg_stock_report", "Egg Stock",
                   ["Egg store"] + data["labels"], rows,
                   {**_place_options(request.user), "show": ("unit", "farm"), "f": request.GET},
                   _heading_line(_unit_words(request), f"Farm: {_picked(scoped_farms(request.user), farm)}",
                                 "Read from Inventory",
                                 "A store another unit also uses is counted whole" if unit else ""))


@login_required
def reconciliation_report(request):
    """The daily flock reconciliation: opening + moved in - dead - culled = closing,
    with the day's eggs, and a check against the posted daily records."""
    flocks = scoped_flocks(request.user)
    flock = flocks.filter(pk=parse_int(request.GET.get("flock"))).first() or flocks.filter(
        status=LayerFlock.ACTIVE).order_by("id").first()
    today = timezone.localdate()
    d_from, d_to = _asked_period(request)
    d_from, d_to = d_from or today - timedelta(days=13), d_to or today
    rows = []
    my_sheds = _sheds_in_view(request)
    if flock:
        for r in egg_svc.daily_reconciliation(flock, d_from, d_to):
            if my_sheds is not None and r["shed"].pk not in my_sheds:
                continue
            hd = f"{r['hen_day']}%" if r["hen_day"] is not None else "-"
            rows.append([r["date"].strftime("%d-%b-%Y"), r["shed"].name, r["opening"], r["in"], r["dead"],
                         r["culled"], r["closing"], r["eggs"]["total"], hd,
                         "Yes" if r["has_record"] else "No", r["check"]])
    return _report(request, "layer_reconciliation_report", "Daily Flock Reconciliation",
                   ["Date", "Shed", "Opening", "Other changes", "Dead", "Culled", "Closing", "Eggs", "Hen-day",
                    "Daily record", "Check"], rows,
                   {"flock_required": True, "flocks": scoped_flocks(request.user),
                    **_place_options(request.user), "show": ("flock", "unit", "shed", "dates"),
                    "f": {"flock": str(flock.pk) if flock else "", "from": d_from.isoformat(),
                          "to": d_to.isoformat(), "unit": request.GET.get("unit", ""),
                          "shed": request.GET.get("shed", "")}},
                   _heading_line(f"Flock: {flock.name if flock else 'none'}", _period(d_from, d_to),
                                 _unit_words(request), _shed_words(request)))


# ==========================================================================
# access and workflow settings (layer/views_settings.py)
# ==========================================================================
from layer.views_settings import (permission_template_delete, permission_template_save, summary_send,  # noqa: E402,F401
                                  workflow_settings, workflow_settings_save)


# ==========================================================================
# Phase 4: commercial - rates, sales, returns, receipts, spent hens, closure
# ==========================================================================
def _money(value):
    return formats.money(value)


MASTERS["egg_rate"] = dict(
    model=LayerEggRate, form=LayerEggRateForm, tab="layer_egg_rate_list",
    title="Egg Rate", icon="fa-indian-rupee-sign",
    headers=["Grade", "Customer", "From", "Rate per egg"],
    row=lambda o: [f"{o.grade.code} - {o.grade.name}", o.customer.name if o.customer_id else "All customers",
                   f"{o.effective_from:%d-%b-%Y}", o.rate_per_egg],
    wants_user=False, queryset=lambda u: LayerEggRate.objects.select_related("grade", "customer"),
    search=("grade__code", "grade__name", "customer__name"))
egg_rate_list, egg_rate_form, egg_rate_toggle, egg_rate_delete = _master_views("egg_rate", MASTERS["egg_rate"])


def _sale_rows(o):
    rows = [("Farm", o.farm.name), ("Egg store", o.farm.egg_store or "-"), ("Customer", o.customer.name),
            ("Sales order", o.order.order_no if o.order_id else "-"),
            ("Vehicle", o.vehicle or "-"), ("Driver", o.driver or "-")]
    if o.dispatch_id:
        rows.append(("Bills dispatch", f"{o.dispatch.dispatch_no} ({o.dispatch.date:%d-%b-%Y})"))
        rows += [line_row(f"Grade {s.grade.code} - not billed",
                          f"{grouped(s.returned)} returned to store, {grouped(s.lost)} broken or lost")
                 for s in o.shortfalls.select_related("grade")]
    rows += [line_row(f"Grade {l.grade.code} - {l.grade.name}",
                      f"{grouped(l.quantity)} eggs @ {grouped(l.rate)} = {_money(l.amount)}"
                      + (f" + tax {l.tax_percent}% {_money(l.tax_amount)}" if l.tax_percent else ""))
             for l in o.lines.select_related("grade")]
    rows += [("Total eggs", grouped(o.total_eggs)), ("Eggs before tax", _money(o.taxable_amount))]
    if o.tax_amount:
        rows.append(("Tax", _money(o.tax_amount)))
    if o.freight_amount:
        rows.append(("Freight", f"{_money(o.freight_amount)} ({o.get_freight_type_display().lower()})"))
    rows.append(("Total amount", _money(o.total_amount)))
    if o.hold_override_reason:
        rows.append(("Withdrawal override", o.hold_override_reason))
    returned = o.returns.exclude(status=WorkflowDocument.CANCELLED)
    if returned.exists():
        rows.append(("Returns", ", ".join(f"{r.return_no} ({_money(r.total_amount)})" for r in returned)))
    return rows


def _return_rows(o):
    rows = [("Against sale", f"{o.sale.sale_no} ({o.sale.date:%d-%b-%Y})"), ("Customer", o.sale.customer.name),
            ("Farm", o.sale.farm.name), ("Reason", o.reason or "-")]
    rows += [line_row(f"Grade {l.grade.code}",
                      f"{grouped(l.quantity)} eggs @ {grouped(l.rate)} = {_money(l.amount)}")
             for l in o.lines.select_related("grade")]
    if o.tax_amount:
        rows.append(("Tax credited", _money(o.tax_amount)))
    rows.append(("Credit amount", _money(o.total_amount)))
    return rows


DOCS["egg_sale"] = dict(
    model=LayerEggSale, form=LayerEggSaleForm, tab="layer_egg_sale_list", doc_type=EGG_SALE,
    title="Egg Sale", icon="fa-cart-shopping", quick_post=True, has_flock=False,
    headers=["Sale No", "Date", "Farm", "Customer", "Eggs", "Amount"],
    cells=lambda o: [o.sale_no, _date(o), o.farm.name, o.customer.name, grouped(o.total_eggs), _money(o.total_amount)],
    number="sale_no", select=("farm", "customer"), detail_rows=_sale_rows)
DOCS["egg_sale_return"] = dict(
    model=LayerEggSaleReturn, form=LayerEggSaleReturnForm, tab="layer_egg_sale_return_list",
    doc_type=EGG_SALE_RETURN, title="Egg Sale Return", icon="fa-rotate-left", quick_post=True, has_flock=False,
    headers=["Return No", "Date", "Sale", "Customer", "Credit amount"],
    cells=lambda o: [o.return_no, _date(o), o.sale.sale_no, o.sale.customer.name, _money(o.total_amount)],
    number="return_no", select=("sale", "sale__customer", "sale__farm"), detail_rows=_return_rows)
DOCS["customer_receipt"] = dict(
    model=LayerCustomerReceipt, form=LayerCustomerReceiptForm, tab="layer_customer_receipt_list",
    doc_type=CUSTOMER_RECEIPT, title="Customer Receipt", icon="fa-hand-holding-dollar", quick_post=True,
    has_flock=False,
    headers=["Receipt No", "Date", "Farm", "Customer", "Mode", "Amount"],
    cells=lambda o: [o.receipt_no, _date(o), o.farm.name, o.customer.name, o.mode, _money(o.amount)],
    number="receipt_no", select=("farm", "customer", "account"),
    detail_rows=lambda o: [("Farm", o.farm.name), ("Customer", o.customer.name), ("Amount", _money(o.amount)),
                           ("Mode", o.mode), ("Received into", o.account), ("Reference", o.reference or "-")])
DOCS["bird_sale"] = dict(
    model=LayerBirdSale, form=LayerBirdSaleForm, tab="layer_bird_sale_list", doc_type=BIRD_SALE,
    title="Spent Hen Sale", icon="fa-drumstick-bite", quick_post=True,
    headers=["Sale No", "Date", "Flock", "Shed", "Customer", "Birds", "Amount"],
    cells=lambda o: [o.sale_no, _date(o), o.flock.name, o.shed.name, o.customer.name, grouped(o.birds),
                     _money(o.total_amount)],
    number="sale_no", select=("flock", "shed", "customer"),
    detail_rows=lambda o: [
        ("Flock", f"{o.flock.name} ({o.flock.breed.name})"), ("Shed", f"{o.shed.farm.name} / {o.shed.name}"),
        ("Customer", o.customer.name), ("Birds sold", grouped(o.birds)),
        ("Live weight (kg)", o.weight_kg if o.weight_kg is not None else "-"),
        ("Rate", f"{grouped(o.rate)} {o.get_rate_basis_display().lower()}"), ("Birds at the rate", _money(o.amount)),
        ("Tax", f"{_money(o.tax_amount)} ({o.tax_percent}%)" if o.tax_percent else "-"),
        ("Freight", f"{_money(o.freight_amount)} ({o.get_freight_type_display().lower()})" if o.freight_amount else "-"),
        ("Total amount", _money(o.total_amount)), ("Vehicle", o.vehicle or "-")])
DOCS["flock_closure"] = dict(
    model=LayerFlockClosure, form=LayerFlockClosureForm, tab="layer_flock_closure_list", doc_type=FLOCK_CLOSURE,
    title="Flock Closure", icon="fa-flag-checkered", quick_post=True,
    headers=["Closure No", "Date", "Flock", "Reason"],
    cells=lambda o: [o.closure_no, _date(o), o.flock.name, o.get_reason_display()],
    number="closure_no", select=("flock",),
    detail_rows=lambda o: [("Flock", f"{o.flock.name} ({o.flock.breed.name})"),
                           ("Reason", o.get_reason_display()), ("Birds housed", grouped(o.flock.birds_housed()))])

(egg_sale_list, egg_sale_form, egg_sale_detail, egg_sale_action, egg_sale_delete
 ) = _doc_views("egg_sale", DOCS["egg_sale"])
(egg_sale_return_list, egg_sale_return_form, egg_sale_return_detail, egg_sale_return_action,
 egg_sale_return_delete) = _doc_views("egg_sale_return", DOCS["egg_sale_return"])
(customer_receipt_list, customer_receipt_form, customer_receipt_detail, customer_receipt_action,
 customer_receipt_delete) = _doc_views("customer_receipt", DOCS["customer_receipt"])
(bird_sale_list, bird_sale_form, bird_sale_detail, bird_sale_action, bird_sale_delete
 ) = _doc_views("bird_sale", DOCS["bird_sale"])
(flock_closure_list, flock_closure_form, flock_closure_detail, flock_closure_action,
 flock_closure_delete) = _doc_views("flock_closure", DOCS["flock_closure"])


def _posted(model, user):
    return scope(user, model.objects.filter(status=WorkflowDocument.POSTED))


@login_required
def sales_report(request):
    """Every posted sale and return, one line each, with the net."""
    d_from, d_to = _asked_period(request)
    farm, customer = parse_int(request.GET.get("farm")), parse_int(request.GET.get("customer"))
    eggs = _posted(LayerEggSale, request.user).select_related("farm", "customer")
    returns = _posted(LayerEggSaleReturn, request.user).select_related("sale__farm", "sale__customer")
    birds = _posted(LayerBirdSale, request.user).select_related("shed__farm", "customer")
    if d_from:
        eggs, returns, birds = (q.filter(date__gte=d_from) for q in (eggs, returns, birds))
    if d_to:
        eggs, returns, birds = (q.filter(date__lte=d_to) for q in (eggs, returns, birds))
    unit = parse_int(request.GET.get("unit"))
    if unit:
        eggs, returns, birds = (eggs.filter(farm__branch_id=unit), returns.filter(sale__farm__branch_id=unit),
                                birds.filter(shed__farm__branch_id=unit))
    if farm:
        eggs, returns, birds = (eggs.filter(farm_id=farm), returns.filter(sale__farm_id=farm),
                                birds.filter(shed__farm_id=farm))
    if customer:
        eggs, returns, birds = (eggs.filter(customer_id=customer), returns.filter(sale__customer_id=customer),
                                birds.filter(customer_id=customer))
    lines = ([(o.date, o.sale_no, "Eggs", o.farm.name, o.customer.name, o.total_eggs, o.total_amount) for o in eggs]
             + [(o.date, o.sale_no, "Spent hens", o.shed.farm.name, o.customer.name, o.birds, o.total_amount) for o in birds]
             + [(o.date, o.return_no, "Egg return", o.sale.farm.name, o.sale.customer.name,
                 -sum(l.quantity for l in o.lines.all()), -o.total_amount) for o in returns])
    lines.sort(key=lambda r: (r[0], r[1]))
    rows = [[d.strftime("%d-%b-%Y"), no, kind, farm_name, cust, grouped(qty), _money(amt)]
            for d, no, kind, farm_name, cust, qty, amt in lines]
    cards = []
    if lines:
        net = _money(sum(r[6] for r in lines))
        sold = lambda kind: sum(r[5] for r in lines if r[2] == kind)
        cards = [("Eggs sold", grouped(sold("Eggs"))), ("Eggs returned", grouped(-sold("Egg return"))),
                 ("Spent hens sold", grouped(sold("Spent hens"))), ("Net amount", net)]
        rows.append(["Net", "", "", "", "", "", net])
    from sales.models import Customer
    return _report(request, "layer_sales_report", "Layer Sales Register",
                   ["Date", "Document", "Type", "Farm", "Customer", "Quantity", "Amount"], rows,
                   {**_place_options(request.user), "customers": Customer.objects.order_by("name"),
                    "show": ("unit", "farm", "customer", "dates"), "f": request.GET},
                   _heading_line(_period(d_from, d_to), _unit_words(request),
                                 f"Farm: {_picked(scoped_farms(request.user), farm)}",
                                 f"Customer: {_picked(Customer.objects.all(), customer)}"),
                   cards=cards)


def customer_balances(user, upto=None):
    """What each customer owes on Layer sales: sales + spent hens - returns - receipts.
    Only posted documents count. Returns {customer: dict}, scoped to the user's branches."""
    def keep(qs):
        return qs.filter(date__lte=upto) if upto else qs

    out = {}

    def add(customer, key, amount):
        row = out.setdefault(customer.pk, {"customer": customer, "eggs": Decimal("0"), "birds": Decimal("0"),
                                           "returns": Decimal("0"), "receipts": Decimal("0")})
        row[key] += Decimal(amount or 0)

    for o in keep(_posted(LayerEggSale, user).select_related("customer")):
        add(o.customer, "eggs", o.total_amount)
    for o in keep(_posted(LayerBirdSale, user).select_related("customer")):
        add(o.customer, "birds", o.total_amount)
    for o in keep(_posted(LayerEggSaleReturn, user).select_related("sale__customer")):
        add(o.sale.customer, "returns", o.total_amount)
    for o in keep(_posted(LayerCustomerReceipt, user).select_related("customer")):
        add(o.customer, "receipts", o.amount)
    for row in out.values():
        row["balance"] = row["eggs"] + row["birds"] - row["returns"] - row["receipts"]
    return sorted(out.values(), key=lambda r: r["customer"].name)


@login_required
def customer_outstanding_report(request):
    upto = parse_day(request.GET.get("as_of"))
    balances = customer_balances(request.user, upto=upto)
    rows = [[b["customer"].name, _money(b["eggs"]), _money(b["birds"]), _money(b["returns"]),
             _money(b["receipts"]), _money(b["balance"])] for b in balances]
    if rows:
        tot = lambda k: sum((b[k] for b in balances), Decimal("0"))
        rows.append(["Total", _money(tot("eggs")), _money(tot("birds")), _money(tot("returns")),
                     _money(tot("receipts")), _money(tot("balance"))])
    return _report(request, "layer_customer_outstanding_report", "Layer Customer Outstanding",
                   ["Customer", "Egg sales", "Spent hen sales", "Egg returns", "Receipts", "Outstanding"], rows,
                   {"show": ("as_of",), "as_of": upto.isoformat() if upto else "", "f": request.GET},
                   _heading_line(f"As of: {upto or timezone.localdate():%d-%b-%Y}",
                                 "Layer sales only - the shared Customer screens do not include them."))



# ==========================================================================
# Phase 5: costing
# ==========================================================================
def _ledger_posting_on():
    return LayerPostingSettings.get_solo().enabled


def _expense_category_notes():
    """The expense account matters only while ledger posting is on (it is off unless an administrator turns it
    on), so say so, and when it is on name the categories that would stop an expense from posting."""
    if not _ledger_posting_on():
        return [{"text": "The expense account is needed only when ledger posting is on. It is off now, so a "
                         "category without one works as usual.", "problem": False}]
    missing = list(LayerExpenseCategory.objects.filter(is_active=True, ledger_account__isnull=True)
                   .values_list("name", flat=True))
    if not missing:
        return []
    return [{"text": "Ledger posting is on, and these categories have no expense account, so a flock expense in "
                     "them cannot be posted: " + ", ".join(missing) + ".", "problem": True}]


def _expense_category_marks():
    return {"- (not set)": "danger" if _ledger_posting_on() else "secondary"}


MASTERS["expense_category"] = dict(
    model=LayerExpenseCategory, form=LayerExpenseCategoryForm, tab="layer_expense_category_list",
    title="Expense Category", icon="fa-tags", headers=["Category", "Expense account"],
    row=lambda o: [o.name, str(o.ledger_account) if o.ledger_account_id else "- (not set)"],
    wants_user=False, queryset=lambda u: LayerExpenseCategory.objects.select_related("ledger_account"), search=("name",),
    notes=lambda u: _expense_category_notes(), marks=lambda: _expense_category_marks())
(expense_category_list, expense_category_form, expense_category_toggle,
 expense_category_delete) = _master_views("expense_category", MASTERS["expense_category"])

DOCS["flock_expense"] = dict(
    model=LayerFlockExpense, form=LayerFlockExpenseForm, tab="layer_flock_expense_list", doc_type=FLOCK_EXPENSE,
    title="Flock Expense", icon="fa-receipt", quick_post=True,
    headers=["Expense No", "Date", "Flock", "Category", "Paid to", "Amount"],
    cells=lambda o: [o.expense_no, _date(o), o.flock.name, o.category.name, o.payee or "-", _money(o.amount)],
    number="expense_no", select=("flock", "category"),
    detail_rows=lambda o: [("Flock", f"{o.flock.name} ({o.flock.breed.name})"), ("Category", o.category.name),
                           ("Amount", _money(o.amount)), ("Paid to / bill reference", o.payee or "-")])
(flock_expense_list, flock_expense_form, flock_expense_detail, flock_expense_action,
 flock_expense_delete) = _doc_views("flock_expense", DOCS["flock_expense"])


def _pct_or_dash(value, places="0.01"):
    return "-" if value is None else grouped(value)


@login_required
def flock_cost_ledger_report(request):
    flocks = scoped_flocks(request.user)
    flock = flocks.filter(pk=parse_int(request.GET.get("flock"))).first() if parse_int(request.GET.get("flock")) else None
    d_from, d_to = _asked_period(request)
    rows = []
    if flock:
        running = Decimal("0")
        for e in costing.cost_entries(flock, start=d_from, end=d_to):
            running += e["amount"]
            rows.append([e["date"].strftime("%d-%b-%Y"), e["kind"], e["doc"], e["label"],
                         _money(e["amount"]), _money(running)])
        if rows:
            rows.append(["Total", "", "", "", _money(running), ""])
    return _report(request, "layer_flock_cost_ledger_report", "Flock Cost Ledger",
                   ["Date", "Cost", "Document", "Detail", "Amount", "Running total"], rows,
                   {"flock_required": True, "flocks": flocks, "show": ("flock", "dates"),
                    "f": {"flock": str(flock.pk) if flock else "",
                          "from": d_from.isoformat() if d_from else "", "to": d_to.isoformat() if d_to else ""}},
                   _heading_line(f"Flock: {flock.name}" if flock else "Choose a flock", _period(d_from, d_to)))


@login_required
def flock_profit_report(request):
    qs = scoped_flocks(request.user)
    farm, status = parse_int(request.GET.get("farm")), request.GET.get("status", "")
    d_to = parse_day(request.GET.get("as_of"))
    qs = _on_unit(qs, parse_int(request.GET.get("unit")))
    if farm:
        qs = flock_svc.flocks_on_farm(qs, farm)
    if status in dict(LayerFlock.STATUSES):
        qs = qs.filter(status=status)
    rows, tot = [], {k: Decimal("0") for k in ("chicks", "feed", "med", "other", "cost", "rev", "profit")}
    for f in qs.order_by("name"):
        r = costing.summary(f, end=d_to)
        k = r["by_kind"]
        rows.append([f.name, f.farm_label(), grouped(r['housed']), _money(k["Chicks"]), _money(k["Feed"]),
                     _money(k["Medicine"]), _money(k["Other"]), _money(r["cost"]), grouped(r['laid']),
                     _pct_or_dash(r["cost_per_egg"]), _pct_or_dash(r["cost_per_dozen"]), _money(r["revenue"]),
                     _money(r["profit"]), _pct_or_dash(r["profit_per_bird"]),
                     "-" if r["stock_value"] is None else _money(r["stock_value"]),
                     "-" if r["profit_with_stock"] is None else _money(r["profit_with_stock"])])
        for key, val in (("chicks", k["Chicks"]), ("feed", k["Feed"]), ("med", k["Medicine"]),
                         ("other", k["Other"]), ("cost", r["cost"]), ("rev", r["revenue"]),
                         ("profit", r["profit"])):
            tot[key] += val
    if rows:
        rows.append(["Total", "", "", _money(tot["chicks"]), _money(tot["feed"]), _money(tot["med"]),
                     _money(tot["other"]), _money(tot["cost"]), "", "", "", _money(tot["rev"]),
                     _money(tot["profit"]), "", "", ""])
    return _report(request, "layer_flock_profit_report", "Flock Cost & Profitability",
                   ["Flock", "Farm", "Birds housed", "Chicks", "Feed", "Medicine", "Other", "Total cost",
                    "Eggs laid", "Cost / egg", "Cost / dozen", "Revenue", "Profit", "Profit / bird",
                    "Unsold egg stock", "Profit incl. stock"], rows,
                   {**_place_options(request.user), "statuses": LayerFlock.STATUSES,
                    "show": ("unit", "farm", "status", "as_of"), "as_of": d_to.isoformat() if d_to else "",
                    "f": request.GET},
                   _heading_line(f"As of: {d_to or timezone.localdate():%d-%b-%Y}", _unit_words(request),
                                 f"Farm: {_picked(scoped_farms(request.user), farm)}",
                                 f"Status: {dict(LayerFlock.STATUSES).get(status, 'All')}"),
                   method="Egg revenue is each farm's sale (net of returns) shared between the flocks by the eggs "
                          "they had collected on that farm - an allocation, not a measurement. Profit is realised "
                          "profit; the last two columns add those farms' unsold eggs at book value, shared the same "
                          "way. Live birds are not valued and packing material is not charged to a flock. The Unit "
                          "and Farm filters only choose which flocks are listed: each flock's figures stay whole.")


@login_required
def weekly_cost_report(request):
    flocks = scoped_flocks(request.user)
    flock = flocks.filter(pk=parse_int(request.GET.get("flock"))).first() if parse_int(request.GET.get("flock")) else None
    rows = []
    if flock:
        for w in costing.weekly(flock):
            rows.append([w["start"].strftime("%d-%b-%Y"), grouped(w['eggs']), w["feed_kg"], _money(w["cost"]),
                         _pct_or_dash(w["per_egg"]), _pct_or_dash(w["feed_per_egg_g"])])
    return _report(request, "layer_weekly_cost_report", "Weekly Cost per Egg",
                   ["Week from (Mon)", "Eggs laid", "Feed (kg)", "Operating cost", "Cost / egg", "Feed g / egg"],
                   rows, {"flock_required": True, "flocks": flocks, "show": ("flock",),
                          "f": {"flock": str(flock.pk) if flock else ""}},
                   f"Flock: {flock.name}" if flock else "Choose a flock",
                   method="Operating cost is feed, medicine and other expenses. The chicks are a one-off cost "
                          "and are left out.")



# ==========================================================================
# Phase 7: movements and counts
# ==========================================================================
def _flock_facts(user):
    """What the bird transfer page needs to warn, before saving, that two flocks differ."""
    return {str(f.pk): {"name": f.name, "breed": f.breed.name, "weeks": f.age_weeks()}
            for f in scoped_flocks(user).select_related("breed")}


def _mixing_confirms(user):
    """The question a phone puts before saving a move into another flock: the same warning as the web's,
    sent as data so that its wording, and what it says about each flock, need no app build."""
    about = {pk: f"{f['name']}: {f['breed']}, " + ("age not known" if f["weeks"] is None
                                                   else f"{f['weeks']} weeks old")
             for pk, f in _flock_facts(user).items()}
    return [{"when": "to_flock", "unless_same_as": "flock", "title": "Mix two flocks?",
             "describe": [{"label": "From", "field": "flock", "values": about},
                          {"label": "Into", "field": "to_flock", "values": about}],
             "message": "The birds' cost and any medication hold go with them. The receiving flock's breed, "
                        "age and production standard will apply to them."}]


DOCS["bird_transfer"] = dict(
    model=LayerBirdTransfer, form=LayerBirdTransferForm, tab="layer_bird_transfer_list", doc_type=BIRD_TRANSFER,
    title="Bird Transfer", icon="fa-right-left", quick_post=True,
    headers=["Transfer No", "Date", "Flock", "From", "To", "Birds"],
    # between farms each end is named with its farm
    cells=lambda o: [o.transfer_no, _date(o), f"{o.flock.name} into {o.to_flock.name}" if o.mixing else o.flock.name,
                     str(o.from_shed) if o.crossing else o.from_shed.name,
                     str(o.to_shed) if o.crossing else o.to_shed.name, grouped(o.quantity)],
    number="transfer_no", select=("flock", "to_flock", "from_shed__farm", "to_shed__farm"),
    context=lambda request: {"flock_facts": _flock_facts(request.user)},
    confirms=_mixing_confirms,
    detail_rows=lambda o: ([("Flock", f"{o.flock.name} ({o.flock.breed.name})")]
                           + ([("Into flock", f"{o.to_flock.name} ({o.to_flock.breed.name})"),
                               ("Mixing", " ".join(o.mixing_warnings()))] if o.mixing else [])
                           + [("From shed", o.from_shed),
                            ("To shed", o.to_shed), ("Birds moved", grouped(o.quantity)), ("Vehicle", o.vehicle or "-")]
                           + ([("Died on the way", grouped(o.dead_in_transit)), ("Arrived", grouped(o.arrived))]
                              if o.crossing else [])
                           + [("Reason", o.reason or "-"),
                              ((f"{o.to_flock.name} now in {o.to_shed.name}" if o.mixing
                                else "Now in " + o.to_shed.name),
                               grouped(o._count(o.to_shed, flock_id=o.destination_flock.pk)))]))
DOCS["egg_transfer"] = dict(
    model=LayerEggTransfer, form=LayerEggTransferForm, tab="layer_egg_transfer_list", doc_type=EGG_TRANSFER,
    title="Egg Transfer", icon="fa-truck-fast", quick_post=True, has_flock=False,
    headers=["Transfer No", "Date", "From farm", "To farm", "Eggs"],
    cells=lambda o: [o.transfer_no, _date(o), o.from_farm.name, o.to_farm.name, grouped(o.total_eggs)],
    number="transfer_no", select=("from_farm", "to_farm"),
    detail_rows=lambda o: ([("From", f"{o.from_farm.name} ({o.from_farm.egg_store or 'no egg store'})"),
                            ("To", f"{o.to_farm.name} ({o.to_farm.egg_store or 'no egg store'})"),
                            ("Vehicle", o.vehicle or "-")]
                           + [line_row(f"Grade {l.grade.code} - {l.grade.name}", f"{grouped(l.quantity)} eggs")
                              for l in o.lines.select_related("grade")]
                           + [line_row("Ungraded", f"{grouped(o.ungraded_qty)} eggs"),
                              ("Total eggs", grouped(o.total_eggs))]))
DOCS["stock_verification"] = dict(
    model=LayerStockVerification, form=LayerStockVerificationForm, tab="layer_stock_verification_list",
    doc_type=STOCK_VERIFICATION, title="Stock Verification", icon="fa-clipboard-check", quick_post=True,
    has_flock=False,
    headers=["Verification No", "Date", "Farm", "Items counted", "Net difference"],
    cells=lambda o: [o.verification_no, _date(o), o.farm.name, o.lines.count(), f"{formats.signed(o.difference_total)}"],
    number="verification_no", select=("farm",),
    detail_rows=lambda o: ([("Farm", o.farm.name), ("Egg store", o.farm.egg_store or "-"),
                            ("Feed store", o.farm.feed_store or "-")]
                           + [line_row(l.item.description or l.item.item_code,
                                       f"counted {grouped(l.counted_qty)} - books {grouped(l.book_qty)} = "
                                       f"{formats.signed(l.difference)}")
                              for l in o.lines.select_related("item")]))

(bird_transfer_list, bird_transfer_form, bird_transfer_detail, bird_transfer_action, bird_transfer_delete
 ) = _doc_views("bird_transfer", DOCS["bird_transfer"])
(egg_transfer_list, egg_transfer_form, egg_transfer_detail, egg_transfer_action, egg_transfer_delete
 ) = _doc_views("egg_transfer", DOCS["egg_transfer"])
(stock_verification_list, stock_verification_form, stock_verification_detail, stock_verification_action,
 stock_verification_delete) = _doc_views("stock_verification", DOCS["stock_verification"])



# ==========================================================================
# Phase 7: sales orders and the delivery challan
# ==========================================================================
DOCS["sales_order"] = dict(
    model=LayerSalesOrder, form=LayerSalesOrderForm, tab="layer_sales_order_list", doc_type=SALES_ORDER,
    title="Sales Order", icon="fa-clipboard-list", quick_post=True, has_flock=False,
    headers=["Order No", "Date", "Farm", "Customer", "Eggs", "Value", "Deliver by"],
    cells=lambda o: [o.order_no, _date(o), o.farm.name, o.customer.name, grouped(o.total_eggs), _money(o.total_amount),
                     f"{o.delivery_date:%d-%b-%Y}" if o.delivery_date else "-"],
    number="order_no", select=("farm", "customer"),
    detail_rows=lambda o: [("Farm", o.farm.name), ("Customer", o.customer.name),
                           ("Deliver by", f"{o.delivery_date:%d-%b-%Y}" if o.delivery_date else "-"),
                           ("Total eggs", grouped(o.total_eggs)), ("Value before tax", _money(o.total_amount))],
    summary_lines=lambda o: [(f"Grade {l.grade.code} - {l.grade.name}", f"{grouped(l.quantity)} eggs @ {grouped(l.rate)}")
                             for l in o.lines.select_related("grade")])
(sales_order_list, sales_order_form, sales_order_detail, sales_order_action, sales_order_delete
 ) = _doc_views("sales_order", DOCS["sales_order"])


def _dispatch_bill(o):
    bill = o.bill
    if bill is not None:
        return f"{bill.sale_no} ({bill.get_status_display().lower()})"
    return "Not billed" if o.status == WorkflowDocument.POSTED else "-"


def _dispatch_rows(o):
    rows = [("Farm", o.farm.name), ("Customer", o.customer.name),
            ("Sales order", o.order.order_no if o.order_id else "-"),
            ("Vehicle", o.vehicle or "-"), ("Driver", o.driver or "-")]
    rows += [line_row(f"Grade {l.grade.code} - {l.grade.name}", f"{grouped(l.quantity)} eggs")
             for l in o.lines.select_related("grade")]
    rows += [("Total eggs", grouped(o.total_eggs)), ("Bill", _dispatch_bill(o))]
    if o.hold_override_reason:
        rows.append(("Withdrawal override", o.hold_override_reason))
    return rows


DOCS["egg_dispatch"] = dict(
    model=LayerEggDispatch, form=LayerEggDispatchForm, tab="layer_egg_dispatch_list", doc_type=EGG_DISPATCH,
    title="Egg Dispatch", icon="fa-truck-fast", quick_post=True, has_flock=False,
    headers=["Dispatch No", "Date", "Farm", "Customer", "Eggs", "Vehicle", "Bill"],
    cells=lambda o: [o.dispatch_no, _date(o), o.farm.name, o.customer.name, grouped(o.total_eggs), o.vehicle or "-",
                     _dispatch_bill(o)],
    number="dispatch_no", select=("farm", "customer", "order"), detail_rows=_dispatch_rows)
(egg_dispatch_list, egg_dispatch_form, egg_dispatch_detail, egg_dispatch_action, egg_dispatch_delete
 ) = _doc_views("egg_dispatch", DOCS["egg_dispatch"])


@login_required
def egg_dispatch_challan(request, pk):
    """The paper that travels with the eggs: what went, to whom, in which vehicle. No prices."""
    from account.models import CompanyProfile
    dispatch = get_object_or_404(
        scope(request.user, LayerEggDispatch.objects.select_related("farm", "customer", "order")), pk=pk)
    if dispatch.status != WorkflowDocument.POSTED:
        messages.error(request, "A delivery challan is printed for a posted dispatch.")
        return redirect("layer_egg_dispatch_detail", pk=dispatch.pk)
    return page(request, "layer_egg_dispatch_challan.html", "layer_egg_dispatch_list", {
        "dispatch": dispatch, "lines": dispatch.lines.select_related("grade"),
        "company": CompanyProfile.get_solo()})


@login_required
def egg_sale_challan(request, pk):
    """A printable delivery challan for a posted egg sale: what went, to whom, in which vehicle.
    It carries no prices. The sale itself issued the eggs, so the challan moves nothing."""
    from account.models import CompanyProfile
    sale = get_object_or_404(scope(request.user, LayerEggSale.objects.select_related("farm", "customer", "order")),
                             pk=pk)
    if sale.dispatch_id:
        messages.info(request, "These eggs went out on a dispatch; its delivery challan is the one to print.")
        return redirect("layer_egg_dispatch_challan", pk=sale.dispatch_id)
    if sale.status != WorkflowDocument.POSTED:
        messages.error(request, "A delivery challan is printed for a posted sale.")
        return redirect("layer_egg_sale_detail", pk=sale.pk)
    return page(request, "layer_egg_sale_challan.html", "layer_egg_sale_list", {
        "sale": sale, "lines": sale.lines.select_related("grade"), "company": CompanyProfile.get_solo()})



MASTERS["flock_budget"] = dict(
    model=LayerFlockBudget, form=LayerFlockBudgetForm, tab="layer_flock_budget_list",
    title="Flock Budget", icon="fa-bullseye",
    headers=["Flock", "Total cost", "Chicks", "Feed", "Medicine", "Other", "Eggs expected", "Revenue expected"],
    row=lambda o: [o.flock.name, _money(o.cost), _money(o.chicks), _money(o.feed), _money(o.medicine),
                   _money(o.other), grouped(o.eggs), _money(o.revenue)],
    wants_user=True,
    queryset=lambda u: scope(u, LayerFlockBudget.objects.select_related("flock", "flock__farm")),
    change_queryset=lambda u: scope(u, LayerFlockBudget.objects.all(), change=True),
    search=("flock__name", "flock__farm__name"))
(flock_budget_list, flock_budget_form, flock_budget_toggle, flock_budget_delete
 ) = _master_views("flock_budget", MASTERS["flock_budget"])


@login_required
def budget_report(request):
    """Budget against actual. Without a flock: one line per budgeted flock. With one: every line
    of its budget with the variance (actual less budget; for costs, positive is an overspend)."""
    flocks = scoped_flocks(request.user)
    flock = flocks.filter(pk=parse_int(request.GET.get("flock"))).first() if parse_int(request.GET.get("flock")) else None
    marks = {}                                           # id(row) -> the words beside its over / under figure

    def beside(difference, is_cost):
        """Said as it stands. Only spending past the budget is a warning: eggs and money still to come are
        not, while the flock is running."""
        if difference == 0:
            return {"note": "on budget", "tone": "text-muted", "order": difference}
        if is_cost:
            note, tone = ("over budget", "text-danger") if difference > 0 else ("under budget", "text-muted")
        else:
            note, tone = ("above budget", "text-success") if difference > 0 else ("below budget", "text-muted")
        return {"note": note, "tone": tone, "order": difference}

    if flock is not None:
        data = costing.budget_rows(flock)
        rows = []
        for r in (data or []):
            money = r["label"] != "Eggs laid"
            fmt = _money if money else (lambda x: grouped(int(x)))
            rows.append([r["label"], fmt(r["budget"]), fmt(r["actual"]), fmt(r["variance"]),
                         "-" if r["used_pct"] is None else f"{r['used_pct']}%"])
            marks[id(rows[-1])] = {3: beside(r["variance"], r["label"] not in ("Eggs laid", "Revenue", "Profit"))}
        headers = ["Line", "Budget", "Actual", "Variance (actual - budget)", "Budget used"]
        note = f"Flock: {flock.name}" + ("" if data else " - no active budget set for this flock.")
    else:
        rows = []
        listed_flocks = _on_unit(flocks, parse_int(request.GET.get("unit")))
        for b in LayerFlockBudget.objects.filter(is_active=True, flock__in=listed_flocks).select_related("flock"):
            r = costing.summary(b.flock)
            rows.append([b.flock.name, _money(b.cost), _money(r["cost"]), _money(r["cost"] - b.cost),
                         grouped(b.eggs), grouped(r['laid']), _money(b.revenue), _money(r["revenue"])])
            marks[id(rows[-1])] = {3: beside(r["cost"] - b.cost, True)}
        headers = ["Flock", "Budget cost", "Actual cost", "Over / (under)", "Eggs expected", "Eggs laid",
                   "Revenue expected", "Actual revenue"]
        note = "Choose a flock for every line of its budget."
    return _report(request, "layer_budget_report", "Budget vs Actual", headers, rows,
                   {"flocks": flocks, "units": _unit_options(request.user), "show": ("unit", "flock"),
                    "f": {"flock": str(flock.pk) if flock else "", "unit": request.GET.get("unit", "")}},
                   _heading_line("" if flock else _unit_words(request), note),
                   mark=lambda r: marks.get(id(r), {}))



# ==========================================================================
# Phase 7: feed schedule, equipment, feed plan vs actual
# ==========================================================================
MASTERS["feed_schedule"] = dict(
    model=LayerFeedSchedule, form=LayerFeedScheduleForm, tab="layer_feed_schedule_list",
    title="Feed Schedule", icon="fa-seedling",
    headers=["Name", "Breed", "Age (weeks)", "Feed", "g / bird / day", "Protein %", "Energy kcal/kg"],
    row=lambda o: [o.name, o.breed.name if o.breed_id else "All breeds", f"{o.from_week} - {o.to_week}",
                   o.item.description or o.item.item_code, o.grams_per_bird_day,
                   o.protein_pct if o.protein_pct is not None else "-", o.energy_kcal or "-"],
    wants_user=False, queryset=lambda u: LayerFeedSchedule.objects.select_related("breed", "item"),
    search=("name", "breed__name", "item__description"),
    notes=lambda u: schedule_check.feed_schedule_notes(
        LayerFeedSchedule.objects.filter(is_active=True).select_related("breed")))
(feed_schedule_list, feed_schedule_form, feed_schedule_toggle, feed_schedule_delete
 ) = _master_views("feed_schedule", MASTERS["feed_schedule"])

MASTERS["equipment"] = dict(
    model=LayerEquipment, form=LayerEquipmentForm, tab="layer_equipment_list",
    title="Equipment", icon="fa-screwdriver-wrench",
    headers=["Equipment", "Type", "Farm", "Shed", "Serial no", "Installed", "Condition"],
    row=lambda o: [o.name, o.get_equipment_type_display(), o.farm.name, o.shed.name if o.shed_id else "-",
                   o.serial_no or "-", f"{o.installed_on:%d-%b-%Y}" if o.installed_on else "-",
                   o.get_status_display()],
    wants_user=True,
    queryset=lambda u: scope(u, LayerEquipment.objects.select_related("farm", "shed")),
    search=("name", "serial_no", "farm__name", "shed__name"), cards=_equipment_cards,
    marks={"Needs repair": "danger"})
equipment_list, equipment_form, equipment_toggle, equipment_delete = _master_views("equipment", MASTERS["equipment"])


@login_required
def feed_plan_report(request):
    flocks = scoped_flocks(request.user)
    flock = flocks.filter(pk=parse_int(request.GET.get("flock"))).first() if parse_int(request.GET.get("flock")) else None
    rows, marks = [], {}
    if flock:
        for r in feedplan.plan_vs_actual(flock):
            rows.append([r["week"], r["planned_item"] or "no schedule", r["planned_g"] if r["planned_g"] is not None else "-",
                         r["fed_items"] + (" (differs from plan)" if r["item_differs"] else ""),
                         r["actual_g"] if r["actual_g"] is not None else "-", r["kg"],
                         "-" if r["variance_pct"] is None else f"{r['variance_pct']:+}%"])
            if beyond_feed_tolerance(r["variance_pct"]):
                marks[id(rows[-1])] = {6: _feed_mark(r["variance_pct"])}
    return _report(request, "layer_feed_plan_report", "Feed Plan vs Actual",
                   ["Age (weeks)", "Planned feed", "Planned g/bird/day", "Fed", "Actual g/bird/day", "Kg fed",
                    "Against plan"], rows,
                   {"flock_required": True, "flocks": flocks, "show": ("flock",), "f": {"flock": str(flock.pk) if flock else ""}},
                   f"Flock: {flock.name}" if flock else "Choose a flock", mark=lambda r: marks.get(id(r), {}))
