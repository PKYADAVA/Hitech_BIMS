"""Forms for the Layer module.

Server-side validation is the source of truth; the page scripts only make the
dependent dropdowns pleasant. Querysets are narrowed to the user's Layer branch
access so a scoped user cannot choose, or post to, a farm outside it.
"""
from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Q

from layer.models import (LayerBranch, LayerBreed, LayerChickReceipt, LayerCollectionRound,
                          LayerDailyRecord, LayerEggCollection, LayerEggGrade, LayerEggGrading,
                          LayerEggGradingLine, LayerEggInspection, LayerEggPacking, LayerFarm,
                          LayerFeedConsumption, LayerFlock, LayerHealthEvent, LayerPackUnit,
                          LayerPlacement, LayerProductionStandard, LayerShed, LayerShedSensor,
                          LayerVaccinationSchedule, LayerWeightRecord, WorkflowDocument)
from layer.models import LayerExpenseCategory, LayerFlockExpense, LayerSalesOrder, LayerSalesOrderLine
from layer.models import LayerEggDispatch, LayerEggDispatchLine, LayerEggSaleShortfall
from layer.models import LayerFlockBudget, LayerEquipment, LayerFeedSchedule
from layer.models import (LayerBirdTransfer, LayerEggTransfer, LayerEggTransferLine,
                          LayerStockVerification, LayerStockVerificationLine)
from layer.models import (LayerBirdSale, LayerCustomerReceipt, LayerEggRate, LayerEggSale,
                          LayerEggSaleLine, LayerEggSaleReturn, LayerEggSaleReturnLine, LayerFlockClosure)
from layer.models import LayerFarmDocument, LayerFarmPhoto
from layer.scoping import open_farm_ids, open_unit_ids, scope
from layer.services import farm_status


def scoped_branches(user):
    return scope(user, LayerBranch.objects.all())


def scoped_farms(user):
    return scope(user, LayerFarm.objects.select_related("branch"))


def scoped_flocks(user):
    return scope(user, LayerFlock.objects.select_related("farm", "breed"))


def writable_flocks(user, keep=None):
    """Flocks ``user`` may add or change whole-flock entries for (``keep``: the one the entry already has)."""
    if user is None:
        return LayerFlock.objects.all()
    flocks = scope(user, LayerFlock.objects.select_related("farm", "breed"), change=True)
    if keep:
        flocks = flocks | LayerFlock.objects.select_related("farm", "breed").filter(pk=keep)
    return flocks


def _saved(instance, field):
    """The farm or shed a saved record already names. Its own form must go on offering it, or it could not be
    corrected once that farm or shed had been switched off."""
    return getattr(instance, f"{field}_id") if instance.pk else None


def _farms_for(user, need=farm_status.NEW, current=None):
    """The farms a new entry may name, and the one the entry already names."""
    farms = scoped_farms(user) if user is not None else LayerFarm.objects.all()
    wanted = Q(pk__in=farm_status.usable_farm_ids(need))
    if current:
        wanted |= Q(pk=current)
    return farms.filter(wanted)


def _sheds_for(user, need=farm_status.NEW, current=None):
    """The sheds a new record may name (active, on a farm that will do), and the one it already names."""
    sheds = LayerShed.objects.select_related("farm")
    sheds = scope(user, sheds) if user is not None else sheds
    wanted = Q(is_active=True, farm_id__in=farm_status.usable_farm_ids(need))
    if current:
        wanted |= Q(pk=current)
    return sheds.filter(wanted)


#: Why a person held to listed farms or sheds cannot add another one.
NO_NEW_FARM = ("Your access is limited to listed farms or sheds, so a new farm would be outside it. "
               "Ask an administrator to add it.")
NO_NEW_SHED = ("Your access is limited to listed sheds, so a new shed would be outside it. "
               "Ask an administrator to add it.")


def _parent_choices(allowed, current, base):
    """The unit of a farm, or the farm of a shed, for a person with limited access. A new record may only go
    where they would still see it; an existing one moves only between places they hold in full."""
    if current is None:
        return base.filter(pk__in=allowed, is_active=True)
    if current not in allowed:
        return base.filter(pk=current)
    return base.filter(pk__in=allowed, is_active=True) | base.filter(pk=current)


class StyledForm(forms.ModelForm):
    """Bootstrap classes and native date pickers, applied once for every form."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            if name in FIELD_LABELS:
                field.label = FIELD_LABELS[name]
            w = field.widget
            if isinstance(w, forms.CheckboxInput):
                w.attrs["class"] = "form-check-input"
            elif isinstance(w, (forms.Select, forms.SelectMultiple)):
                w.attrs["class"] = "form-select"
            elif isinstance(w, forms.ClearableFileInput):
                w.attrs["class"] = "form-control"
            else:
                w.attrs["class"] = "form-control"
            if isinstance(w, forms.DateInput):
                w.input_type = "date"
                w.format = "%Y-%m-%d"
            if isinstance(w, forms.Textarea):
                w.attrs["rows"] = 3

    #: Boxes that repeat for each egg grade or counted item are named "<prefix>_<id>": the columns, in order.
    GRID_COLUMNS = (("grade", "Eggs"), ("qty", "Eggs"), ("rate", "Rate per egg"), ("tax", "Tax %"),
                    ("back", "Returned to store"), ("lost", "Broken or lost"), ("count", "Counted"))
    #: A form's own wording for a column, by prefix.
    grid_titles = {}
    #: Read-only columns before and after the boxes, filled while typing from layer.services.figures.
    figures_before = ()
    figures_after = ()

    def grid(self):
        """Those boxes as a table: a row for each grade (or item), a column for each kind of box. ``None``
        for a form without them. Only how they are drawn: the boxes and their names are the form's own."""
        grades, items = getattr(self, "grades", None), getattr(self, "items", None)
        subjects = ([(g.pk, f"{g.code} - {g.name}") for g in grades] if grades
                    else [(it.pk, f"{it.item_code} - {it.description or ''}") for it in items or []])
        columns = [(prefix, self.grid_titles.get(prefix, title)) for prefix, title in self.GRID_COLUMNS
                   if any(f"{prefix}_{pk}" in self.fields for pk, _ in subjects)]
        if not columns:
            return None
        names, rows, notes = [], [], {}
        for pk, title in subjects:
            cells, row_note = [], ""
            for prefix, heading in columns:
                name = f"{prefix}_{pk}"
                field = self.fields.get(name)
                if field is None:
                    cells.append({"key": prefix, "title": heading, "field": None})
                    continue
                names.append(name)
                field.widget.attrs.setdefault("aria-label", str(field.label))    # what the box is, out of its column
                if prefix == "grade":
                    row_note = field.help_text                                   # the grade's weight band
                elif prefix == "count":
                    # what is not an egg here is whatever the farm's sheds have used: feed, vaccines, medicine
                    row_note = "feed or medicine" if str(field.label).endswith("(feed)") else "eggs"
                elif field.help_text:
                    notes[prefix] = field.help_text                              # the same for every row
                cells.append({"key": prefix, "title": heading, "field": self[name]})
            rows.append({"id": pk, "title": title, "note": row_note, "cells": cells})
        in_form = [name for name in self.fields if name in set(names)]
        return {"subject": "Grade" if grades else "Item", "rows": rows, "names": set(names), "first": in_form[0],
                "columns": [{"key": p, "title": t, "note": notes.get(p, "")} for p, t in columns],
                "before": self.figures_before, "after": self.figures_after}


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, **kw):
        super().__init__(format="%Y-%m-%d", **kw)


class LayerBranchForm(StyledForm):
    class Meta:
        model = LayerBranch
        fields = ["name", "address", "latitude", "longitude", "manager", "is_active"]
        widgets = {"address": forms.Textarea}

    def __init__(self, *args, **kwargs):
        kwargs.pop("user", None)
        super().__init__(*args, **kwargs)
        from hr.models import Employee
        self.fields["manager"].queryset = Employee.objects.order_by("full_name")


class LayerFarmForm(StyledForm):
    class Meta:
        model = LayerFarm
        fields = ["name", "branch", "farm_type", "category", "address", "state", "district", "latitude", "longitude",
                  "manager", "supervisor", "total_area_acres", "water_source", "electricity_details",
                  "biosecurity_class", "feed_store", "egg_store", "remarks", "is_active"]
        widgets = {"address": forms.Textarea, "remarks": forms.Textarea}

    #: Choice fields the model gives a default: left off a form (the phone, an older script) they keep it.
    DEFAULTED = ("farm_type", "category", "biosecurity_class")

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.blocked = ""
        if user is not None:
            self.fields["branch"].queryset = scoped_branches(user).filter(is_active=True)
            allowed = open_unit_ids(user)
            if allowed is not None:
                current = self.instance.branch_id if self.instance.pk else None
                self.fields["branch"].queryset = _parent_choices(allowed, current, LayerBranch.objects.all())
                if current is None and not allowed:
                    self.blocked = NO_NEW_FARM
        from hr.models import Employee
        people = Employee.objects.order_by("full_name")
        self.fields["manager"].queryset = people
        self.fields["supervisor"].queryset = people
        for name in self.DEFAULTED:
            self.fields[name].required = False

    def clean(self):
        data = super().clean()
        if self.blocked:
            raise ValidationError(self.blocked)
        for name in self.DEFAULTED:
            if not data.get(name):
                data[name] = (getattr(self.instance, name) if self.instance.pk
                              else LayerFarm._meta.get_field(name).get_default())
        if (data.get("latitude") is None) != (data.get("longitude") is None):
            self.add_error("longitude" if data.get("latitude") is not None else "latitude",
                           "Give both latitude and longitude, or neither.")
        return data


class LayerFarmPhotoForm(forms.ModelForm):
    """One photograph. The image field already refuses anything that is not a real picture."""

    MAX_BYTES = 8 * 1024 * 1024

    class Meta:
        model = LayerFarmPhoto
        fields = ["image", "caption"]

    def clean_image(self):
        image = self.cleaned_data["image"]
        if image.size > self.MAX_BYTES:
            raise ValidationError("A photograph can be at most 8 MB.")
        return image


class LayerFarmDocumentForm(forms.ModelForm):
    MAX_BYTES = 10 * 1024 * 1024
    ALLOWED = (".pdf", ".jpg", ".jpeg", ".png", ".doc", ".docx", ".xls", ".xlsx")

    class Meta:
        model = LayerFarmDocument
        fields = ["doc_type", "title", "file", "valid_until"]
        widgets = {"valid_until": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            field.widget.attrs.setdefault("class", "form-select" if name == "doc_type" else "form-control")
        self.fields["file"].widget.attrs.setdefault("data-paste-drop", "plain")

    def clean_file(self):
        upload = self.cleaned_data["file"]
        name = (upload.name or "").lower()
        if not name.endswith(self.ALLOWED):
            raise ValidationError("A document must be a PDF, an image, or a Word or Excel file.")
        if upload.size > self.MAX_BYTES:
            raise ValidationError("A document can be at most 10 MB.")
        return upload


class LayerShedForm(StyledForm):
    class Meta:
        model = LayerShed
        fields = ["farm", "name", "shed_type", "housing", "length_ft", "width_ft",
                  "capacity", "feeder_type", "feeder_count", "drinker_type", "drinker_count",
                  "egg_collection_system", "remarks", "is_active"]
        widgets = {"remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.blocked = ""
        if user is not None:
            allowed = open_farm_ids(user)
            if allowed is None:
                self.fields["farm"].queryset = scoped_farms(user).filter(is_active=True) | (
                    LayerFarm.objects.filter(pk=self.instance.farm_id) if self.instance.pk
                    else LayerFarm.objects.none())
            else:
                current = self.instance.farm_id if self.instance.pk else None
                self.fields["farm"].queryset = _parent_choices(allowed, current,
                                                               LayerFarm.objects.select_related("branch"))
                if current is None and not allowed:
                    self.blocked = NO_NEW_SHED

    def clean(self):
        data = super().clean()
        if self.blocked:
            raise ValidationError(self.blocked)
        if self.instance.pk and data.get("capacity") is not None:
            from layer.services.flock import shed_birds
            held = shed_birds(self.instance.pk)
            if data["capacity"] and data["capacity"] < held:
                self.add_error("capacity", f"The shed currently holds {held:,} birds.")
        farm = data.get("farm")
        # Moving a shed would carry its bird history and equipment to the other farm with it.
        if self.instance.pk and farm and farm.pk != self.instance.farm_id and (
                self.instance.ledger.exists() or self.instance.placements.exists() or self.instance.equipment.exists()):
            self.add_error("farm", "This shed has birds, placements or equipment recorded on its farm, "
                                   "so it cannot be moved. Create a new shed on the other farm instead.")
        return data


class LayerBreedForm(StyledForm):
    class Meta:
        model = LayerBreed
        fields = ["name", "strain", "egg_colour", "is_active"]


class LayerStandardForm(StyledForm):
    class Meta:
        model = LayerProductionStandard
        fields = ["breed", "name", "effective_from", "brooding_weeks", "laying_start_week",
                  "transfer_age_weeks", "min_uniformity_pct", "weight_tolerance_pct", "remarks"]
        widgets = {"effective_from": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["breed"].queryset = LayerBreed.objects.filter(is_active=True)
        if self.instance.pk:
            self.fields["breed"].disabled = True


class LayerFlockForm(StyledForm):
    class Meta:
        model = LayerFlock
        fields = ["name", "farm", "breed", "hatch_date", "hatchery",
                  "is_opening_balance", "opening_eggs_laid", "remarks"]
        widgets = {"hatch_date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None:
            self.fields["farm"].queryset = _farms_for(user, current=_saved(self.instance, "farm"))
        self.fields["breed"].queryset = LayerBreed.objects.filter(is_active=True)
        if self.instance.pk and self.instance.ledger.exists():
            # Once birds are on the books these define where and what they are.
            for locked in ("farm", "breed", "is_opening_balance"):
                self.fields[locked].disabled = True
            self.fields["farm"].queryset = LayerFarm.objects.filter(pk=self.instance.farm_id)
            self.fields["farm"].label = "Starting farm"

    def clean(self):
        data = super().clean()
        if data.get("is_opening_balance") and not data.get("hatch_date"):
            self.add_error("hatch_date", "An opening-balance flock needs its hatch date to work out age.")
        if data.get("opening_eggs_laid") and not data.get("is_opening_balance"):
            self.add_error("opening_eggs_laid", "Only an opening-balance flock has eggs laid before go-live.")
        return data


class LayerChickReceiptForm(StyledForm):
    context_before = "rate"                           # the birds, their cost and age show above the rate

    class Meta:
        model = LayerChickReceipt
        fields = ["date", "flock", "supplier", "hatchery", "hatch_date", "qty_received",
                  "free_qty", "initial_mortality", "rate", "invoice_no", "invoice_file",
                  "vet_certificate", "vaccination_certificate", "purchase_ref",
                  "narration", "remarks"]
        widgets = {"date": DateInput(), "hatch_date": DateInput(),
                   "narration": forms.Textarea, "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        flocks = writable_flocks(user, self.instance.flock_id)
        self.fields["flock"].queryset = flocks.filter(
            (~Q(status=LayerFlock.CLOSED) & Q(is_opening_balance=False)) | Q(pk=_saved(self.instance, "flock")))
        from purchase.models import Supplier
        self.fields["supplier"].queryset = Supplier.objects.order_by("name")
        self.fields["narration"].required = False
        self.fields["narration"].help_text = "Written for you. Edit it to override."

    def save(self, commit=True):
        obj = super().save(commit=False)
        if "narration" in self.changed_data and self.cleaned_data.get("narration"):
            obj.narration_source = "MANUAL"
        if not self.cleaned_data.get("narration"):
            obj.narration_source = "AUTO"
        if commit:
            obj.save()
        return obj


class LayerPlacementForm(StyledForm):
    context_before = "quantity"                       # the receipt and the shed show above the number placed

    class Meta:
        model = LayerPlacement
        fields = ["date", "flock", "kind", "receipt", "shed", "quantity", "narration", "remarks"]
        widgets = {"date": DateInput(), "narration": forms.Textarea, "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        flocks = scoped_flocks(user) if user is not None else LayerFlock.objects.all()
        self.fields["flock"].queryset = flocks.filter(
            ~Q(status=LayerFlock.CLOSED) | Q(pk=_saved(self.instance, "flock")))
        receipts = LayerChickReceipt.objects.filter(status=WorkflowDocument.POSTED)
        self.fields["receipt"].queryset = scope(user, receipts) if user is not None else receipts
        self.fields["receipt"].required = False
        self.fields["shed"].queryset = _sheds_for(user, current=_saved(self.instance, "shed"))
        self.fields["narration"].required = False
        self.fields["narration"].help_text = "Written for you. Edit it to override."

    def clean(self):
        data = super().clean()
        flock, receipt, qty = data.get("flock"), data.get("receipt"), data.get("quantity")
        if (data.get("kind") == LayerPlacement.FROM_RECEIPT and receipt and qty
                and receipt.status == WorkflowDocument.POSTED):
            committed = receipt.placements.exclude(status__in=[
                WorkflowDocument.DRAFT, WorkflowDocument.CANCELLED]).exclude(
                pk=self.instance.pk).values_list("quantity", flat=True)
            left = receipt.net_birds - sum(committed)
            if qty > left:
                self.add_error("quantity", f"Only {left:,} birds of {receipt.receipt_no} are left to place.")
        return data

    def save(self, commit=True):
        obj = super().save(commit=False)
        if "narration" in self.changed_data and self.cleaned_data.get("narration"):
            obj.narration_source = "MANUAL"
        if not self.cleaned_data.get("narration"):
            obj.narration_source = "AUTO"
        if commit:
            obj.save()
        return obj


# --------------------------------------------------------------------------
# Phase 2: rearing
# --------------------------------------------------------------------------
FIELD_LABELS = {
    "branch": "Unit",
    "temp_min_c": "Minimum temperature (C)", "temp_max_c": "Maximum temperature (C)",
    "humidity_pct": "Humidity (%)", "lighting_hours": "Lighting (hours)",
    "water_litres": "Water drunk (litres)", "culls": "Culled", "mortality": "Dead",
    "avg_weight_g": "Average weight (g)", "min_weight_g": "Lightest bird (g)",
    "max_weight_g": "Heaviest bird (g)", "uniformity_pct": "Uniformity (%)",
    "quantity_kg": "Quantity (kg)", "withdrawal_days": "Egg withdrawal (days)",
    "birds_treated": "Birds treated", "batch_no": "Batch number", "age_days": "Due at age (days)",
    "min_uniformity_pct": "Minimum uniformity (%)", "weight_tolerance_pct": "Weight tolerance (%)",
    "brooding_weeks": "Brooding until (weeks)", "laying_start_week": "Laying from (weeks)",
    "transfer_age_weeks": "Transfer-ready from (weeks)",
}


class RearingForm(StyledForm):
    """Base for the flock-in-a-shed daily documents. The flock list is limited to
    the user's branches and to flocks with birds on the farm; the shed list is
    narrowed to the flock's own sheds by the page script, and re-checked on save."""

    #: What the shed's farm must still have if it is inactive.
    farm_need = farm_status.BIRDS

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        flocks = scoped_flocks(user) if user is not None else LayerFlock.objects.all()
        # A saved entry keeps its flock, closed or not: its form can then say why it cannot change.
        self.fields["flock"].queryset = flocks.filter(
            Q(status=LayerFlock.ACTIVE) | Q(pk=_saved(self.instance, "flock")))
        self.fields["shed"].queryset = _sheds_for(user, self.farm_need, _saved(self.instance, "shed"))


class LayerDailyRecordForm(RearingForm):
    #: The page shows the day's figures (age, birds, feed) just above this box.
    context_before = "mortality"

    class Meta:
        model = LayerDailyRecord
        fields = ["date", "flock", "shed", "mortality", "culls", "water_litres", "temp_min_c",
                  "temp_max_c", "humidity_pct", "lighting_hours", "supervisor", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, user=user, **kwargs)
        from hr.models import Employee
        self.fields["supervisor"].queryset = Employee.objects.order_by("full_name")


class LayerFeedConsumptionForm(RearingForm):
    class Meta:
        model = LayerFeedConsumption
        fields = ["date", "flock", "shed", "item", "quantity_kg", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, user=user, **kwargs)
        from inventory.models import Item
        self.fields["item"].queryset = Item.objects.active().order_by("item_code")
        self.fields["quantity_kg"].help_text = "Kilograms, as feed stock is held in the ERP."

    #: The form shows the day's figures above this box (layer/services/day_context.py).
    context_before = "quantity_kg"


class LayerWeightRecordForm(RearingForm):
    #: The form shows the standard for the age above this box (layer/services/rearing_context.py).
    context_before = "sample_size"

    class Meta:
        model = LayerWeightRecord
        fields = ["date", "flock", "shed", "sample_size", "avg_weight_g", "min_weight_g",
                  "max_weight_g", "uniformity_pct", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}


class LayerHealthEventForm(RearingForm):
    #: The form shows birds, stock and the egg hold above this box (layer/services/rearing_context.py).
    context_before = "quantity"
    #: A heading above the first box of each part.
    SECTIONS = {"kind": "What was given", "quantity": "How much", "reason": "Why, and by whom",
                "withdrawal_days": "Egg withdrawal"}

    class Meta:
        model = LayerHealthEvent
        fields = ["date", "flock", "shed", "kind", "schedule", "item", "batch_no", "quantity", "birds_treated",
                  "route", "reason", "veterinarian", "withdrawal_days", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, user=user, **kwargs)
        for name, heading in self.SECTIONS.items():
            self.fields[name].section = heading
        from inventory.models import Item
        self.fields["item"].queryset = Item.objects.active().order_by("item_code")
        self.fields["schedule"].queryset = LayerVaccinationSchedule.objects.filter(is_active=True)
        self.fields["schedule"].required = False


class LayerVaccinationScheduleForm(StyledForm):
    class Meta:
        model = LayerVaccinationSchedule
        fields = ["name", "breed", "age_days", "route", "item", "withdrawal_days", "notes", "is_active"]

    def __init__(self, *args, **kwargs):
        kwargs.pop("user", None)
        super().__init__(*args, **kwargs)
        from inventory.models import Item
        self.fields["item"].queryset = Item.objects.active().order_by("item_code")
        self.fields["breed"].queryset = LayerBreed.objects.filter(is_active=True)


class LayerShedSensorForm(StyledForm):
    class Meta:
        model = LayerShedSensor
        fields = ["shed", "sensor", "is_active"]

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        from environmental_monitoring.models import Sensor
        sheds = LayerShed.objects.select_related("farm").filter(
            Q(farm__is_active=True) | Q(pk=_saved(self.instance, "shed")))
        self.fields["shed"].queryset = scope(user, sheds) if user is not None else sheds
        self.fields["sensor"].queryset = Sensor.objects.filter(is_active=True).order_by("alias", "device_id")


# --------------------------------------------------------------------------
# Phase 3: egg production
# --------------------------------------------------------------------------
class TimeInput(forms.TimeInput):
    input_type = "time"

    def __init__(self, **kw):
        super().__init__(format="%H:%M", **kw)


class LayerCollectionRoundForm(StyledForm):
    class Meta:
        model = LayerCollectionRound
        fields = ["name", "start_time", "sort_order", "is_active"]
        widgets = {"start_time": TimeInput()}

    def __init__(self, *args, **kwargs):
        kwargs.pop("user", None)
        super().__init__(*args, **kwargs)


class LayerEggGradeForm(StyledForm):
    class Meta:
        model = LayerEggGrade
        fields = ["code", "name", "min_weight_g", "max_weight_g", "item", "sort_order", "is_active"]

    def __init__(self, *args, **kwargs):
        kwargs.pop("user", None)
        super().__init__(*args, **kwargs)
        from inventory.models import Item
        self.fields["item"].queryset = Item.objects.active().order_by("item_code")
        self.fields["min_weight_g"].label = "From weight (g)"
        self.fields["max_weight_g"].label = "Up to weight (g)"


class LayerPackUnitForm(StyledForm):
    class Meta:
        model = LayerPackUnit
        fields = ["name", "eggs_per_unit", "is_active"]

    def __init__(self, *args, **kwargs):
        kwargs.pop("user", None)
        super().__init__(*args, **kwargs)
        self.fields["eggs_per_unit"].label = "Eggs it holds"


class LayerEggCollectionForm(RearingForm):
    #: The totals show above the first count; a heading above the first box of each part.
    context_before = "good"
    SECTIONS = {"good": "For grading (stocked as ungraded eggs)", "cracked": "Wasted (written off)"}

    class Meta:
        model = LayerEggCollection
        fields = ["date", "flock", "shed", "round", "good", "dirty", "floor", "double_yolk", "cracked",
                  "broken", "soft_shell", "abnormal", "rejected", "supervisor", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, user=user, **kwargs)
        for name, heading in self.SECTIONS.items():
            self.fields[name].section = heading
        from hr.models import Employee
        self.fields["round"].queryset = LayerCollectionRound.objects.filter(is_active=True)
        self.fields["supervisor"].queryset = Employee.objects.order_by("full_name")
        labels = {"good": "Good eggs", "dirty": "Dirty eggs", "floor": "Floor eggs",
                  "double_yolk": "Double-yolk eggs", "cracked": "Cracked eggs", "broken": "Broken eggs",
                  "soft_shell": "Soft-shell eggs", "abnormal": "Abnormal eggs", "rejected": "Rejected eggs"}
        for name, label in labels.items():
            self.fields[name].label = label


class LayerEggGradingForm(StyledForm):
    """The header plus one quantity box per active grade. The boxes become the
    grading's lines when it is saved, and must account for every egg used."""

    class Meta:
        model = LayerEggGrading
        fields = ["date", "farm", "ungraded_used", "wastage", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["farm"].queryset = _farms_for(user, farm_status.EGGS, _saved(self.instance, "farm"))
        self.fields["ungraded_used"].label = "Ungraded eggs used"
        self.fields["wastage"].label = "Wasted in grading"
        existing = {l.grade_id: l.quantity for l in self.instance.lines.all()} if self.instance.pk else {}
        self.grades = list(LayerEggGrade.objects.filter(is_active=True))
        for g in self.grades:
            self.fields[f"grade_{g.pk}"] = forms.IntegerField(
                required=False, min_value=0, initial=existing.get(g.pk),
                label=f"Grade {g.code} - {g.name}",
                help_text=f"{g.min_weight_g}-{g.max_weight_g or 'and above'} g",
                widget=forms.NumberInput(attrs={"class": "form-control"}))
        self.order_fields(["date", "farm", "ungraded_used"] + [f"grade_{g.pk}" for g in self.grades]
                          + ["wastage", "remarks"])

    def clean(self):
        data = super().clean()
        if not self.grades:
            raise ValidationError("Define at least one egg grade before grading.")
        graded = sum(data.get(f"grade_{g.pk}") or 0 for g in self.grades)
        used, wasted = data.get("ungraded_used") or 0, data.get("wastage") or 0
        if used and graded + wasted != used:
            raise ValidationError(
                f"{graded:,} graded + {wasted:,} wasted = {graded + wasted:,}, but {used:,} ungraded eggs "
                "were used. Every egg must be accounted for.")
        if not graded:
            raise ValidationError("Enter the graded quantities.")
        return data

    def preview_lines(self):
        """The lines as typed so far, never saved: for the live narration."""
        data = getattr(self, "cleaned_data", {})
        return [LayerEggGradingLine(grade=g, quantity=data[f"grade_{g.pk}"])
                for g in self.grades if data.get(f"grade_{g.pk}")]

    def save_related(self, instance):
        """Write the grade boxes as lines, then refresh the narration that names them."""
        instance.lines.all().delete()
        LayerEggGradingLine.objects.bulk_create([
            LayerEggGradingLine(grading=instance, grade=g, quantity=self.cleaned_data[f"grade_{g.pk}"])
            for g in self.grades if self.cleaned_data.get(f"grade_{g.pk}")])
        instance.save()


class LayerEggInspectionForm(RearingForm):
    farm_need = farm_status.EGGS
    context_before = "cracked"                        # the defect rate shows above the defect counts

    class Meta:
        model = LayerEggInspection
        fields = ["date", "flock", "shed", "sample_size", "cracked", "dirty", "blood_spots", "weak_shell",
                  "avg_egg_weight_g", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, user=user, **kwargs)
        self.fields["sample_size"].label = "Eggs inspected"
        self.fields["blood_spots"].label = "Blood spots"
        self.fields["weak_shell"].label = "Weak shell"
        self.fields["avg_egg_weight_g"].label = "Average egg weight (g)"


class LayerEggPackingForm(StyledForm):
    context_before = "material_item"                  # the eggs in the packs and what is held loose

    class Meta:
        model = LayerEggPacking
        fields = ["date", "farm", "grade", "pack_unit", "packs", "material_item", "material_qty", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        from inventory.models import Item
        self.fields["farm"].queryset = _farms_for(user, farm_status.EGGS, _saved(self.instance, "farm"))
        self.fields["grade"].queryset = LayerEggGrade.objects.filter(is_active=True)
        self.fields["pack_unit"].queryset = LayerPackUnit.objects.filter(is_active=True)
        self.fields["material_item"].queryset = Item.objects.active().order_by("item_code")
        self.fields["material_item"].required = False
        self.fields["material_qty"].required = False
        self.fields["packs"].label = "Number of packs"


# --------------------------------------------------------------------------
# Phase 4: commercial
# --------------------------------------------------------------------------
def _customers():
    from sales.models import Customer
    return Customer.objects.order_by("name")


class LayerEggRateForm(StyledForm):
    class Meta:
        model = LayerEggRate
        fields = ["grade", "customer", "effective_from", "rate_per_egg", "is_active"]
        widgets = {"effective_from": DateInput()}

    def __init__(self, *args, **kwargs):
        kwargs.pop("user", None)
        super().__init__(*args, **kwargs)
        self.fields["grade"].queryset = LayerEggGrade.objects.filter(is_active=True)
        self.fields["customer"].queryset = _customers()
        self.fields["customer"].required = False
        self.fields["customer"].empty_label = "All customers (general rate)"
        self.fields["rate_per_egg"].label = "Rate per egg"

    def clean(self):
        data = super().clean()
        grade, customer, start = data.get("grade"), data.get("customer"), data.get("effective_from")
        if grade and start:
            clash = LayerEggRate.objects.filter(grade=grade, customer=customer, effective_from=start)
            if self.instance.pk:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                raise ValidationError("A rate for this grade, customer and date already exists.")
        return data


class LayerEggSaleForm(StyledForm):
    """The header plus, for each active grade, eggs / rate / tax boxes. A rate left blank is
    taken from the rate master as of the sale date; tax defaults to none. Opened with
    ?order=<id> it starts filled in from that sales order's balance."""

    figures_before = (("stock", "In stock"), ("pending", "Still to supply"))
    figures_after = (("amount", "Amount"),)

    class Meta:
        model = LayerEggSale
        fields = ["date", "farm", "customer", "dispatch", "order", "freight_type", "freight_amount", "vehicle",
                  "driver", "hold_override_reason", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["farm"].queryset = _farms_for(user, farm_status.EGGS, _saved(self.instance, "farm"))
        self.fields["customer"].queryset = _customers()
        orders = LayerSalesOrder.objects.filter(status=WorkflowDocument.POSTED).select_related("customer")
        if user is not None:
            orders = scope(user, orders)
        self.fields["order"].queryset = orders
        self.fields["order"].required = False
        self.fields["order"].label_from_instance = lambda o: f"{o.order_no} - {o.customer.name} ({o.date:%d-%b-%Y})"
        self.fields["hold_override_reason"].label = "Reason to sell during an egg-withdrawal period"
        self.fields["freight_amount"].label = "Freight"
        for name in ("freight_type", "freight_amount"):             # blank means none: the model's defaults apply
            self.fields[name].required = False
        existing = {l.grade_id: l for l in self.instance.lines.all()} if self.instance.pk else {}
        short = {s.grade_id: s for s in self.instance.shortfalls.all()} if self.instance.pk else {}
        # Posted dispatches still waiting for their bill, and always the one this sale already names.
        waiting = LayerEggDispatch.objects.filter(status=WorkflowDocument.POSTED).exclude(
            pk__in=LayerEggSale.objects.exclude(status=WorkflowDocument.CANCELLED).exclude(pk=self.instance.pk)
            .filter(dispatch__isnull=False).values("dispatch_id")).select_related("customer")
        if user is not None:
            waiting = scope(user, waiting)
        if _saved(self.instance, "dispatch"):
            waiting = waiting | LayerEggDispatch.objects.filter(pk=_saved(self.instance, "dispatch"))
        self.fields["dispatch"].queryset = waiting
        self.fields["dispatch"].required = False
        self.fields["dispatch"].help_text = ("Billing eggs already dispatched? Choose the dispatch: no stock leaves "
                                             "again.")
        self.fields["dispatch"].label_from_instance = (
            lambda o: f"{o.dispatch_no} - {o.customer.name} ({o.date:%d-%b-%Y})")
        prefill = {}
        sent_id = self.initial.get("dispatch")
        if not self.instance.pk and sent_id and str(sent_id).isdigit():
            source = waiting.filter(pk=int(sent_id)).first()        # only a dispatch the user may pick
            if source is not None:
                for name in ("farm", "customer", "order"):
                    self.initial.setdefault(name, getattr(source, f"{name}_id"))
                self.initial.setdefault("vehicle", source.vehicle)
                self.initial.setdefault("driver", source.driver)
                rates = {l.grade_id: l.rate for l in source.order.lines.all()} if source.order_id else {}
                prefill = {l.grade_id: (l.quantity, rates.get(l.grade_id)) for l in source.lines.all()}
        order_id = self.initial.get("order") if not prefill else None
        if not self.instance.pk and order_id and str(order_id).isdigit():
            source = orders.filter(pk=int(order_id)).first()         # only an order the user may pick
            if source is not None:
                self.initial.setdefault("farm", source.farm_id)
                self.initial.setdefault("customer", source.customer_id)
                balance = {r["grade"].pk: r for r in source.balance_rows()}
                prefill = {pk: (r["balance"], r["rate"]) for pk, r in balance.items() if r["balance"]}
        # Active grades, and any this sale or its dispatch already holds even if switched off since.
        named = set(existing) | set(short) | set(prefill)
        named |= set(LayerEggDispatchLine.objects.filter(dispatch__in=waiting).values_list("grade_id", flat=True))
        self.grades = list(LayerEggGrade.objects.filter(Q(is_active=True) | Q(pk__in=named)))
        # The grades on the dispatch this form shows as chosen: the page offers "returned" and "lost" for these.
        chosen = str((self.data.get(self.add_prefix("dispatch")) if self.is_bound
                      else self.initial.get("dispatch") or self.instance.dispatch_id) or "")
        on_dispatch = set(LayerEggDispatchLine.objects.filter(dispatch__in=waiting, dispatch_id=int(chosen))
                          .values_list("grade_id", flat=True)) if chosen.isdigit() else set()
        order_fields = ["date", "farm", "customer", "dispatch", "order"]
        #: For the phone, which draws a heading per grade and shows the return and loss boxes only once a dispatch
        #: is chosen. The website's own page does the same with its script and ignores these.
        self.phone_groups, self.phone_only_with = {}, {}
        for g in self.grades:
            line = existing.get(g.pk)
            qty, rate = (line.quantity, line.rate) if line else prefill.get(g.pk, (None, None))
            self.fields[f"qty_{g.pk}"] = forms.IntegerField(
                required=False, min_value=0, initial=qty, label=f"Grade {g.code} - eggs",
                widget=forms.NumberInput(attrs={"class": "form-control"}))
            self.fields[f"rate_{g.pk}"] = forms.DecimalField(
                required=False, min_value=0, max_digits=8, decimal_places=4, initial=rate,
                label=f"Grade {g.code} - rate per egg", help_text="Blank = rate master",
                widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.0001"}))
            self.fields[f"tax_{g.pk}"] = forms.DecimalField(
                required=False, min_value=0, max_value=100, max_digits=5, decimal_places=2,
                initial=line.tax_percent if line else None, label=f"Grade {g.code} - tax %",
                widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.01"}))
            row = short.get(g.pk)
            for kind, words, value in (("back", "returned to store", row.returned if row else None),
                                       ("lost", "broken or lost", row.lost if row else None)):
                attrs = {"class": "form-control", "data-dispatch-only": "1"}
                if g.pk in on_dispatch:
                    attrs["data-dispatched"] = "1"
                self.fields[f"{kind}_{g.pk}"] = forms.IntegerField(
                    required=False, min_value=0, initial=value or None, label=f"Grade {g.code} - {words}",
                    help_text="Only when billing a dispatch", widget=forms.NumberInput(attrs=attrs))
            order_fields += [f"qty_{g.pk}", f"rate_{g.pk}", f"tax_{g.pk}", f"back_{g.pk}", f"lost_{g.pk}"]
            for part in ("qty", "rate", "tax", "back", "lost"):
                self.phone_groups[f"{part}_{g.pk}"] = f"Grade {g.code}"
            self.phone_only_with.update({f"back_{g.pk}": "dispatch", f"lost_{g.pk}": "dispatch"})
        self.order_fields(order_fields + ["freight_type", "freight_amount", "vehicle", "driver",
                                          "hold_override_reason", "remarks"])

    def clean(self):
        data = super().clean()
        if not self.grades:
            raise ValidationError("Define at least one egg grade before selling eggs.")
        self.resolved = {}
        for g in self.grades:
            qty = data.get(f"qty_{g.pk}") or 0
            if not qty:
                continue
            rate = data.get(f"rate_{g.pk}")
            if not rate:
                rate = LayerEggRate.rate_for(g, data.get("customer"), data.get("date") or timezone_today())
            if not rate:
                self.add_error(f"rate_{g.pk}", f"No rate is set for grade {g.code}. Enter one here or add it to Egg Rate.")
                continue
            self.resolved[g.pk] = (qty, rate, data.get(f"tax_{g.pk}") or 0)
        self._check_dispatch(data)
        if not self.resolved and not self.shortfall_rows and not self.errors:
            raise ValidationError("Enter the eggs sold.")
        return data

    def _check_dispatch(self, data):
        """Against a dispatch, every egg it sent is billed, returned or lost; without one, nothing can be."""
        self.shortfall_rows = {}
        dispatch = data.get("dispatch")
        for g in self.grades:
            returned, lost = data.get(f"back_{g.pk}") or 0, data.get(f"lost_{g.pk}") or 0
            if returned or lost:
                self.shortfall_rows[g.pk] = (returned, lost)
        if dispatch is None:
            if self.shortfall_rows:
                raise ValidationError("Returned and lost eggs are recorded only when billing a dispatch.")
            return
        for name in ("farm", "customer"):
            if data.get(name) and getattr(dispatch, f"{name}_id") != data[name].pk:
                self.add_error(name, f"{dispatch.dispatch_no} is for {getattr(dispatch, name)}.")
        if data.get("date") and data["date"] < dispatch.date:
            self.add_error("date", f"The bill cannot be dated before the dispatch ({dispatch.date:%d-%b-%Y}).")
        data["order"] = dispatch.order                      # the dispatch decides which order it is against
        sent = {l.grade_id: l.quantity for l in dispatch.lines.all()}
        for g in self.grades:
            billed = data.get(f"qty_{g.pk}") or 0
            returned, lost = self.shortfall_rows.get(g.pk, (0, 0))
            went = sent.get(g.pk, 0)
            if billed + returned + lost != went and f"qty_{g.pk}" not in self.errors:
                self.add_error(f"qty_{g.pk}",
                               f"Grade {g.code}: {went:,} dispatched, but billed + returned + lost is "
                               f"{billed + returned + lost:,}.")

    def preview_lines(self):
        """The lines as typed so far, never saved, with the totals worked out onto the instance."""
        data = getattr(self, "cleaned_data", {})
        lines = []
        for g in self.grades:
            qty = data.get(f"qty_{g.pk}")
            if not qty:
                continue
            rate = data.get(f"rate_{g.pk}") or LayerEggRate.rate_for(
                g, data.get("customer"), data.get("date") or timezone_today()) or 0
            line = LayerEggSaleLine(grade=g, quantity=qty, rate=rate, tax_percent=data.get(f"tax_{g.pk}") or 0)
            line.compute()
            lines.append(line)
        self.instance.recalculate(lines)
        return lines

    def save_related(self, instance):
        instance.lines.all().delete()
        for g in self.grades:
            if g.pk in self.resolved:
                qty, rate, tax = self.resolved[g.pk]
                LayerEggSaleLine.objects.create(sale=instance, grade=g, quantity=qty, rate=rate, tax_percent=tax)
        instance.shortfalls.all().delete()
        for g in self.grades:
            if g.pk in self.shortfall_rows:
                returned, lost = self.shortfall_rows[g.pk]
                LayerEggSaleShortfall.objects.create(sale=instance, grade=g, returned=returned, lost=lost)
        instance.recalculate()
        instance.save()


def timezone_today():
    from django.utils import timezone
    return timezone.localdate()


class LayerEggSaleReturnForm(StyledForm):
    grid_titles = {"qty": "Eggs returned"}
    figures_before = (("left", "Can still be returned"),)
    figures_after = (("amount", "Credit"),)

    class Meta:
        model = LayerEggSaleReturn
        fields = ["date", "sale", "reason", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        sales = LayerEggSale.objects.filter(status=WorkflowDocument.POSTED).select_related("customer", "farm")
        if user is not None:
            sales = scope(user, sales)
        self.fields["sale"].queryset = sales
        self.fields["sale"].label_from_instance = lambda o: f"{o.sale_no} - {o.customer.name} ({o.date:%d-%b-%Y})"
        existing = {l.grade_id: l.quantity for l in self.instance.lines.all()} if self.instance.pk else {}
        self.grades = list(LayerEggGrade.objects.filter(is_active=True))
        order = ["date", "sale"]
        for g in self.grades:
            self.fields[f"qty_{g.pk}"] = forms.IntegerField(
                required=False, min_value=0, initial=existing.get(g.pk),
                label=f"Grade {g.code} - eggs returned", widget=forms.NumberInput(attrs={"class": "form-control"}))
            order.append(f"qty_{g.pk}")
        self.order_fields(order + ["reason", "remarks"])

    def clean(self):
        data = super().clean()
        sale = data.get("sale")
        self.quantities = {g.pk: data.get(f"qty_{g.pk}") or 0 for g in self.grades if data.get(f"qty_{g.pk}")}
        if not self.quantities:
            raise ValidationError("Enter the eggs returned.")
        if sale:
            returnable = sale.returnable_by_grade(exclude_pk=self.instance.pk)
            for g in self.grades:
                qty = self.quantities.get(g.pk)
                if not qty:
                    continue
                left = returnable.get(g.pk, 0)
                if qty > left:
                    self.add_error(f"qty_{g.pk}", f"Only {left:,} eggs of grade {g.code} can still be returned on {sale.sale_no}.")
        return data

    def preview_lines(self):
        data = getattr(self, "cleaned_data", {})
        return [LayerEggSaleReturnLine(grade=g, quantity=data[f"qty_{g.pk}"])
                for g in self.grades if data.get(f"qty_{g.pk}")]

    def save_related(self, instance):
        instance.lines.all().delete()
        for g in self.grades:
            if g.pk in self.quantities:
                LayerEggSaleReturnLine.objects.create(sale_return=instance, grade=g, quantity=self.quantities[g.pk])
        instance.recalculate()
        instance.save()


class LayerCustomerReceiptForm(StyledForm):
    class Meta:
        model = LayerCustomerReceipt
        fields = ["date", "farm", "customer", "amount", "mode", "account", "reference", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        from account.services.bank_cash import bank_cash_accounts
        # Every farm, switched off or not: money may still be owed to it.
        self.fields["farm"].queryset = scoped_farms(user) if user is not None else LayerFarm.objects.all()
        self.fields["customer"].queryset = _customers()
        self.fields["account"].queryset = bank_cash_accounts()
        self.fields["account"].label = "Received into"


class LayerBirdSaleForm(RearingForm):
    class Meta:
        model = LayerBirdSale
        fields = ["date", "flock", "shed", "customer", "birds", "weight_kg", "rate_basis", "rate",
                  "tax_percent", "freight_type", "freight_amount", "vehicle", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, user=user, **kwargs)
        self.fields["customer"].queryset = _customers()
        for name in ("tax_percent", "freight_type", "freight_amount"):
            self.fields[name].required = False
        self.fields["birds"].label = "Birds sold"
        self.fields["weight_kg"].label = "Total live weight (kg)"
        self.fields["rate"].label = "Rate"


class LayerFlockClosureForm(StyledForm):
    #: The form shows what stands in the way of closing, above this box (layer/services/rearing_context.py).
    context_before = "reason"

    class Meta:
        model = LayerFlockClosure
        fields = ["date", "flock", "reason", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        flocks = writable_flocks(user, self.instance.flock_id)
        # A posted closure's own flock is closed by it, and must stay on offer or it could never be corrected.
        self.fields["flock"].queryset = flocks.filter(
            ~Q(status=LayerFlock.CLOSED) | Q(pk=_saved(self.instance, "flock")))


# --------------------------------------------------------------------------
# Phase 5: costing
# --------------------------------------------------------------------------
class LayerExpenseCategoryForm(StyledForm):
    class Meta:
        model = LayerExpenseCategory
        fields = ["name", "ledger_account", "is_active"]

    def __init__(self, *args, **kwargs):
        kwargs.pop("user", None)
        super().__init__(*args, **kwargs)
        from account.models import ChartOfAccount
        self.fields["ledger_account"].queryset = ChartOfAccount.objects.filter(is_postable=True).order_by("code")
        self.fields["ledger_account"].label = "Expense account"


class LayerFlockExpenseForm(StyledForm):
    class Meta:
        model = LayerFlockExpense
        fields = ["date", "flock", "category", "amount", "payee", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Bills arrive after a flock is closed, so closed flocks stay selectable.
        self.fields["flock"].queryset = writable_flocks(user, self.instance.flock_id)
        self.fields["category"].queryset = LayerExpenseCategory.objects.filter(is_active=True)
        self.fields["payee"].label = "Paid to / bill reference"


# --------------------------------------------------------------------------
# Phase 7: movements and counts
# --------------------------------------------------------------------------
class LayerBirdTransferForm(StyledForm):
    #: The form shows both sheds, before and after, above this box (layer/services/rearing_context.py).
    context_before = "quantity"

    class Meta:
        model = LayerBirdTransfer
        fields = ["date", "flock", "from_shed", "to_flock", "to_shed", "quantity", "vehicle", "dead_in_transit",
                  "reason", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        flocks = scoped_flocks(user) if user is not None else LayerFlock.objects.all()
        # A saved entry keeps its flock, closed or not: its form can then say why it cannot change.
        self.fields["flock"].queryset = flocks.filter(
            Q(status=LayerFlock.ACTIVE) | Q(pk=_saved(self.instance, "flock")))
        # An inactive farm with birds stays in both lists: they move out, or between its own sheds. A move
        # into it from another farm is refused when saved.
        for name in ("from_shed", "to_shed"):
            self.fields[name].queryset = _sheds_for(user, farm_status.BIRDS, _saved(self.instance, name))
        self.fields["from_shed"].label = "Move from shed"
        self.fields["to_shed"].label = "Move to shed"
        self.fields["quantity"].label = "Birds moved"
        self.fields["to_shed"].help_text = "Any shed you may use, on this farm or another."
        self.fields["to_flock"].queryset = flocks.filter(
            Q(status__in=[LayerFlock.ACTIVE, LayerFlock.PLANNED]) | Q(pk=_saved(self.instance, "to_flock")))
        self.fields["to_flock"].required = False
        self.fields["to_flock"].label = "Into flock"
        self.fields["to_flock"].empty_label = "Same flock"
        # what mixing means is said when another flock is chosen: on the web beside the sheds, on the phone
        # in the question it asks before saving
        self.fields["to_flock"].help_text = ("Leave as it is to keep them in their own flock. Another flock mixes "
                                             "them and needs a reason.")
        self.fields["vehicle"].label = "Vehicle number"
        self.fields["dead_in_transit"].label = "Died on the way"
        self.fields["dead_in_transit"].required = False
        self.fields["dead_in_transit"].help_text = "Only for a move to another farm. Birds moved includes them."

    def clean_dead_in_transit(self):
        return self.cleaned_data.get("dead_in_transit") or 0


class LayerEggTransferForm(StyledForm):
    figures_before = (("stock", "In stock"),)

    class Meta:
        model = LayerEggTransfer
        fields = ["date", "from_farm", "to_farm", "ungraded_qty", "vehicle", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["from_farm"].queryset = _farms_for(user, farm_status.EGGS, _saved(self.instance, "from_farm"))
        self.fields["to_farm"].queryset = LayerFarm.objects.filter(
            Q(is_active=True) | Q(pk=_saved(self.instance, "to_farm")))
        self.fields["from_farm"].label = "Send from farm"
        self.fields["to_farm"].label = "Send to farm"
        self.fields["ungraded_qty"].label = "Ungraded eggs"
        existing = {l.grade_id: l.quantity for l in self.instance.lines.all()} if self.instance.pk else {}
        self.grades = list(LayerEggGrade.objects.filter(is_active=True))
        order = ["date", "from_farm", "to_farm"]
        for g in self.grades:
            self.fields[f"qty_{g.pk}"] = forms.IntegerField(
                required=False, min_value=0, initial=existing.get(g.pk), label=f"Grade {g.code} - eggs",
                widget=forms.NumberInput(attrs={"class": "form-control"}))
            order.append(f"qty_{g.pk}")
        self.order_fields(order + ["ungraded_qty", "vehicle", "remarks"])

    def clean(self):
        data = super().clean()
        self.quantities = {g.pk: data.get(f"qty_{g.pk}") for g in self.grades if data.get(f"qty_{g.pk}")}
        if not self.quantities and not data.get("ungraded_qty"):
            raise ValidationError("Enter the eggs to move.")
        return data

    def preview_lines(self):
        data = getattr(self, "cleaned_data", {})
        return [LayerEggTransferLine(grade=g, quantity=data[f"qty_{g.pk}"])
                for g in self.grades if data.get(f"qty_{g.pk}")]

    def save_related(self, instance):
        instance.lines.all().delete()
        for g in self.grades:
            if g.pk in self.quantities:
                LayerEggTransferLine.objects.create(transfer=instance, grade=g, quantity=self.quantities[g.pk])
        instance.save()


class LayerStockVerificationForm(StyledForm):
    """The farm and date, then a box per egg item and per feed item the farm has used.
    A box left empty means that item was not counted. Open the add page with ?farm=<id>
    (or save once) to see the feed items for that farm."""

    class Meta:
        model = LayerStockVerification
        fields = ["date", "farm", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        from inventory.models import Item
        from layer.models import LayerStockSettings
        self.fields["farm"].queryset = _farms_for(user, farm_status.EGGS, _saved(self.instance, "farm"))
        farm_id = (self.data.get("farm") if self.is_bound else None) or self.instance.farm_id \
            or (self.initial.get("farm"))
        existing = {l.item_id: l.counted_qty for l in self.instance.lines.all()} if self.instance.pk else {}
        cfg = LayerStockSettings.get_solo()
        egg_ids = set(LayerEggGrade.objects.values_list("item_id", flat=True))
        if cfg.ungraded_egg_item_id:
            egg_ids.add(cfg.ungraded_egg_item_id)
        feed_ids = set()
        if farm_id and str(farm_id).isdigit():
            feed_ids |= set(LayerFeedConsumption.objects.filter(shed__farm_id=int(farm_id)).values_list("item_id", flat=True))
            feed_ids |= set(LayerHealthEvent.objects.filter(shed__farm_id=int(farm_id)).values_list("item_id", flat=True))
        feed_ids |= set(existing) - egg_ids
        items = list(Item.objects.filter(pk__in=egg_ids | feed_ids).order_by("item_code"))
        self.items = items
        order = ["date", "farm"]
        for it in items:
            kind = "egg" if it.pk in egg_ids else "feed"
            self.fields[f"count_{it.pk}"] = forms.DecimalField(
                required=False, min_value=0, max_digits=12, decimal_places=3, initial=existing.get(it.pk),
                label=f"{it.item_code} - {it.description or ''} ({kind})",
                widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.001"}))
            order.append(f"count_{it.pk}")
        self.order_fields(order + ["remarks"])
        self.show_feed_hint = not farm_id

    def clean(self):
        data = super().clean()
        self.counts = {it.pk: data.get(f"count_{it.pk}") for it in self.items if data.get(f"count_{it.pk}") is not None}
        if not self.counts:
            raise ValidationError("Enter the counted quantity for at least one item.")
        return data

    def preview_lines(self):
        data = getattr(self, "cleaned_data", {})
        return [LayerStockVerificationLine(item=it, counted_qty=data[f"count_{it.pk}"])
                for it in self.items if data.get(f"count_{it.pk}") is not None]

    def save_related(self, instance):
        instance.lines.all().delete()
        for it in self.items:
            if it.pk in self.counts:
                LayerStockVerificationLine.objects.create(verification=instance, item=it, counted_qty=self.counts[it.pk])
        instance.save()


class LayerSalesOrderForm(StyledForm):
    """A customer's order: the header and, per grade, eggs ordered and an optional rate."""

    figures_before = (("stock", "In stock"),)
    figures_after = (("amount", "Amount"),)

    class Meta:
        model = LayerSalesOrder
        fields = ["date", "farm", "customer", "delivery_date", "remarks"]
        widgets = {"date": DateInput(), "delivery_date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["farm"].queryset = _farms_for(user, farm_status.EGGS, _saved(self.instance, "farm"))
        self.fields["customer"].queryset = _customers()
        existing = {l.grade_id: l for l in self.instance.lines.all()} if self.instance.pk else {}
        self.grades = list(LayerEggGrade.objects.filter(is_active=True))
        order = ["date", "farm", "customer", "delivery_date"]
        for g in self.grades:
            line = existing.get(g.pk)
            self.fields[f"qty_{g.pk}"] = forms.IntegerField(
                required=False, min_value=0, initial=line.quantity if line else None, label=f"Grade {g.code} - eggs",
                widget=forms.NumberInput(attrs={"class": "form-control"}))
            self.fields[f"rate_{g.pk}"] = forms.DecimalField(
                required=False, min_value=0, max_digits=8, decimal_places=4, initial=line.rate if line else None,
                label=f"Grade {g.code} - rate per egg", help_text="Blank = rate master",
                widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.0001"}))
            order += [f"qty_{g.pk}", f"rate_{g.pk}"]
        self.order_fields(order + ["remarks"])

    def clean(self):
        data = super().clean()
        self.resolved = {}
        for g in self.grades:
            qty = data.get(f"qty_{g.pk}") or 0
            if not qty:
                continue
            rate = data.get(f"rate_{g.pk}") or LayerEggRate.rate_for(
                g, data.get("customer"), data.get("date") or timezone_today())
            if not rate:
                self.add_error(f"rate_{g.pk}", f"No rate is set for grade {g.code}. Enter one here or add it to Egg Rate.")
                continue
            self.resolved[g.pk] = (qty, rate)
        if not self.resolved and not self.errors:
            raise ValidationError("Enter the eggs ordered.")
        return data

    def preview_lines(self):
        data = getattr(self, "cleaned_data", {})
        lines = []
        for g in self.grades:
            qty = data.get(f"qty_{g.pk}")
            if not qty:
                continue
            rate = data.get(f"rate_{g.pk}") or LayerEggRate.rate_for(
                g, data.get("customer"), data.get("date") or timezone_today()) or 0
            line = LayerSalesOrderLine(grade=g, quantity=qty, rate=rate)
            line.compute()
            lines.append(line)
        self.instance.recalculate(lines)
        return lines

    def save_related(self, instance):
        instance.lines.all().delete()
        for g in self.grades:
            if g.pk in self.resolved:
                qty, rate = self.resolved[g.pk]
                LayerSalesOrderLine.objects.create(order=instance, grade=g, quantity=qty, rate=rate)
        instance.recalculate()
        instance.save()


class LayerEggDispatchForm(StyledForm):
    figures_before = (("stock", "In stock"), ("pending", "Still to supply"))

    """Eggs leaving ahead of the bill: the header and, per grade, the eggs sent. Opened with ?order=<id> it
    starts from that sales order's balance."""

    class Meta:
        model = LayerEggDispatch
        fields = ["date", "farm", "customer", "order", "vehicle", "driver", "hold_override_reason", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["farm"].queryset = _farms_for(user, farm_status.EGGS, _saved(self.instance, "farm"))
        self.fields["customer"].queryset = _customers()
        orders = LayerSalesOrder.objects.filter(status=WorkflowDocument.POSTED).select_related("customer")
        if user is not None:
            orders = scope(user, orders)
        self.fields["order"].queryset = orders
        self.fields["order"].required = False
        self.fields["order"].label_from_instance = lambda o: f"{o.order_no} - {o.customer.name} ({o.date:%d-%b-%Y})"
        self.fields["hold_override_reason"].label = "Reason to send eggs during an egg-withdrawal period"
        existing = {l.grade_id: l.quantity for l in self.instance.lines.all()} if self.instance.pk else {}
        prefill = {}
        order_id = self.initial.get("order")
        if not self.instance.pk and order_id and str(order_id).isdigit():
            source = orders.filter(pk=int(order_id)).first()          # only an order the user may pick
            if source is not None:
                self.initial.setdefault("farm", source.farm_id)
                self.initial.setdefault("customer", source.customer_id)
                prefill = {r["grade"].pk: r["balance"] for r in source.balance_rows() if r["balance"]}
        self.grades = list(LayerEggGrade.objects.filter(Q(is_active=True) | Q(pk__in=set(existing) | set(prefill))))
        order = ["date", "farm", "customer", "order"]
        for g in self.grades:
            self.fields[f"qty_{g.pk}"] = forms.IntegerField(
                required=False, min_value=0, initial=existing.get(g.pk, prefill.get(g.pk)),
                label=f"Grade {g.code} - eggs", widget=forms.NumberInput(attrs={"class": "form-control"}))
            order.append(f"qty_{g.pk}")
        self.order_fields(order + ["vehicle", "driver", "hold_override_reason", "remarks"])

    def clean(self):
        data = super().clean()
        if not self.grades:
            raise ValidationError("Define at least one egg grade before dispatching eggs.")
        self.quantities = {g.pk: data.get(f"qty_{g.pk}") for g in self.grades if data.get(f"qty_{g.pk}")}
        if not self.quantities:
            raise ValidationError("Enter the eggs dispatched.")
        return data

    def preview_lines(self):
        data = getattr(self, "cleaned_data", {})
        lines = [LayerEggDispatchLine(grade=g, quantity=data[f"qty_{g.pk}"])
                 for g in self.grades if data.get(f"qty_{g.pk}")]
        self.instance.recalculate(lines)
        return lines

    def save_related(self, instance):
        instance.lines.all().delete()
        for g in self.grades:
            if g.pk in self.quantities:
                LayerEggDispatchLine.objects.create(dispatch=instance, grade=g, quantity=self.quantities[g.pk])
        instance.recalculate()
        instance.save()


class LayerFlockBudgetForm(StyledForm):
    class Meta:
        model = LayerFlockBudget
        fields = ["flock", "chicks", "feed", "medicine", "other", "eggs", "revenue", "remarks", "is_active"]
        widgets = {"remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        flocks = writable_flocks(user, self.instance.flock_id)
        taken = LayerFlockBudget.objects.exclude(pk=self.instance.pk or 0).values("flock_id")
        self.fields["flock"].queryset = flocks.exclude(pk__in=taken)
        self.fields["other"].label = "Other costs"
        self.fields["eggs"].label = "Eggs expected"
        self.fields["revenue"].label = "Revenue expected (before tax)"


class LayerFeedScheduleForm(StyledForm):
    class Meta:
        model = LayerFeedSchedule
        fields = ["name", "breed", "from_week", "to_week", "item", "grams_per_bird_day", "protein_pct",
                  "energy_kcal", "is_active"]

    def __init__(self, *args, **kwargs):
        kwargs.pop("user", None)
        super().__init__(*args, **kwargs)
        from inventory.models import Item
        self.fields["item"].queryset = Item.objects.active().order_by("item_code")
        self.fields["breed"].queryset = LayerBreed.objects.filter(is_active=True)
        self.fields["breed"].empty_label = "All breeds"
        self.fields["grams_per_bird_day"].label = "Grams per bird per day"
        self.fields["energy_kcal"].label = "Energy (kcal/kg)"

    def clean(self):
        data = super().clean()
        frm, to, breed = data.get("from_week"), data.get("to_week"), data.get("breed")
        if frm is not None and to is not None and data.get("is_active"):
            clash = LayerFeedSchedule.objects.filter(is_active=True, breed=breed, from_week__lte=to, to_week__gte=frm)
            if self.instance.pk:
                clash = clash.exclude(pk=self.instance.pk)
            other = clash.first()
            if other:
                raise ValidationError(
                    f"{other} already covers some of these weeks for the same breed. Adjust one of them.")
        return data


class LayerEquipmentForm(StyledForm):
    class Meta:
        model = LayerEquipment
        fields = ["name", "equipment_type", "farm", "shed", "serial_no", "installed_on", "status", "remarks",
                  "is_active"]
        widgets = {"installed_on": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["farm"].queryset = _farms_for(user, current=_saved(self.instance, "farm"))
        self.fields["shed"].queryset = _sheds_for(user, current=_saved(self.instance, "shed"))
        self.fields["shed"].required = False
        self.fields["equipment_type"].label = "Type"
        self.fields["status"].label = "Condition"          # "Status" is the Active column beside it
