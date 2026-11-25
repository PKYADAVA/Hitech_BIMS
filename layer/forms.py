"""Forms for the Layer module.

Server-side validation is the source of truth; the page scripts only make the
dependent dropdowns pleasant. Querysets are narrowed to the user's Layer branch
access so a scoped user cannot choose, or post to, a farm outside it.
"""
from django import forms
from django.core.exceptions import ValidationError

from layer.models import (LayerBranch, LayerBreed, LayerChickReceipt, LayerCollectionRound,
                          LayerDailyRecord, LayerEggCollection, LayerEggGrade, LayerEggGrading,
                          LayerEggGradingLine, LayerEggInspection, LayerEggPacking, LayerFarm,
                          LayerFeedConsumption, LayerFlock, LayerHealthEvent, LayerPackUnit,
                          LayerPlacement, LayerProductionStandard, LayerShed, LayerShedSensor,
                          LayerVaccinationSchedule, LayerWeightRecord, WorkflowDocument)
from layer.models import LayerExpenseCategory, LayerFlockExpense, LayerSalesOrder, LayerSalesOrderLine
from layer.models import LayerFlockBudget, LayerEquipment, LayerFeedSchedule
from layer.models import (LayerBirdTransfer, LayerEggTransfer, LayerEggTransferLine,
                          LayerStockVerification, LayerStockVerificationLine)
from layer.models import (LayerBirdSale, LayerCustomerReceipt, LayerEggRate, LayerEggSale,
                          LayerEggSaleLine, LayerEggSaleReturn, LayerEggSaleReturnLine, LayerFlockClosure)
from layer.scoping import scope


def scoped_branches(user):
    return scope(user, LayerBranch.objects.all(), "id")


def scoped_farms(user):
    return scope(user, LayerFarm.objects.select_related("branch"), "branch_id")


def scoped_flocks(user):
    return scope(user, LayerFlock.objects.select_related("farm", "breed"), "farm__branch_id")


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
        fields = ["name", "branch", "address", "latitude", "longitude", "supervisor",
                  "feed_store", "egg_store", "is_active"]
        widgets = {"address": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None:
            self.fields["branch"].queryset = scoped_branches(user).filter(is_active=True)
        from hr.models import Employee
        self.fields["supervisor"].queryset = Employee.objects.order_by("full_name")


class LayerShedForm(StyledForm):
    class Meta:
        model = LayerShed
        fields = ["farm", "name", "shed_type", "housing", "length_ft", "width_ft",
                  "capacity", "is_active"]

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None:
            self.fields["farm"].queryset = scoped_farms(user).filter(is_active=True) | (
                LayerFarm.objects.filter(pk=self.instance.farm_id) if self.instance.pk else LayerFarm.objects.none())

    def clean(self):
        data = super().clean()
        if self.instance.pk and data.get("capacity") is not None:
            from layer.services.flock import shed_birds
            held = shed_birds(self.instance.pk)
            if data["capacity"] and data["capacity"] < held:
                self.add_error("capacity", f"The shed currently holds {held:,} birds.")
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
            self.fields["farm"].queryset = scoped_farms(user).filter(is_active=True)
        self.fields["breed"].queryset = LayerBreed.objects.filter(is_active=True)
        if self.instance.pk and self.instance.ledger.exists():
            # Once birds are on the books these define where and what they are.
            for locked in ("farm", "breed", "is_opening_balance"):
                self.fields[locked].disabled = True

    def clean(self):
        data = super().clean()
        if data.get("is_opening_balance") and not data.get("hatch_date"):
            self.add_error("hatch_date", "An opening-balance flock needs its hatch date to work out age.")
        if data.get("opening_eggs_laid") and not data.get("is_opening_balance"):
            self.add_error("opening_eggs_laid", "Only an opening-balance flock has eggs laid before go-live.")
        return data


class LayerChickReceiptForm(StyledForm):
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
        flocks = scoped_flocks(user) if user is not None else LayerFlock.objects.all()
        self.fields["flock"].queryset = flocks.exclude(status=LayerFlock.CLOSED).exclude(
            is_opening_balance=True)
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
    class Meta:
        model = LayerPlacement
        fields = ["date", "flock", "kind", "receipt", "shed", "quantity", "narration", "remarks"]
        widgets = {"date": DateInput(), "narration": forms.Textarea, "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        flocks = scoped_flocks(user) if user is not None else LayerFlock.objects.all()
        self.fields["flock"].queryset = flocks.exclude(status=LayerFlock.CLOSED)
        self.fields["receipt"].queryset = LayerChickReceipt.objects.filter(
            status=WorkflowDocument.POSTED)
        self.fields["receipt"].required = False
        self.fields["shed"].queryset = LayerShed.objects.filter(is_active=True).select_related("farm")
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

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        flocks = scoped_flocks(user) if user is not None else LayerFlock.objects.all()
        self.fields["flock"].queryset = flocks.filter(status=LayerFlock.ACTIVE)
        self.fields["shed"].queryset = LayerShed.objects.filter(is_active=True).select_related("farm")


class LayerDailyRecordForm(RearingForm):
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


class LayerWeightRecordForm(RearingForm):
    class Meta:
        model = LayerWeightRecord
        fields = ["date", "flock", "shed", "sample_size", "avg_weight_g", "min_weight_g",
                  "max_weight_g", "uniformity_pct", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}


class LayerHealthEventForm(RearingForm):
    class Meta:
        model = LayerHealthEvent
        fields = ["date", "flock", "shed", "kind", "schedule", "item", "quantity", "birds_treated",
                  "route", "reason", "veterinarian", "batch_no", "withdrawal_days", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, user=user, **kwargs)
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
        self.fields["shed"].queryset = scope(user, LayerShed.objects.select_related("farm"), "farm__branch_id") \
            if user is not None else LayerShed.objects.select_related("farm")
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
    class Meta:
        model = LayerEggCollection
        fields = ["date", "flock", "shed", "round", "good", "dirty", "floor", "double_yolk", "cracked",
                  "broken", "soft_shell", "abnormal", "rejected", "supervisor", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, user=user, **kwargs)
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
        self.fields["farm"].queryset = scoped_farms(user).filter(is_active=True) if user is not None \
            else LayerFarm.objects.filter(is_active=True)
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

    def save_related(self, instance):
        """Write the grade boxes as lines, then refresh the narration that names them."""
        instance.lines.all().delete()
        LayerEggGradingLine.objects.bulk_create([
            LayerEggGradingLine(grading=instance, grade=g, quantity=self.cleaned_data[f"grade_{g.pk}"])
            for g in self.grades if self.cleaned_data.get(f"grade_{g.pk}")])
        instance.save()


class LayerEggInspectionForm(RearingForm):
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
    class Meta:
        model = LayerEggPacking
        fields = ["date", "farm", "grade", "pack_unit", "packs", "material_item", "material_qty", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        from inventory.models import Item
        self.fields["farm"].queryset = scoped_farms(user).filter(is_active=True) if user is not None \
            else LayerFarm.objects.filter(is_active=True)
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

    class Meta:
        model = LayerEggSale
        fields = ["date", "farm", "customer", "order", "freight_type", "freight_amount", "vehicle", "driver",
                  "hold_override_reason", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["farm"].queryset = scoped_farms(user).filter(is_active=True) if user is not None \
            else LayerFarm.objects.filter(is_active=True)
        self.fields["customer"].queryset = _customers()
        orders = LayerSalesOrder.objects.filter(status=WorkflowDocument.POSTED).select_related("customer")
        if user is not None:
            orders = scope(user, orders, "farm__branch_id")
        self.fields["order"].queryset = orders
        self.fields["order"].required = False
        self.fields["order"].label_from_instance = lambda o: f"{o.order_no} - {o.customer.name} ({o.date:%d-%b-%Y})"
        self.fields["hold_override_reason"].label = "Reason to sell during an egg-withdrawal period"
        self.fields["freight_amount"].label = "Freight"
        for name in ("freight_type", "freight_amount"):             # blank means none: the model's defaults apply
            self.fields[name].required = False
        existing = {l.grade_id: l for l in self.instance.lines.all()} if self.instance.pk else {}
        prefill = {}
        order_id = self.initial.get("order")
        if not self.instance.pk and order_id and str(order_id).isdigit():
            source = LayerSalesOrder.objects.filter(pk=int(order_id)).first()
            if source is not None:
                self.initial.setdefault("farm", source.farm_id)
                self.initial.setdefault("customer", source.customer_id)
                balance = {r["grade"].pk: r for r in source.balance_rows()}
                prefill = {pk: (r["balance"], r["rate"]) for pk, r in balance.items() if r["balance"]}
        self.grades = list(LayerEggGrade.objects.filter(is_active=True))
        order_fields = ["date", "farm", "customer", "order"]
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
            order_fields += [f"qty_{g.pk}", f"rate_{g.pk}", f"tax_{g.pk}"]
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
        if not self.resolved and not self.errors:
            raise ValidationError("Enter the eggs sold.")
        return data

    def save_related(self, instance):
        instance.lines.all().delete()
        for g in self.grades:
            if g.pk in self.resolved:
                qty, rate, tax = self.resolved[g.pk]
                LayerEggSaleLine.objects.create(sale=instance, grade=g, quantity=qty, rate=rate, tax_percent=tax)
        instance.recalculate()
        instance.save()


def timezone_today():
    from django.utils import timezone
    return timezone.localdate()


class LayerEggSaleReturnForm(StyledForm):
    class Meta:
        model = LayerEggSaleReturn
        fields = ["date", "sale", "reason", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        sales = LayerEggSale.objects.filter(status=WorkflowDocument.POSTED).select_related("customer", "farm")
        if user is not None:
            sales = scope(user, sales, "farm__branch_id")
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
            sold = {l.grade_id: l.quantity for l in sale.lines.all()}
            already = sale.returned_by_grade(exclude_pk=self.instance.pk)
            for g in self.grades:
                qty = self.quantities.get(g.pk)
                if not qty:
                    continue
                left = sold.get(g.pk, 0) - already.get(g.pk, 0)
                if qty > left:
                    self.add_error(f"qty_{g.pk}", f"Only {left:,} eggs of grade {g.code} can still be returned on {sale.sale_no}.")
        return data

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
        self.fields["farm"].queryset = scoped_farms(user).filter(is_active=True) if user is not None \
            else LayerFarm.objects.filter(is_active=True)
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
    class Meta:
        model = LayerFlockClosure
        fields = ["date", "flock", "reason", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        flocks = scoped_flocks(user) if user is not None else LayerFlock.objects.all()
        self.fields["flock"].queryset = flocks.exclude(status=LayerFlock.CLOSED)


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
        self.fields["flock"].queryset = scoped_flocks(user) if user is not None else LayerFlock.objects.all()
        self.fields["category"].queryset = LayerExpenseCategory.objects.filter(is_active=True)
        self.fields["payee"].label = "Paid to / bill reference"


# --------------------------------------------------------------------------
# Phase 7: movements and counts
# --------------------------------------------------------------------------
class LayerBirdTransferForm(StyledForm):
    class Meta:
        model = LayerBirdTransfer
        fields = ["date", "flock", "from_shed", "to_shed", "quantity", "reason", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        flocks = scoped_flocks(user) if user is not None else LayerFlock.objects.all()
        self.fields["flock"].queryset = flocks.filter(status=LayerFlock.ACTIVE)
        sheds = LayerShed.objects.filter(is_active=True).select_related("farm")
        self.fields["from_shed"].queryset = sheds
        self.fields["to_shed"].queryset = sheds
        self.fields["from_shed"].label = "Move from shed"
        self.fields["to_shed"].label = "Move to shed"
        self.fields["quantity"].label = "Birds moved"


class LayerEggTransferForm(StyledForm):
    class Meta:
        model = LayerEggTransfer
        fields = ["date", "from_farm", "to_farm", "ungraded_qty", "vehicle", "remarks"]
        widgets = {"date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        farms = scoped_farms(user).filter(is_active=True) if user is not None else LayerFarm.objects.filter(is_active=True)
        self.fields["from_farm"].queryset = farms
        self.fields["to_farm"].queryset = LayerFarm.objects.filter(is_active=True)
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
        self.fields["farm"].queryset = scoped_farms(user).filter(is_active=True) if user is not None \
            else LayerFarm.objects.filter(is_active=True)
        farm_id = (self.data.get("farm") if self.is_bound else None) or self.instance.farm_id \
            or (self.initial.get("farm"))
        existing = {l.item_id: l.counted_qty for l in self.instance.lines.all()} if self.instance.pk else {}
        cfg = LayerStockSettings.get_solo()
        egg_ids = set(LayerEggGrade.objects.values_list("item_id", flat=True))
        if cfg.ungraded_egg_item_id:
            egg_ids.add(cfg.ungraded_egg_item_id)
        feed_ids = set()
        if farm_id and str(farm_id).isdigit():
            feed_ids |= set(LayerFeedConsumption.objects.filter(flock__farm_id=int(farm_id)).values_list("item_id", flat=True))
            feed_ids |= set(LayerHealthEvent.objects.filter(flock__farm_id=int(farm_id)).values_list("item_id", flat=True))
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

    def save_related(self, instance):
        instance.lines.all().delete()
        for it in self.items:
            if it.pk in self.counts:
                LayerStockVerificationLine.objects.create(verification=instance, item=it, counted_qty=self.counts[it.pk])
        instance.save()


class LayerSalesOrderForm(StyledForm):
    """A customer's order: the header and, per grade, eggs ordered and an optional rate."""

    class Meta:
        model = LayerSalesOrder
        fields = ["date", "farm", "customer", "delivery_date", "remarks"]
        widgets = {"date": DateInput(), "delivery_date": DateInput(), "remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["farm"].queryset = scoped_farms(user).filter(is_active=True) if user is not None \
            else LayerFarm.objects.filter(is_active=True)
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

    def save_related(self, instance):
        instance.lines.all().delete()
        for g in self.grades:
            if g.pk in self.resolved:
                qty, rate = self.resolved[g.pk]
                LayerSalesOrderLine.objects.create(order=instance, grade=g, quantity=qty, rate=rate)
        instance.recalculate()
        instance.save()


class LayerFlockBudgetForm(StyledForm):
    class Meta:
        model = LayerFlockBudget
        fields = ["flock", "chicks", "feed", "medicine", "other", "eggs", "revenue", "remarks", "is_active"]
        widgets = {"remarks": forms.Textarea}

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        flocks = scoped_flocks(user) if user is not None else LayerFlock.objects.all()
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
        self.fields["farm"].queryset = scoped_farms(user).filter(is_active=True) if user is not None \
            else LayerFarm.objects.filter(is_active=True)
        self.fields["shed"].queryset = LayerShed.objects.filter(is_active=True).select_related("farm")
        self.fields["shed"].required = False
        self.fields["equipment_type"].label = "Type"
