"""Broiler domain — mobile API v1 resources.

Every resource is one ``register_model`` call: master/reference tables are
read-only (mobile consumes them as dropdown/picker data), while the field-data
transactions get full CRUD with cursor pagination for infinite scroll. All the
plumbing (envelope, auth, pagination, N+1-safe querysets, ``updated_since``
delta sync) comes from ``api.viewsets`` — nothing is re-implemented here.

Registered under ``/api/v1/broiler/…`` by :func:`register` (called from
``api/urls.py``).
"""
from __future__ import annotations

import json
from decimal import Decimal

from urllib.parse import quote

from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from account.templatetags.account_tags import financial_years
from api.permissions import DocumentPermission
from api.serializers import serializer_factory
from api.viewsets import V1ViewMixin, dated_filter, register_model
from api.vouchers import voucher_serializer
from Hitech_BIMS.entry_dates import date_from_query
from user.access import user_can
from user.services.list_filters import place_filter_options
from inventory.models import StockTransfer
from user.services.record_reach import records_in_reach
from user.services.scoping import farms_for
from .services.entry_diseases import clean_diseases

from .models import (
    Branch,
    BirdSale,
    BirdSalePhoto,
    BirdSaleReceipt,
    LiftingChallan,
    LiftingPhoto,
    LiftingWeighment,
    Breed,
    BreedStandard,
    BroilerBatch,
    BroilerDisease,
    BroilerFarm,
    BroilerFarmImage,
    BroilerFarmShed,
    BroilerLine,
    DailyEntry,
    DailyEntryPhoto,
    FarmCaptureFile,
    FarmerFarmSetupRequest,
    FarmLocationCapture,
    Farmer,
    FarmerGCPayment,
    FarmerGCPaymentLine,
    FarmerGroup,
    GrowingChargeScheme,
    GrowingChargeSettlement,
    MedicineVaccineEntry,
    Region,
    Supervisor,
)


def _active_batch_for_farm(farm_id):
    """The farm's current batch (open first, else latest) — mirrors the web
    ``broiler.views._active_batch_for_farm`` used by the Bird Sale form."""
    return (BroilerBatch.objects.filter(broiler_farm_id=farm_id, end_date__isnull=True)
            .order_by("-start_date", "-id").first()
            or BroilerBatch.objects.filter(broiler_farm_id=farm_id)
            .order_by("-start_date", "-id").first())


#: The web register's filter bar, answered over every sale rather than the page the phone holds.
_BIRD_SALE_FILTERS = {
    "from_date": dated_filter("date__gte"),
    "to_date": dated_filter("date__lte"),
    "branch": lambda qs, value: qs.filter(farm__branch_id=value) if value.isdigit() else qs,
}


#: The lifting register's filter bar, the same as the Bird Sale register's.
_LIFTING_FILTERS = _BIRD_SALE_FILTERS


def _branch_choices(user):
    return [{"id": b.id, "name": b.branch_name}
            for b in place_filter_options(user)["filter_branches"]]


def _farm_choices(user):
    return [{"id": f.id, "name": f.farm_name}
            for f in farms_for(user, BroilerFarm.objects.order_by("farm_name"))]


def _warehouse_choices(user):
    options = place_filter_options(user, branches=False, warehouses=True)
    return [{"id": w.id, "name": w.name} for w in options["filter_warehouses"]]


class _ListFiltersView(V1ViewMixin, APIView):
    """The years and places a register's filter offers, as the web list's bar does."""

    permission_classes = [IsAuthenticated, DocumentPermission]

    def places(self, user) -> dict:
        """``{query name: [{id, name}]}``, one list for each place box."""
        raise NotImplementedError

    def get(self, request):
        return Response({"years": financial_years(), "places": self.places(request.user)})


class BirdSaleFiltersView(_ListFiltersView):
    tab_code = "bird_sale_list"

    def places(self, user):
        return {"branch": _branch_choices(user)}


class LiftingFiltersView(_ListFiltersView):
    tab_code = "ready_bird_lifting_list"

    def places(self, user):
        return {"branch": _branch_choices(user)}


class BirdReceiptFiltersView(_ListFiltersView):
    tab_code = "bird_sale_receipt_list"

    def places(self, user):
        return {"warehouse": _warehouse_choices(user)}


class ChicksPlacementFiltersView(_ListFiltersView):
    tab_code = "chicks_placement_list"

    def places(self, user):
        return {
            "branch": _branch_choices(user),
            "farm": _farm_choices(user),
            "warehouse": _warehouse_choices(user),
        }


class _FarmEntryFiltersView(_ListFiltersView):
    """Status, Farm and Branch, the bar over the web's farm-entry registers.
    Farm itself is answered by the list's ordinary ``?farm=``."""

    def places(self, user):
        return {
            "status": [{"id": s, "name": s} for s in ("Active", "Inactive")],
            "farm": _farm_choices(user),
            "branch": _branch_choices(user),
        }


class DailyEntryFiltersView(_FarmEntryFiltersView):
    tab_code = "daily_entry_list"


class DailyEntryDiseasesView(V1ViewMixin, APIView):
    """The Disease master's names, for the Disease box on a Daily Entry.

    Offered to anyone who can use Daily Entry rather than only to those who
    can open the Disease master: a supervisor filling in the day needs the
    list to pick from, not the master's screen.
    """

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "daily_entry_list"

    def get(self, request):
        from .services.entry_diseases import disease_details

        details = disease_details()
        return Response({"diseases": [d["name"] for d in details], "details": details})


class MedicineEntryFiltersView(_FarmEntryFiltersView):
    tab_code = "medicine_entry_list"


class FarmCaptureFiltersView(_ListFiltersView):
    tab_code = "farm_location_capture_list"

    def places(self, user):
        return {"farm": _farm_choices(user), "branch": _branch_choices(user)}


class SetupRequestFiltersView(_ListFiltersView):
    """The web register narrows by branch alone."""

    tab_code = "farmer_farm_setup_request_list"

    def places(self, user):
        return {"branch": _branch_choices(user)}


_FARM_CAPTURE_FILTERS = {
    "from_date": dated_filter("date__gte"),
    "to_date": dated_filter("date__lte"),
    "branch": lambda qs, value: qs.filter(farm__branch_id=value) if value.isdigit() else qs,
}


class _FarmCaptureFiles:
    def get_queryset(self):
        return super().get_queryset().select_related("farm__farmer", "farm__branch").prefetch_related("files")


def _setup_requests_shown(user, qs):
    """The web register's rule: without Edit (a reviewer's right), only drafts,
    which anyone may finish, and one's own submissions."""
    if user_can(user, "farmer_farm_setup_request_list", "edit"):
        return qs
    return qs.filter(Q(status=FarmerFarmSetupRequest.Status.DRAFT) | Q(submitted_by=user))


class _SetupRequestFiles:
    def get_queryset(self):
        qs = _setup_requests_shown(self.request.user, super().get_queryset())
        return qs.prefetch_related("photos", "attachments", "sheds")


def _batch_status(qs, value):
    """Active is a batch still open, as the web list has it."""
    if value in ("Active", "Inactive"):
        return qs.filter(batch__end_date__isnull=value == "Active")
    return qs


_FARM_ENTRY_FILTERS = {
    "from_date": dated_filter("date__gte"),
    "to_date": dated_filter("date__lte"),
    "branch": lambda qs, value: qs.filter(farm__branch_id=value) if value.isdigit() else qs,
    "status": _batch_status,
}


def _file(key, upload, label, kind=""):
    """One stored file as the phone's card and View take it."""
    return {"id": key, "kind": kind, "label": label,
            "name": upload.name.rsplit("/", 1)[-1], "url": upload.url}


def _attached(obj):
    return [_file(f"file-{a.id}", a.file, a.caption or "Attachment")
            for a in obj.attachments.all() if a.file]


class _DailyEntryFiles:
    def get_queryset(self):
        return super().get_queryset().prefetch_related("photos", "attachments")


class _MedicineEntryFiles:
    def get_queryset(self):
        return super().get_queryset().prefetch_related("attachments")


class GCSettlementFiltersView(_ListFiltersView):
    tab_code = "gc_settlement"

    def places(self, user):
        return {"branch": _branch_choices(user)}


class GCPaymentFiltersView(_ListFiltersView):
    tab_code = "farmer_gc_payment"

    def places(self, user):
        return {"branch": _branch_choices(user)}


_GC_SETTLEMENT_FILTERS = {
    "from_date": dated_filter("gc_date__gte"),
    "to_date": dated_filter("gc_date__lte"),
    "branch": lambda qs, value: qs.filter(farm__branch_id=value) if value.isdigit() else qs,
}


def _gc_payment_branch(qs, value):
    """A payment has no branch of its own: it is found through its lines' farms."""
    return qs.filter(lines__farm__branch_id=value).distinct() if value.isdigit() else qs


_GC_PAYMENT_FILTERS = {
    "from_date": dated_filter("date__gte"),
    "to_date": dated_filter("date__lte"),
    "branch": _gc_payment_branch,
}


class GCSettlementSerializer(serializer_factory(GrowingChargeSettlement)):
    """A settlement with what the web register shows beside it."""

    closed_date = serializers.SerializerMethodField()
    start_date = serializers.SerializerMethodField()
    files = serializers.SerializerMethodField()

    def get_closed_date(self, obj):
        return timezone.localtime(obj.created_at).date().isoformat() if obj.created_at else ""

    def get_start_date(self, obj):
        placed = obj.placement_date or obj.batch.start_date
        return placed.isoformat() if placed else ""

    def get_files(self, obj):
        return _attached(obj)


class _SettlementFiles:
    def get_queryset(self):
        return super().get_queryset().prefetch_related("attachments")


class GCPaymentSerializer(voucher_serializer(FarmerGCPayment)):
    """A payment with the web register's columns, which sum up its lines."""

    farm_summary = serializers.SerializerMethodField()
    pay_type_summary = serializers.SerializerMethodField()
    mode_summary = serializers.SerializerMethodField()
    method_summary = serializers.SerializerMethodField()
    reference_summary = serializers.SerializerMethodField()
    files = serializers.SerializerMethodField()

    def _of_lines(self, obj, value):
        # Read from the lines already fetched, not one query per column.
        return obj._summary(value(line) for line in obj.lines.all())

    def get_farm_summary(self, obj):
        return self._of_lines(obj, lambda line: line.farm.farm_name)

    def get_pay_type_summary(self, obj):
        return self._of_lines(obj, lambda line: line.pay_type)

    def get_mode_summary(self, obj):
        return self._of_lines(obj, lambda line: line.mode)

    def get_method_summary(self, obj):
        return self._of_lines(
            obj, lambda line: line.pay_account.description if line.pay_account else "")

    def get_reference_summary(self, obj):
        return self._of_lines(obj, lambda line: line.reference_no)

    def get_files(self, obj):
        return _attached(obj)


class _PaymentRows:
    def get_queryset(self):
        return super().get_queryset().prefetch_related(
            "lines__farm", "lines__pay_account", "attachments")


_BIRD_RECEIPT_FILTERS = {
    "from_date": dated_filter("date__gte"),
    "to_date": dated_filter("date__lte"),
    "warehouse": lambda qs, value: qs.filter(location_id=value) if value.isdigit() else qs,
}


class _ReceiptReach:
    """Held to the user's own places, as the web receipt list is."""

    def get_queryset(self):
        return records_in_reach(self.request.user, super().get_queryset()).prefetch_related(
            "attachments")


class SupervisorSerializer(serializer_factory(Supervisor)):
    """The web picks a supervisor from the employees and copies their details."""

    name = serializers.CharField(max_length=100, required=False, allow_blank=True)

    def validate(self, attrs):
        from .views import SupervisorAPI

        employee = attrs.get("employee")
        if employee:
            copy = Supervisor()
            SupervisorAPI._apply_employee(copy, employee)
            attrs.update(name=copy.name, phone_no=copy.phone_no, address=copy.address)
        elif not (attrs.get("name") or getattr(self.instance, "name", "")):
            raise serializers.ValidationError({"employee": "Select an employee."})
        elif "name" in attrs and not attrs["name"]:
            attrs.pop("name")
        return attrs

    def save(self, **kwargs):
        saved = super().save(**kwargs)
        cache.delete("supervisor_list")
        return saved


class BroilerFarmSerializer(serializer_factory(BroilerFarm)):
    """The web's farm form files pictures of the farm; the phone sends one a save."""

    farm_picture = serializers.ImageField(write_only=True, required=False)

    def save(self, **kwargs):
        picture = self.validated_data.pop("farm_picture", None)
        farm = super().save(**kwargs)
        if picture:
            BroilerFarmImage.objects.create(farm=farm, image=picture)
        return farm


class BirdSaleReceiptSerializer(serializer_factory(BirdSaleReceipt)):
    """A receipt with what the web list shows beside it: the proof files and the
    customer's ledger balance on that date."""

    files = serializers.SerializerMethodField()
    balance = serializers.SerializerMethodField()

    def get_files(self, obj):
        return [{"id": a.id, "label": a.caption or "Payment proof",
                 "name": a.file.name.rsplit("/", 1)[-1], "url": a.file.url}
                for a in obj.attachments.all() if a.file]

    def get_balance(self, obj):
        if not obj.customer_id:
            return ""
        from purchase.templatetags.purchase_extras import indian_currency
        from sales.views import customer_balance_as_of, customer_balance_timelines

        timelines = self.context.get("balance_timelines")
        if timelines is None:
            # Worked out once for the whole page of rows.
            rows = self.parent.instance if self.parent is not None else [obj]
            timelines = self.context["balance_timelines"] = customer_balance_timelines(
                {r.customer_id for r in rows if r.customer_id})
        timeline = timelines.get(obj.customer_id)
        if timeline is None:
            return ""
        balance = customer_balance_as_of(timeline, obj.date)
        if balance["debit"]:
            return f"{indian_currency(balance['debit'])} Dr"
        return f"{indian_currency(balance['credit'])} Cr"


class _WebFilesView(V1ViewMixin, APIView):
    """Files on one record: GET lists them, POST ``files`` adds more. Both are
    answered by the web page's own view, which a subclass names."""

    permission_classes = [IsAuthenticated, DocumentPermission]
    #: Filing a paper is adding to the record, as on the website.
    document_action = "add"

    def web_view(self, pk):
        raise NotImplementedError

    def _web(self, request, pk):
        view = self.web_view(pk)
        django_request = request._request
        django_request.user = request.user
        response = view(django_request, id=pk)
        payload = json.loads(response.content or b"{}")
        if response.status_code == 403:
            raise PermissionDenied(payload.get("error") or "Not permitted.")
        if response.status_code >= 400:
            raise ValidationError(payload.get("error") or "Could not file that.")
        return Response(payload, status=response.status_code)

    def get(self, request, pk):
        return self._web(request, pk)

    def post(self, request, pk):
        return self._web(request, pk)


class BirdReceiptFilesView(_WebFilesView):
    """Payment proof on a receipt."""

    tab_code = "bird_sale_receipt_list"
    record_model = BirdSaleReceipt

    def web_view(self, pk):
        from .views import bird_sale_receipt_attachments

        return bird_sale_receipt_attachments


class GCSettlementFilesView(_WebFilesView):
    """Register scans filed against a settlement."""

    tab_code = "gc_settlement"
    record_model = GrowingChargeSettlement

    def web_view(self, pk):
        from .views import gc_settlement_attachments

        return gc_settlement_attachments


class GCPaymentFilesView(_WebFilesView):
    """Payment proof on a GC Payment voucher."""

    tab_code = "farmer_gc_payment"
    record_model = FarmerGCPayment

    def web_view(self, pk):
        from .views_gc_payment import farmer_gc_payment_attachments

        return farmer_gc_payment_attachments


class ChicksPlacementFilesView(_WebFilesView):
    """Papers on a placement, which is a stock transfer; only a placement is
    reached through here."""

    tab_code = "chicks_placement_list"
    record_model = StockTransfer

    def web_view(self, pk):
        from inventory.views import _is_placement, stock_transfer_attachments

        transfer = StockTransfer.objects.filter(pk=pk).first()
        if transfer is None or not _is_placement(transfer):
            raise NotFound("Placement not found.")
        return stock_transfer_attachments


class DailyEntryFilesView(_WebFilesView):
    """Proof filed against a day's entry."""

    tab_code = "daily_entry_list"
    record_model = DailyEntry

    def web_view(self, pk):
        from .views import daily_entry_attachments

        return daily_entry_attachments


class MedicineEntryFilesView(_WebFilesView):
    """Proof filed against a medicine or vaccine entry."""

    tab_code = "medicine_entry_list"
    record_model = MedicineVaccineEntry

    def web_view(self, pk):
        from .views import medicine_entry_attachments

        return medicine_entry_attachments


class SetupRequestFilesView(_WebFilesView):
    """Proof filed against a new farm setup request."""

    tab_code = "farmer_farm_setup_request_list"
    record_model = FarmerFarmSetupRequest

    def web_view(self, pk):
        from .views import farmer_farm_setup_request_attachments

        shown = _setup_requests_shown(self.request.user, FarmerFarmSetupRequest.objects.all())
        if not shown.filter(pk=pk).exists():
            raise NotFound("Record not found.")
        return farmer_farm_setup_request_attachments


class BirdSaleSerializer(serializer_factory(BirdSale)):
    """Bird Sale write logic identical to the web form: the buyer is derived
    from the chosen farm, never trusted from the client.

    * batch  → the one chosen, checked against the farm; else its open batch
    * farmer → the farm's owner (a Farmer Sale is that farmer buying back)
    * customer required for a Customer Sale; farmer must exist for a Farmer Sale

    ``avg_weight``/``amount``/``sale_no`` stay server-computed in ``Model.save``.
    """

    #: The lifting's uploaded pictures (the web list's Attachments), as the phone's card and View show them.
    files = serializers.SerializerMethodField()

    def get_files(self, obj):
        return [{"id": p.id, "kind": p.kind, "label": str(p.get_kind_display()), "url": p.image.url}
                for p in obj.photos.all() if p.image]

    def validate(self, attrs):
        from .views import _resolve_batch

        attrs = super().validate(attrs)
        instance = self.instance
        farm = attrs.get("farm") or getattr(instance, "farm", None)
        sale_type = attrs.get("sale_type") or getattr(instance, "sale_type", "customer")

        # Is this write deciding the shape of the sale, or touching something
        # else about one that already exists?
        #
        # A partial update naming neither the farm nor the kind of sale — a
        # phone stamping where the lifting happened, say — must not go through
        # the derivation below. _resolve_batch would hand back the farm's
        # *currently* open flock, so patching a sale's location in October
        # would quietly re-file an August lifting against whatever is on the
        # farm now: the birds would come off the wrong flock and no one would
        # have asked for it.
        deciding = instance is None or "farm" in attrs or "sale_type" in attrs

        if farm is not None and deciding:
            # The client's choice is honoured but not trusted: _resolve_batch
            # only accepts a batch belonging to this farm, and falls back to
            # the farm's open one otherwise. Overriding it unconditionally —
            # which this did — silently posted a two-flock farm's sale against
            # whichever batch the server picked, discarding the answer the form
            # had just asked for.
            chosen = attrs.get("batch")
            attrs["batch"] = _resolve_batch(farm.id, chosen.id if chosen else None)
            if sale_type == "farmer":
                attrs["farmer"] = farm.farmer
                attrs["customer"] = None
            else:
                attrs["farmer"] = None

        # The buyer as this write leaves it: what it sets, or failing that what
        # is already on the record. Read off `attrs` alone, a PATCH that did
        # not mention the customer was refused for not having one — which is
        # how "Customer is required for a Customer Sale" came back at a phone
        # trying to save nothing but a pair of coordinates.
        customer = attrs.get("customer", getattr(instance, "customer", None))
        farmer = attrs.get("farmer", getattr(instance, "farmer", None))

        if sale_type == "customer" and not customer:
            raise serializers.ValidationError({"customer": "Customer is required for a Customer Sale."})
        if sale_type == "farmer" and not farmer:
            raise serializers.ValidationError(
                {"farmer": "The selected farm has no farmer on record — pick a different farm."}
            )

        # Lifting supervisor: an employee picked from the list, or a name typed by hand — never both, as on
        # the web form (broiler.views, where a typed name is kept only when nobody was picked).
        if "lifting_supervisor" in attrs or "lifting_supervisor_other" in attrs:
            picked = attrs.get("lifting_supervisor", getattr(instance, "lifting_supervisor", None))
            typed = attrs.get("lifting_supervisor_other", getattr(instance, "lifting_supervisor_other", "")) or ""
            attrs["lifting_supervisor_other"] = "" if picked else typed.strip()[:100]
        return attrs

    #: Set when the sale is raised from a posted Lifting Challan: the challan's birds then
    #: count through this sale instead of directly, so the flock is reduced once.
    challan = serializers.PrimaryKeyRelatedField(
        queryset=LiftingChallan.objects.all(), write_only=True, required=False, allow_null=True)

    def create(self, validated_data):
        from django.core.exceptions import ValidationError as DjangoValidationError
        from django.db import transaction
        from .services.lifting import link_bird_sale

        challan = validated_data.pop("challan", None)
        request = self.context.get("request")
        if request is not None and not validated_data.get("entry_by"):
            validated_data["entry_by"] = request.user
        with transaction.atomic():
            sale = super().create(validated_data)
            if challan is not None:
                try:
                    link_bird_sale(challan, sale, getattr(request, "user", None))
                except DjangoValidationError as exc:
                    raise serializers.ValidationError({"challan": exc.messages[0]})
        return sale


class BirdSalePhotoSerializer(serializer_factory(BirdSalePhoto)):
    """Photo evidence of a lifting — truck, birds, weighbridge slip.

    Same cap rule and same reason as ``DailyEntryPhotoSerializer``: the phone
    counts what is on its own screen, which is not what the server holds if the
    lifting was photographed from two devices or a retry re-sent a set that had
    already landed.
    """

    def validate(self, attrs):
        attrs = super().validate(attrs)
        sale = attrs.get("sale") or getattr(self.instance, "sale", None)
        kind = attrs.get("kind") or getattr(self.instance, "kind", None)
        if sale is not None and kind:
            existing = BirdSalePhoto.objects.filter(sale=sale, kind=kind)
            if self.instance is not None:
                existing = existing.exclude(pk=self.instance.pk)
            if existing.count() >= BirdSalePhoto.MAX_PER_KIND:
                raise serializers.ValidationError({
                    "image": (
                        f"This sale already has {BirdSalePhoto.MAX_PER_KIND} "
                        f"{kind} photos, which is the limit."
                    )
                })
        return attrs


class DailyEntryPhotoSerializer(serializer_factory(DailyEntryPhoto)):
    """Extra photo evidence on a Daily Entry.

    The per-category cap is enforced here rather than left to the client: the
    phone counts what it has on screen, which is not what the server has if the
    same entry was photographed from two devices, or if a retry re-sent a batch
    that had already landed.
    """

    def validate(self, attrs):
        attrs = super().validate(attrs)
        entry = attrs.get("entry") or getattr(self.instance, "entry", None)
        kind = attrs.get("kind") or getattr(self.instance, "kind", None)
        if entry is not None and kind:
            existing = DailyEntryPhoto.objects.filter(entry=entry, kind=kind)
            if self.instance is not None:
                existing = existing.exclude(pk=self.instance.pk)
            if existing.count() >= DailyEntryPhoto.MAX_PER_KIND:
                raise serializers.ValidationError({
                    "image": (
                        f"This entry already has {DailyEntryPhoto.MAX_PER_KIND} "
                        f"{kind} photos, which is the limit."
                    )
                })
        return attrs


class DailyEntryDeleteRules:
    """Deleting from the phone: closed batches and newest-first, as on the web,
    and the farm's stored stock restated afterwards."""

    def perform_destroy(self, instance):
        from django.db import transaction

        from .services.daily_entry_rules import delete_entries, delete_refusal

        with transaction.atomic():
            refusal = delete_refusal(instance)
            if refusal:
                raise serializers.ValidationError(refusal)
            delete_entries([instance])


class DailyEntrySerializer(serializer_factory(DailyEntry)):
    """Daily Entry write logic identical to the web form's
    ``broiler.views._apply_daily_entry_row``: the batch, the birds' age and the
    running feed stock are all derived server-side, never trusted from (or
    expected from) the client.

    ``age_days``, ``feed_1_stock`` and ``feed_2_stock`` are ``editable=False``,
    so DRF never accepts them from the request and they would otherwise save as
    0. That matters well beyond the one row: ``DailyEntry.previous_stock``
    chains each entry's opening balance off the previous entry's closing
    balance, so a single zeroed row silently corrupts the feed-stock ledger for
    every later entry on that farm.

    After the write, the affected feed items' whole chain is recomputed — an
    edit to a row's date, quantity or feed item changes the opening balance of
    every row after it (same reason the web form calls it).
    """

    #: The day's photographs and any proof attached, as the web list's two columns.
    files = serializers.SerializerMethodField()

    def get_files(self, obj):
        from .views import _daily_entry_photos

        photos = [{"id": f"photo-{i}", "kind": p["kind"], "label": p["label"],
                   "name": p["url"].split("?")[0].rsplit("/", 1)[-1], "url": p["url"]}
                  for i, p in enumerate(_daily_entry_photos(obj))]
        return photos + _attached(obj)

    #: Every field a rule reads, so the check sees the row as it would be saved.
    _RULE_FIELDS = ("farm", "batch", "date", "mortality", "culls", "feed_1",
                    "feed_1_qty", "feed_2", "feed_2_qty", "avg_weight_gms")

    def validate(self, attrs):
        from .views import _open_batches_for_farm, _resolve_batch

        attrs = super().validate(attrs)
        self._already_filed, self._take_phone_figures = None, False
        # How far from the farm is worked out here, never taken from the client.
        for derived in ("distance_from_farm_m", "away_from_farm", "gps_reason"):
            attrs.pop(derived, None)
        self._gps_verdict = None
        # One tidy, comma-separated string whichever way the names arrive.
        if "diseases" in attrs:
            attrs["diseases"] = clean_diseases(attrs["diseases"])
        if "disease_remarks" in attrs:
            attrs["disease_remarks"] = (attrs["disease_remarks"] or "").strip()[:255]

        farm = attrs.get("farm") or getattr(self.instance, "farm", None)
        if farm is not None:
            self._require_farm(farm)
            # The chosen batch, checked against the farm, falling back to the
            # farm's active one — the web form's rule. Overriding with the
            # active batch unconditionally meant a supervisor who picked one of
            # two open flocks had the entry filed against the other.
            chosen = attrs.get("batch") or getattr(self.instance, "batch", None)
            if (chosen is None and self.instance is None
                    and _open_batches_for_farm(farm.id).count() > 1):
                raise serializers.ValidationError(
                    {"non_field_errors": [
                        "This farm has more than one open batch. Choose the batch."]})
            if self.instance is not None and "batch" not in attrs and farm == self.instance.farm:
                attrs["batch"] = self.instance.batch      # unnamed, so unchanged
            else:
                attrs["batch"] = _resolve_batch(farm.id, chosen.id if chosen else None)

        # A day that is already recorded is not a second record to add. Only on
        # create: an edit is somebody deliberately changing a row they can
        # already see, which is the opposite situation.
        existing = None
        if self.instance is None:
            existing = self._filed_already(attrs)
        if existing is not None:
            self._already_filed = existing
            if not self._take_phone_figures:
                return attrs                    # the same figures: nothing to do

        self._check_geofence(attrs, existing)

        # DRF does not run Model.clean, so the same guards are called here. Both
        # doors have to be shut: the phone posts through this serializer and the
        # web form through full_clean, and a rule enforced on one of them is a
        # rule the other route walks straight past.
        self._check_rules(attrs, existing or self.instance)
        return attrs

    def _check_geofence(self, attrs, existing):
        """Where the entry is being made from — see services.entry_geofence.

        Judged on a new entry, when the farm changes, or when a position comes
        with the edit; an edit that brings none is left as it was saved.
        """
        from .services.entry_geofence import GeofenceRefused, apply_to_entry, log_refusal

        request = self.context.get("request")
        farm = attrs.get("farm") or getattr(self.instance, "farm", None)
        if request is None or farm is None:
            return
        saved = self.instance or existing
        sent = (attrs.get("entry_latitude") is not None
                and attrs.get("entry_longitude") is not None)
        if not (saved is None or sent or farm != saved.farm):
            return
        probe = DailyEntry()
        raw = getattr(self, "initial_data", {}) or {}
        headers = request.headers
        try:
            apply_to_entry(
                probe, request.user, farm,
                attrs.get("entry_latitude"), attrs.get("entry_longitude"),
                accuracy=attrs.get("entry_accuracy_m"),
                captured_at=attrs.get("entry_position_at"),
                device=raw.get("entry_device") or headers.get("X-Device-Id")
                or headers.get("User-Agent", ""),
                mocked=str(raw.get("entry_mocked", "")).lower() in ("1", "true"),
                transaction_id=headers.get("Idempotency-Key"),
                offline=headers.get("X-Sync-Origin") == "offline-queue",
                source="phone")
        except GeofenceRefused as error:
            # Not inside a transaction here, so the refused attempt is kept.
            log_refusal(error)
            raise serializers.ValidationError({"non_field_errors": error.messages})
        verdict = getattr(probe, "_gps_verdict", None)
        if verdict is not None:
            self._gps_verdict = verdict
            attrs["distance_from_farm_m"] = probe.distance_from_farm_m
            attrs["away_from_farm"] = probe.away_from_farm
            attrs["gps_reason"] = probe.gps_reason

    def _require_farm(self, farm):
        """The same farm limit the web forms apply."""
        from user.services.scoping import farms_for

        request = self.context.get("request")
        if request is not None and not farms_for(
                request.user, BroilerFarm.objects.all()).filter(id=farm.id).exists():
            raise serializers.ValidationError(
                {"farm": ["You do not have access to this farm."]})

    def _filed_already(self, attrs):
        """The entry already saved for this flock and day, if there is one.

        Different figures are handed back to the phone as a conflict, to be
        decided. The same figures need no second row. A second row for the day
        is never made: it counted the deaths and the feed twice.
        """
        from api.sync import check_daily_entry_conflict, wants_override

        farm, batch, on = attrs.get("farm"), attrs.get("batch"), attrs.get("date")
        if not (farm and on):
            return None
        existing = DailyEntry.objects.filter(farm=farm, date=on, batch=batch).first()
        if existing is None:
            return None
        raw = getattr(self, "initial_data", {}) or {}
        payload = {**raw, **attrs}
        if wants_override(payload):
            # "Accept mine": their figures replace the saved ones, which is an
            # edit and needs the right to edit.
            self._require_edit_right()
            self._take_phone_figures = True
            return existing
        conflict = check_daily_entry_conflict(payload, existing)
        if conflict:
            raise conflict
        return existing

    def _require_edit_right(self):
        from user.access import user_can
        from user.services.mobile_access import mobile_can

        request = self.context.get("request")
        if request is None:
            return
        if not (user_can(request.user, "daily_entry_list", "edit")
                and mobile_can(request.user, "daily_entry_list", "edit")):
            raise serializers.ValidationError({"non_field_errors": [
                "This day is already recorded, and replacing it needs the right "
                "to edit Daily Entry. Ask the office to correct it."]})

    def _check_rules(self, attrs, saved):
        from .services.daily_entry_rules import entry_errors, saved_version

        values = {}
        for name in self._RULE_FIELDS:
            if name in attrs:
                values[name] = attrs[name]
            elif saved is not None:
                values[name] = getattr(saved, name)
        probe = DailyEntry(**{k: v for k, v in values.items() if v is not None})
        probe.pk = saved.pk if saved is not None else None
        if not (probe.farm_id and probe.date):
            return
        old = saved_version(probe)
        short = probe.feed_shortfalls()
        errors = entry_errors(probe, old, later_feed=not short)
        if errors:
            raise serializers.ValidationError({"non_field_errors": errors})
        if short:
            raise serializers.ValidationError({
                "feed_1_qty": [
                    f"{item}: only {available} kg is at this farm, and this "
                    f"entry feeds {qty}."
                    for item, qty, available in short
                ]
            })

    def _current(self, validated_data, name, default=None):
        """Field value for this write: the incoming value when supplied,
        otherwise the instance's existing one (PATCH sends partial data)."""
        if name in validated_data:
            return validated_data[name]
        return getattr(self.instance, name, default) if self.instance else default

    def _apply_derived(self, validated_data):
        from .views import _placement_date

        entry_date = self._current(validated_data, "date") or timezone.localdate()
        batch = self._current(validated_data, "batch")
        farm = self._current(validated_data, "farm")
        farm_id = farm.id if farm else None

        # Placement day is Age 0; the first entry day (the day after placement)
        # is Age 1 — same rule as the web form, and the same *source* for the
        # placement day. Reading `batch.start_date` here was the drift: a batch
        # created from a chicks placement leaves it blank, so every entry the
        # phone saved for such a flock stored age 0 while the ERP showed its
        # real age. `_placement_date` falls back to the placement transfer.
        placed_on = _placement_date(batch)
        validated_data["age_days"] = (
            max((entry_date - placed_on).days, 0) if placed_on else 0)

        # An existing row must exclude itself from its own "previous" lookup;
        # a new row has no pk to compare against yet.
        before_id = self.instance.pk if self.instance else None
        for slot in ("feed_1", "feed_2"):
            item = self._current(validated_data, slot)
            qty = self._current(validated_data, f"{slot}_qty") or Decimal("0")
            if item:
                prev = DailyEntry.previous_stock(farm_id, item.id, entry_date, before_id)
                validated_data[f"{slot}_stock"] = Decimal(str(prev)) - Decimal(str(qty))
            else:
                validated_data[f"{slot}_stock"] = Decimal("0")
        return validated_data

    def _recompute_chains(self, instance):
        from .views import _recompute_stock_chain

        _recompute_stock_chain(instance.farm_id, instance.feed_1_id)
        _recompute_stock_chain(instance.farm_id, instance.feed_2_id)

    def create(self, validated_data):
        existing = getattr(self, "_already_filed", None)
        if existing is not None:
            if not self._take_phone_figures:
                return existing
            self.instance = existing
            try:
                return self.update(existing, validated_data)
            finally:
                self.instance = None
        request = self.context.get("request")
        if request is not None and not validated_data.get("entry_by"):
            validated_data["entry_by"] = request.user
        instance = super().create(self._apply_derived(validated_data))
        self._keep_gps_evidence(instance)
        self._recompute_chains(instance)
        return instance

    def _keep_gps_evidence(self, instance):
        from .services.entry_geofence import write_audit

        instance._gps_verdict = getattr(self, "_gps_verdict", None)
        write_audit(instance)

    def update(self, instance, validated_data):
        # Capture the pre-edit items too: moving a row off a feed item still
        # changes that item's chain for every row that followed it.
        previous_items = (instance.feed_1_id, instance.feed_2_id)
        previous_farm_id = instance.farm_id
        instance = super().update(instance, self._apply_derived(validated_data))
        self._keep_gps_evidence(instance)
        self._recompute_chains(instance)

        from .views import _recompute_stock_chain

        for item_id in previous_items:
            if item_id and item_id not in (instance.feed_1_id, instance.feed_2_id):
                _recompute_stock_chain(previous_farm_id, item_id)
        return instance


class MedicineVaccineEntrySerializer(serializer_factory(MedicineVaccineEntry)):
    """The Daily Entry treatment applied to Medicine/Vaccine Consumption.

    Same shape, same trap: ``age_days`` and ``stock`` are ``editable=False``,
    so DRF never takes them from the request and they save as 0 unless derived
    here — and ``MedicineVaccineEntry.previous_stock`` chains each row's
    opening balance off the previous row's closing balance, so one zeroed row
    corrupts that item's ledger at that farm from then on.

    New records normally arrive at ``/broiler/medicine-entries/save``, which
    runs the web view itself. This covers the other door: correcting one saved
    line through the generic resource route.
    """

    files = serializers.SerializerMethodField()

    def get_files(self, obj):
        return _attached(obj)

    def validate(self, attrs):
        from .views import _resolve_batch

        attrs = super().validate(attrs)
        farm = attrs.get("farm") or getattr(self.instance, "farm", None)
        if farm is not None:
            chosen = attrs.get("batch") or getattr(self.instance, "batch", None)
            attrs["batch"] = _resolve_batch(farm.id, chosen.id if chosen else None)

        # A day that is already recorded, with different figures, is not a
        # correction to apply — it is two people's counts of the same shed. Only
        # on create: an edit is somebody deliberately changing a row they can
        # already see, which is the opposite situation.
        if self.instance is None:
            self._raise_if_conflicting(attrs)
            self._check_geofence(farm)
        return attrs

    def _check_geofence(self, farm):
        """Where it is being made from — only when the company has Medicine &
        Vaccine under the GPS rule. The phone's position comes in the body but
        is kept only on the audit record, not on the entry."""
        from django.utils.dateparse import parse_datetime
        from .services.entry_geofence import GeofenceRefused, check_transaction, log_refusal

        request = self.context.get("request")
        if request is None or farm is None:
            return
        raw = getattr(self, "initial_data", {}) or {}
        taken = parse_datetime(str(raw.get("entry_position_at") or ""))
        if taken is not None and timezone.is_naive(taken):
            taken = timezone.make_aware(taken)
        headers = request.headers
        try:
            self._gps_verdict = check_transaction(
                "medicine_entry", request.user, farm,
                raw.get("entry_latitude"), raw.get("entry_longitude"),
                accuracy=raw.get("entry_accuracy_m"), captured_at=taken,
                device=raw.get("entry_device") or headers.get("X-Device-Id")
                or headers.get("User-Agent", ""),
                mocked=str(raw.get("entry_mocked", "")).lower() in ("1", "true"),
                transaction_id=headers.get("Idempotency-Key"),
                offline=headers.get("X-Sync-Origin") == "offline-queue", source="phone")
        except GeofenceRefused as error:
            log_refusal(error)
            raise serializers.ValidationError({"non_field_errors": error.messages})

    def _raise_if_conflicting(self, attrs):
        """Refuse to overwrite a day somebody else has already filed.

        A supervisor records ten dead birds in Shed 2 on the 8th; by the time
        their phone finds signal the office has entered seven for the same day.
        Taking the newer one means taking whichever handset found signal last,
        and losing a real number without telling anybody. The phone is handed
        both figures instead (see api/sync.py).
        """
        from api.sync import check_daily_entry_conflict

        farm = attrs.get("farm")
        batch = attrs.get("batch")
        on = attrs.get("date")
        if not (farm and on):
            return
        existing = DailyEntry.objects.filter(farm=farm, date=on, batch=batch).first()
        raw = getattr(self, "initial_data", {}) or {}
        conflict = check_daily_entry_conflict({**raw, **attrs}, existing)
        if conflict:
            raise conflict

    def _apply_derived(self, validated_data):
        from .views import _placement_date

        def current(name, default=None):
            if name in validated_data:
                return validated_data[name]
            return getattr(self.instance, name, default) if self.instance else default

        entry_date = current("date") or timezone.localdate()
        farm, item = current("farm"), current("item")
        placed_on = _placement_date(current("batch"))
        validated_data["age_days"] = (
            max((entry_date - placed_on).days, 0) if placed_on else 0)

        before_id = self.instance.pk if self.instance else None
        qty = current("qty") or Decimal("0")
        prev = MedicineVaccineEntry.previous_stock(
            farm.id if farm else None, item.id if item else None, entry_date, before_id)
        validated_data["stock"] = Decimal(str(prev)) - Decimal(str(qty))
        return validated_data

    def _recompute(self, farm_id, item_id):
        from .views import _recompute_medicine_stock_chain

        _recompute_medicine_stock_chain(farm_id, item_id)

    def create(self, validated_data):
        request = self.context.get("request")
        if request is not None and not validated_data.get("entry_by"):
            validated_data["entry_by"] = request.user
        instance = super().create(self._apply_derived(validated_data))
        from .services.entry_geofence import write_audit
        write_audit(instance, getattr(self, "_gps_verdict", None))
        self._recompute(instance.farm_id, instance.item_id)
        return instance

    def update(self, instance, validated_data):
        # Moving a row onto a different item still changes the old item's
        # chain for every row that followed it.
        was = (instance.farm_id, instance.item_id)
        instance = super().update(instance, self._apply_derived(validated_data))
        self._recompute(instance.farm_id, instance.item_id)
        if was != (instance.farm_id, instance.item_id):
            self._recompute(*was)
        return instance


class FarmLocationCaptureSerializer(serializer_factory(FarmLocationCapture)):
    """A capture as the phone's register and form want it.

    ``farmer`` is a property reading through to ``farm.farmer`` — the model
    deliberately does not store its own copy, so a farm changing hands cannot
    leave a capture pointing at the wrong person. It is surfaced here because
    the form shows it, and a per-row lookup to rebuild it would be one request
    per line of the register.

    Attachments come as a list rather than a count: the form has to show which
    slots are already filled, and "3 files" does not say whether the PAN card
    is one of them.
    """

    farmer_label = serializers.SerializerMethodField()
    branch_label = serializers.SerializerMethodField()
    files = serializers.SerializerMethodField()

    def get_branch_label(self, obj) -> str:
        branch = obj.farm.branch if obj.farm_id else None
        return branch.branch_name if branch else ""

    def get_farmer_label(self, obj) -> str:
        farmer = obj.farmer
        return farmer.farmer_name if farmer else ""

    def get_files(self, obj) -> list:
        return [{
            "id": f.id,
            "kind": f.kind,
            "label": f.get_kind_display(),
            "name": f.file.name.rsplit("/", 1)[-1] if f.file else "",
            "url": f.file.url if f.file else "",
        } for f in obj.files.all()]


class FarmerFarmSetupRequestSerializer(serializer_factory(FarmerFarmSetupRequest)):
    """A setup request as the phone's register and form want it.

    ``sheds`` comes as its own list, the same shape the web form's detail API
    returns, so the mobile screen's row/area UI can be rebuilt from a saved
    draft exactly as it was left — the child rows are not a `__all__` field
    (they're a reverse FK, not a column on this model) and need surfacing the
    same way ``FarmLocationCaptureSerializer.files`` surfaces its own children.
    """

    sheds = serializers.SerializerMethodField()
    #: The farm pictures taken on the form, and anything attached since.
    files = serializers.SerializerMethodField()

    def get_files(self, obj) -> list:
        return [_file(f"photo-{p.id}", p.photo, "Farm Picture", "photo")
                for p in obj.photos.all() if p.photo] + _attached(obj)

    def get_sheds(self, obj) -> list:
        return [{
            "id": s.id,
            "length": str(s.length) if s.length is not None else "",
            "width": str(s.width) if s.width is not None else "",
        } for s in obj.sheds.all()]


class ReverseGeocodeView(V1ViewMixin, APIView):
    """GET /api/v1/geo/reverse?lat=&lon= — a pin as an address.

    Proxied rather than called from the device. Nominatim refuses a request
    with no User-Agent (403), which is exactly what React Native's fetch sends,
    so the phone's Farm Location Capture silently got no address while the ERP
    — a browser, which always sends one — filled it in. Going through the
    server also means both clients read the same reply the same way.

    A failure is an empty answer, never an error: the coordinates are the
    record and the address is a convenience on top, so a capture taken where
    the lookup times out still saves the pin it has.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        import json
        from urllib.error import URLError
        from urllib.request import Request, urlopen

        lat = request.query_params.get("lat")
        lon = request.query_params.get("lon")
        if not lat or not lon:
            return Response({"display": "", "state": "", "district": "", "area": ""})

        cache_key = f"geo:reverse:{lat}:{lon}"
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached)

        url = ("https://nominatim.openstreetmap.org/reverse?format=jsonv2"
               f"&lat={quote(str(lat))}&lon={quote(str(lon))}"
               "&zoom=18&addressdetails=1")
        # Nominatim's usage policy wants an identifying User-Agent; without one
        # it answers 403 rather than an address.
        req = Request(url, headers={
            "User-Agent": "HitechBIMS/1.0 (+farm location capture)",
            "Accept": "application/json",
        })
        try:
            with urlopen(req, timeout=8) as resp:
                data = json.load(resp)
        except (URLError, ValueError, TimeoutError, OSError):
            return Response({"display": "", "state": "", "district": "", "area": ""})

        a = data.get("address") or {}
        first = lambda *keys: next((a[k] for k in keys if a.get(k)), "")
        place = {
            "display": data.get("display_name") or "",
            "state": first("state"),
            "district": first("state_district", "county", "district"),
            "area": first("suburb", "village", "town", "city_district",
                          "neighbourhood", "hamlet", "city"),
        }
        # The same pin resolves to the same place; a day is generous and keeps
        # a supervisor re-reading their location off Nominatim entirely.
        cache.set(cache_key, place, 60 * 60 * 24)
        return Response(place)


class ReceiptLookupView(V1ViewMixin, APIView):
    """GET /api/v1/broiler/receipt-lookup — what the Bird Receipt form asks for.

    Two answers in one call because the form needs both the moment a party is
    chosen: the outstanding ledger balance, and which Bank/Cash codes the
    payment mode allows. Both delegate to the web form's own helpers so the
    phone and the ERP agree on the figure and the shortlist.

    Called with no party it still answers with the modes and their codes, which
    is what the form needs to populate its pickers before anything is chosen.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from account.services.bank_cash import (active_payment_modes,
                                                bank_cash_accounts, payment_mode_map)

        from .views import bird_sale_receipt_balance_lookup

        q = request.query_params
        balance = "0"
        if q.get("customer") or q.get("farmer"):
            # Reuse the web view rather than restate the rollup: a customer
            # receipt shows the whole customer ledger, a farmer receipt the
            # cost-centre balance, and that distinction is easy to lose.
            import json as _json
            balance = _json.loads(
                bird_sale_receipt_balance_lookup(request).content).get("balance", "0")

        return Response({
            "balance": balance,
            "modes": list(active_payment_modes("receipt")),
            "mode_codes": payment_mode_map("receipt"),
            "accounts": [{"id": a.id, "label": str(a)} for a in bank_cash_accounts()],
        })


class BatchShedLookupView(V1ViewMixin, APIView):
    """GET /api/v1/broiler/batch-sheds?farm=<id> — the Shed / Unit picker.

    A batch is housed in one shed and a shed holds one open batch, so the
    picker has to know which units of the chosen farm are already taken. That
    rule is the create endpoint's, not the picker's, so both read it from the
    same helper: a phone offering a unit the save would refuse is worse than
    offering none.

    Farm-scoped rather than "every shed, filter on the client": a farm's sheds
    are what the form asks for, and shipping the whole estate to filter it on
    the phone is a list that grows without bound.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .views import batch_shed_options

        farm = request.query_params.get("farm")
        # No farm chosen yet is not an error — it is the form's opening state,
        # and it answers with nothing to pick, which is exactly right.
        return Response(batch_shed_options(farm) if farm else [])


class MedicineItemLookupView(V1ViewMixin, APIView):
    """GET /api/v1/broiler/medicine-item-lookup?item=<id> — the item's
    consumption unit, for the auto-filled Unit column on the phone's
    Medicine/Vaccine Consumption form.

    Mirrors the web ``medicine_entry_item_lookup``, and reuses its label
    helper rather than formatting the UOM again: a unit that reads "ml" on
    the desktop and "MILLILITRE" on the phone is the same drift the shared
    registries exist to prevent.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from inventory.models import Item

        from .views import _uom_label

        item_id = request.query_params.get("item")
        item = Item.objects.filter(id=item_id).first() if item_id else None
        return Response({"unit": _uom_label(item.consumption_uom) if item else ""})


class MedicineStockLookupView(V1ViewMixin, APIView):
    """GET /api/v1/broiler/medicine-stock-lookup?farm=&item=&date= — the
    opening stock for that farm and item on that date.

    The closing balance of the last saved entry before the date, or 0. It is a
    running balance the server owns, not a number the client can compute, which
    is why the phone reads it rather than deriving it — the same reason the
    field is read-only on the web form.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .models import MedicineVaccineEntry

        farm_id = request.query_params.get("farm")
        item_id = request.query_params.get("item")
        raw_date = request.query_params.get("date")
        if not (farm_id and item_id and raw_date):
            return Response({"stock": "0"})
        try:
            on = timezone.datetime.fromisoformat(raw_date).date()
        except ValueError:
            return Response({"stock": "0"})
        stock = MedicineVaccineEntry.previous_stock(farm_id, int(item_id), on, None)
        return Response({"stock": str(stock)})


class BirdSaleFarmLookupView(V1ViewMixin, APIView):
    """GET /api/v1/broiler/farm-lookup?farm=<id> — the farm's active batch,
    owning farmer, batch age, and next entry date. Serves the auto-filled
    fields on the Bird Sale, Daily Entry, and Medicine Entry forms (mirrors the
    web ``bird_sale_farm_lookup`` + ``daily_entry_farm_lookup``)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        # The batch/day/age resolution is shared with the web form rather than
        # repeated here: this endpoint's own copy had drifted on all three
        # counts (age from a raw start_date, dating from the farm's last entry
        # instead of the batch's, and falling back to today rather than the day
        # after placement), so a newly placed flock reported age 0 dated today.
        from .views import _batch_options, placement_context

        farm_id = request.query_params.get("farm")
        ctx = placement_context(farm_id, request.query_params.get("date"),
                                request.query_params.get("batch"))
        batch = ctx["batch"]
        farm = (BroilerFarm.objects.filter(id=farm_id).select_related("farmer").first()
                if farm_id else None)

        return Response({
            "batch": batch.id if batch else None,
            "batch_name": batch.batch_name if batch else "",
            "batches": _batch_options(farm_id),
            "farmer": farm.farmer_id if farm else None,
            "farmer_name": farm.farmer.farmer_name if farm and farm.farmer_id else "",
            "age_days": ctx["age_days"],
            # The resolved placement, not the raw column: a batch placed by
            # stock transfer has no start_date, and sending None there is what
            # left the app computing age 0.
            "start_date": ctx["placed_on"].isoformat() if ctx["placed_on"] else None,
            "next_date": ctx["next_date"].isoformat(),
        })


class ChicksSourceListView(V1ViewMixin, APIView):
    """GET /api/v1/broiler/chicks-sources — the Chicks Placement form's
    "Source Hatchery / Supplier" picker.

    Two masters behind one control, exactly as on the web: hatcheries first,
    then suppliers, with ``id`` carrying the ``h:``/``s:`` prefix the Stock
    Transfer API splits back into the right column. Delegates to the web form's
    own ``_chicks_sources`` so the two lists, and the scoping on the supplier
    half, cannot drift apart.

    The prefixed id is a string rather than a number on purpose — the generic
    picker sends back whatever ``id`` it was given, which is what lets one
    control round-trip either kind of source.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .views import _chicks_sources

        return Response([
            {"id": s["value"], "name": s["label"], "group": s["group"],
             # Only hatcheries are mapped to a warehouse (Inventory > Office
             # Mapping); a supplier leaves From Warehouse to be picked by hand.
             "warehouse": s["warehouse_id"] or None}
            for s in _chicks_sources(request.user)
        ])


def _item_options(queryset):
    return [{"id": i.id, "item_code": i.item_code, "description": i.description}
            for i in queryset]


class ChickItemListView(V1ViewMixin, APIView):
    """GET /api/v1/broiler/chick-items — the items a placement may move.

    The same narrowing the web form applies, from the same helper: a placement
    is a stock transfer, and the full item list would offer feed and medicine
    as things to place on a farm.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .views import chick_items

        return Response(_item_options(chick_items().filter(is_active=True)))


class FeedItemListView(V1ViewMixin, APIView):
    """GET /api/v1/broiler/feed-items — the items a Daily Entry may record as feed.

    Both Feed columns pointed at the whole Item master, which offered Day Old
    Chicks as something to feed a flock. Same helper as the web form, so the
    two lists cannot drift.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .views import feed_items

        return Response(_item_options(feed_items().filter(is_active=True)))


def _refuse_farm(request):
    """A response refusing the ``farm`` asked about, or None when it is theirs."""
    from user.services.scoping import farms_for

    farm_id = (request.query_params.get("farm") or "").strip()
    if not farm_id:
        return None
    if not farm_id.isdigit():
        return Response({"error": "Choose a valid farm."}, status=400)
    if not farms_for(request.user, BroilerFarm.objects.all()).filter(id=farm_id).exists():
        return Response({"error": "You do not have access to this farm."}, status=403)
    return None


class DailyEntryLookupView(V1ViewMixin, APIView):
    """GET /api/v1/broiler/daily-entry-lookup?farm=<id>&date=<iso> — everything
    the Daily Entry form needs to advise the user: the active batch and age,
    plus the feed phase for that age, the breed-standard feed/weight targets,
    the live-bird count and the feed consumed so far.

    Separate from ``farm-lookup`` on purpose. That endpoint is shared with the
    Bird Sale and Medicine Entry forms, and this payload walks every prior
    entry of the batch to weight feed per surviving bird — cost those two
    forms have no use for.

    Delegates to ``broiler.views.daily_entry_lookup_payload``, the same
    function backing the web form, so a rule can never apply on one client and
    not the other.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .views import daily_entry_lookup_payload

        refused = _refuse_farm(request)
        if refused:
            return refused
        from .services.entry_geofence import farm_notice, farm_position_only

        if request.query_params.get("light"):
            # Just enough to list the open batches and say which day is due: the
            # phone asks this first, and only then, once a flock is settled, for
            # the heavy read (feed plan, standards, bird counts). Skipping that
            # read here is what lets the batch list appear at once.
            from .views import _batch_options, placement_context

            farm = request.query_params.get("farm")
            ctx = placement_context(farm, request.query_params.get("date"),
                                    request.query_params.get("batch"))
            batch = ctx["batch"]
            payload = {
                "batch": batch.id if batch else None,
                "batch_name": batch.batch_name if batch else "",
                "batches": _batch_options(farm),
                "next_date": ctx["next_date"].isoformat(),
            }
        else:
            payload = daily_entry_lookup_payload(
                request.query_params.get("farm"),
                request.query_params.get("date"),
                # A farm running two flocks is asked which one; without passing
                # the answer on, age, phase and standards would come back for
                # whichever batch the server picked by default.
                request.query_params.get("batch"),
            )
        payload["gps_notice"] = farm_notice(
            request.user, request.query_params.get("farm"), channel="phone")
        # False: the rule only wants the farm's own position on file, so the phone
        # neither asks for nor insists on the person's position.
        payload["gps_distance"] = not farm_position_only(request.user, "daily_entry", "phone")
        return Response(payload)


class FarmsForCaptureView(V1ViewMixin, APIView):
    """GET /api/v1/broiler/farms-for-capture?branch=<id> — a branch's farms
    that have no Farm Location Capture on record yet.

    Mirrors the web Add-Capture form's own farms queryset
    (``_capture_form_context`` in ``broiler/views.py``): a farm already
    captured drops off the "new capture" picker on both sides, since a
    second visit belongs on Edit, not a second Add.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from user.services.scoping import farms_for

        branch_id = request.query_params.get("branch")
        qs = farms_for(request.user, BroilerFarm.objects.all())
        if branch_id:
            qs = qs.filter(branch_id=branch_id)
        captured_ids = FarmLocationCapture.objects.values_list("farm_id", flat=True)
        qs = qs.exclude(id__in=captured_ids).order_by("farm_name")
        return Response([
            {"id": f.id, "farm_name": f.farm_name, "farm_code": f.farm_code} for f in qs
        ])


class DailyEntryStockLookupView(V1ViewMixin, APIView):
    """GET /api/v1/broiler/daily-entry-stock?farm=<id>&item=<id>&date=<iso> —
    opening stock for a farm+feed item on that date, i.e. the closing balance
    of the most recent entry before it (0 when there is none).

    Seeds the form's running-stock preview; the client then subtracts what is
    typed. Mirrors the web ``daily_entry_stock_lookup``.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from django.utils.dateparse import parse_date

        farm_id = request.query_params.get("farm")
        item_id = request.query_params.get("item")
        entry_date = parse_date(request.query_params.get("date") or "")
        if not farm_id or not item_id or not entry_date:
            return Response({"stock": "0"})
        refused = _refuse_farm(request)
        if refused:
            return refused
        if not str(item_id).isdigit():
            return Response({"error": "Choose a valid feed item."}, status=400)
        stock = DailyEntry.previous_stock(farm_id, int(item_id), entry_date, None)
        return Response({"stock": str(stock)})


def register(router) -> None:
    # --- Master data (full CRUD; list also serves as picker data) -------
    register_model(router, "broiler/farmer-groups", FarmerGroup,
                   search_fields=["code", "description"], ordering=["code"])
    register_model(router, "broiler/regions", Region,
                   search_fields=["code", "description"], ordering=["code"])
    register_model(router, "broiler/breeds", Breed,
                   search_fields=["code", "description"], ordering=["code"])
    register_model(router, "broiler/breed-standards", BreedStandard,
                   search_fields=["code"], ordering=["breed", "age"])
    register_model(router, "broiler/growing-charges", GrowingChargeScheme,
                   search_fields=["scheme_code", "schema_name"], ordering=["-id"])
    register_model(router, "broiler/branches", Branch,
                   search_fields=["code", "branch_name"], ordering=["branch_name"])
    register_model(router, "broiler/supervisors", Supervisor, serializer=SupervisorSerializer,
                   search_fields=["name"], ordering=["name"])
    register_model(router, "broiler/lines", BroilerLine,
                   search_fields=["code", "description"], ordering=["code"])
    register_model(router, "broiler/farmers", Farmer,
                   search_fields=["farmer_name"], ordering=["farmer_name"])
    register_model(router, "broiler/farms", BroilerFarm, serializer=BroilerFarmSerializer,
                   search_fields=["farm_name", "farm_code"], ordering=["-id"])
    register_model(router, "broiler/sheds", BroilerFarmShed,
                   search_fields=["shed_code", "shed_name"])
    register_model(router, "broiler/batches", BroilerBatch,
                   search_fields=["batch_name", "lot_no"], ordering=["-id"])
    register_model(router, "broiler/diseases", BroilerDisease,
                   search_fields=["disease_code", "disease_name"], ordering=["disease_name"])

    # Bird Category and Feed Phase Master (+ phases): see api_masters.
    from .api_masters import register_masters
    register_masters(router)

    # --- Transactions (full CRUD, cursor-paginated feeds) ---------------
    register_model(router, "broiler/daily-entries", DailyEntry,
                   serializer=DailyEntrySerializer, cursor=True,
                   search_fields=["entry_no", "remarks"], extra_filters=_FARM_ENTRY_FILTERS,
                   mixins=(DailyEntryDeleteRules, _DailyEntryFiles))
    # Extra photo evidence, one row per picture. Uploaded after the entry
    # itself, since each photo needs the entry's id to hang off.
    register_model(router, "broiler/daily-entry-photos", DailyEntryPhoto,
                   serializer=DailyEntryPhotoSerializer, ordering=["kind", "id"])
    # Creates and edits go to broiler/location-captures/save, where the web
    # form's own _save_capture places the attached files and mirrors them onto
    # the farm and farmer masters. Full CRUD is registered here anyway for the
    # register's Delete, which has to run the model's delete() — a cascade
    # would skip FarmCaptureFile.delete() and orphan the mirrored pictures.
    register_model(router, "broiler/location-captures", FarmLocationCapture,
                   serializer=FarmLocationCaptureSerializer,
                   search_fields=["capture_no", "state", "district", "area"],
                   ordering=["-date", "-id"], cursor=True,
                   extra_filters=_FARM_CAPTURE_FILTERS, mixins=(_FarmCaptureFiles,))
    register_model(router, "broiler/medicine-vaccine-entries", MedicineVaccineEntry,
                   serializer=MedicineVaccineEntrySerializer, cursor=True,
                   search_fields=["entry_no", "remarks"], extra_filters=_FARM_ENTRY_FILTERS,
                   mixins=(_MedicineEntryFiles,))
    # Creates and edits go to broiler/farmer-farm-setup-requests/save, where
    # the web form's own FarmerFarmSetupRequestAPI.post runs the draft/submit
    # rules and replaces the shed rows. Full CRUD is registered here anyway
    # for the register's list and its Delete on a draft, same reasoning as
    # broiler/location-captures above.
    register_model(router, "broiler/farmer-farm-setup-requests", FarmerFarmSetupRequest,
                   serializer=FarmerFarmSetupRequestSerializer,
                   search_fields=["request_no", "farmer_name", "farm_name"],
                   ordering=["-created_at"], cursor=True, mixins=(_SetupRequestFiles,))
    register_model(router, "broiler/bird-sales", BirdSale, serializer=BirdSaleSerializer,
                   search_fields=["sale_no", "doc_no", "vehicle", "driver"], cursor=True,
                   extra_filters=_BIRD_SALE_FILTERS)
    # Lifting evidence, one row per picture. Uploaded after the sale itself,
    # since each photo needs the sale's id to hang off.
    register_model(router, "broiler/bird-sale-photos", BirdSalePhoto,
                   serializer=BirdSalePhotoSerializer, ordering=["kind", "id"])
    # Ready Bird Lifting: the challan raised at the farm, its weighments and evidence.
    from .lifting_api import (LiftingChallanSerializer, LiftingPhotoSerializer,
                              LiftingWeighmentSerializer, _ChallanActions, _WeighmentRecompute)
    register_model(router, "broiler/lifting-challans", LiftingChallan, serializer=LiftingChallanSerializer,
                   search_fields=["challan_no", "vehicle", "driver", "farm__farm_name", "customer__name"],
                   cursor=True, mixins=(_ChallanActions,), extra_filters=_LIFTING_FILTERS)
    register_model(router, "broiler/lifting-weighments", LiftingWeighment,
                   serializer=LiftingWeighmentSerializer, ordering=["serial"], mixins=(_WeighmentRecompute,))
    register_model(router, "broiler/lifting-photos", LiftingPhoto,
                   serializer=LiftingPhotoSerializer, ordering=["kind", "id"])
    register_model(router, "broiler/bird-sale-receipts", BirdSaleReceipt, cursor=True,
                   serializer=BirdSaleReceiptSerializer, mixins=(_ReceiptReach,),
                   extra_filters=_BIRD_RECEIPT_FILTERS,
                   search_fields=["receipt_no", "reference_no", "customer__name",
                                  "farmer__farmer_name"])

    # --- Growing-charge settlement / batch closing (read-only) ----------
    register_model(router, "broiler/gc-settlements", GrowingChargeSettlement, read_only=True,
                   serializer=GCSettlementSerializer, mixins=(_SettlementFiles,),
                   extra_filters=_GC_SETTLEMENT_FILTERS,
                   search_fields=["settlement_code", "farm__farm_name", "batch__batch_name",
                                  "grade"],
                   ordering=["-gc_date", "-id"])
    # Money paid to farmers against their growing charges: a voucher with one line per farmer.
    register_model(router, "broiler/gc-payments", FarmerGCPayment, read_only=True,
                   serializer=GCPaymentSerializer, mixins=(_PaymentRows,),
                   extra_filters=_GC_PAYMENT_FILTERS,
                   search_fields=["payment_no", "narration", "lines__farm__farm_name",
                                  "lines__reference_no"],
                   ordering=["-date", "-id"])
    register_model(router, "broiler/gc-payment-lines", FarmerGCPaymentLine, read_only=True)
