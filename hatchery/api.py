"""Hatchery domain — mobile API v1 resources.

Same one-line pattern as ``broiler/api.py``. Parent transactions are full-CRUD
cursor feeds; their line-item tables are registered as their own resources and
filtered from the client with the base layer's generic ``?<fk>=<id>`` filter
(e.g. ``/api/v1/hatchery/egg-purchase-items?egg_purchase=42``), so no bespoke
nested serializers are needed for a first release.

Registered under ``/api/v1/hatchery/…`` by :func:`register`.
"""
from __future__ import annotations

from django.db.models import Q
from rest_framework import serializers

from api.serializers import serializer_factory
from api.viewsets import register_model
from broiler.api import _attached, _WebFilesView
from Hitech_BIMS.entry_dates import date_from_query
from user.services.record_reach import records_in_reach
from hatchery_master.models import ExpenseType, Hatcher, Hatchery, HatcheryExpense, Setter

from .models import (
    ChangeRequest,
    ChickSale,
    ChickSaleItem,
    ChickSaleReceipt,
    DeliveryChallan,
    DeliveryChallanItem,
    EggGrading,
    EggPurchase,
    EggPurchaseItem,
    HatchEntry,
    HatchSetting,
    TraySetting,
)


# The factory serializes real columns only — Setting Qty/Saleable Chicks/
# Hatch %/Unsold Chicks are plain Python methods on HatchSetting (nothing
# stores them), the same figures the web list computes per row. DRF calls a
# same-named method automatically when it resolves a declared field, so no
# SerializerMethodField indirection is needed here.
_HatchSettingBase = serializer_factory(HatchSetting)


class HatchSettingSerializer(_HatchSettingBase):
    total_saleable_chicks = serializers.IntegerField(read_only=True)
    hatch_percent = serializers.FloatField(read_only=True)
    total_chicks_sold = serializers.IntegerField(read_only=True)
    unsold_chicks = serializers.IntegerField(read_only=True)


class _Listed(serializers.ModelSerializer):
    """What every hatchery register shows beside the record: its files."""

    files = serializers.SerializerMethodField()

    def get_files(self, obj):
        return _attached(obj)


class _WithBalance(_Listed):
    """The customer's ledger balance on the record's date, as the web lists show it."""

    balance = serializers.SerializerMethodField()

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


class EggPurchaseSerializer(_Listed, serializer_factory(EggPurchase)):
    item_names = serializers.SerializerMethodField()
    net_quantity = serializers.SerializerMethodField()
    net_rate = serializers.SerializerMethodField()
    net_amount = serializers.SerializerMethodField()

    def get_item_names(self, obj):
        return ", ".join(row.item.item_code for row in obj.items.all())

    def get_net_quantity(self, obj):
        return str(obj.net_quantity())

    def get_net_rate(self, obj):
        return str(obj.net_rate())

    def get_net_amount(self, obj):
        return str(obj.net_amount())


class EggGradingSerializer(_Listed, serializer_factory(EggGrading)):
    item_code = serializers.CharField(source="item.item_code", read_only=True)
    hatch_egg_summary = serializers.SerializerMethodField()

    def get_hatch_egg_summary(self, obj):
        return ", ".join(f"{row.hatch_item.item_code} ({row.quantity})"
                         for row in obj.hatch_items.all())


class TraySettingSerializer(_Listed, serializer_factory(TraySetting)):
    hatchery_name = serializers.CharField(source="hatchery.hatchery_name", read_only=True)
    grading_no = serializers.CharField(source="grading.transaction_no", read_only=True)
    supplier_names = serializers.SerializerMethodField()
    total_eggs = serializers.SerializerMethodField()
    total_eggs_set = serializers.SerializerMethodField()
    total_expected_chicks = serializers.SerializerMethodField()

    def get_supplier_names(self, obj):
        return obj.supplier_names()

    def get_total_eggs(self, obj):
        return str(obj.total_eggs())

    def get_total_eggs_set(self, obj):
        return str(obj.total_eggs_set())

    def get_total_expected_chicks(self, obj):
        return str(obj.total_expected_chicks())


class HatchEntrySerializer(_Listed, serializer_factory(HatchEntry)):
    hatchery_name = serializers.CharField(
        source="tray_setting.hatchery.hatchery_name", read_only=True)
    setting_no = serializers.CharField(source="tray_setting.setting_no", read_only=True)
    setting_date = serializers.DateField(source="tray_setting.setting_date", read_only=True)
    shown_hatch_date = serializers.SerializerMethodField()

    def get_shown_hatch_date(self, obj):
        # An entry with no date of its own hatched on the tray set's.
        on = obj.hatch_date or obj.tray_setting.hatch_date
        return on.isoformat() if on else ""


class DeliveryChallanSerializer(_WithBalance, serializer_factory(DeliveryChallan)):
    total_quantity = serializers.SerializerMethodField()
    total_amount = serializers.SerializerMethodField()

    #: The chick sale this challan became, if it did.
    converted_bill_no = serializers.SerializerMethodField()

    def get_total_quantity(self, obj):
        return str(obj.total_quantity())

    def get_total_amount(self, obj):
        return str(obj.total_amount())

    def get_converted_bill_no(self, obj):
        return next((sale.bill_no for sale in obj.chick_sales.all()), "")


class ChickSaleSerializer(_WithBalance, serializer_factory(ChickSale)):
    dc_no = serializers.SerializerMethodField()
    item_names = serializers.SerializerMethodField()
    total_sale_qty = serializers.SerializerMethodField()
    total_net_qty = serializers.SerializerMethodField()
    total_free_qty = serializers.SerializerMethodField()

    def get_dc_no(self, obj):
        return obj.delivery_challan.challan_no if obj.delivery_challan else ""

    def get_item_names(self, obj):
        return obj.item_names()

    def get_total_sale_qty(self, obj):
        return str(obj.total_sale_qty())

    def get_total_net_qty(self, obj):
        return str(obj.total_net_qty())

    def get_total_free_qty(self, obj):
        return str(obj.total_free_qty())


class ChickSaleReceiptSerializer(_WithBalance, serializer_factory(ChickSaleReceipt)):
    pass


def _bring(*paths):
    """A viewset mixin that fetches with the page what its columns read."""
    class _Bring:
        def get_queryset(self):
            return super().get_queryset().prefetch_related(*paths)
    return _Bring


class _GradingReach:
    """Held to the user's own places, as the web Egg Grading list is."""

    def get_queryset(self):
        return records_in_reach(self.request.user, super().get_queryset())


def _hatched(bound):
    """From and To on the Hatch Entry list, by the date it shows."""
    def apply(qs, value):
        on = date_from_query(value)
        if not on:
            return qs
        return qs.filter(Q(**{f"hatch_date__{bound}": on})
                         | Q(hatch_date__isnull=True,
                             **{f"tray_setting__hatch_date__{bound}": on}))
    return apply


class _Files(_WebFilesView):
    """The files on one hatchery record; a subclass names its web view."""

    view_name = ""

    def web_view(self, pk):
        from . import views

        return getattr(views, self.view_name)


def _files_view(model, tab, view_name):
    return type(f"{model.__name__}FilesView", (_Files,),
                {"tab_code": tab, "record_model": model, "view_name": view_name})


#: path segment -> the view adding files to that register's records.
FILE_VIEWS = {
    "egg-purchases": _files_view(EggPurchase, "egg_purchase_list", "egg_purchase_attachments"),
    "egg-gradings": _files_view(EggGrading, "egg_grading_list", "egg_grading_attachments"),
    "tray-settings": _files_view(TraySetting, "tray_set_list", "tray_setting_attachments"),
    "hatch-entries": _files_view(HatchEntry, "hatch_entry_list", "hatch_entry_attachments"),
    "delivery-challans": _files_view(
        DeliveryChallan, "delivery_challan_list", "delivery_challan_attachments"),
    "chick-sales": _files_view(ChickSale, "chick_sale_list", "chick_sale_attachments"),
    "chick-sale-receipts": _files_view(
        ChickSaleReceipt, "chick_sale_receipt_list", "chick_sale_receipt_attachments"),
}


def register(router) -> None:
    # --- Settings / operational records (full CRUD) ---------------------
    register_model(router, "hatchery/hatch-settings", HatchSetting,
                   serializer=HatchSettingSerializer,
                   search_fields=["setting_no", "batch_flock_no", "supplier_name"])
    register_model(router, "hatchery/tray-settings", TraySetting,
                   serializer=TraySettingSerializer,
                   mixins=(_bring("lines__supplier", "attachments"),),
                   search_fields=["setting_no", "loaded_by"])

    # --- Hatchery master data (full CRUD; list also serves as pickers) --
    register_model(router, "hatchery/hatcheries", Hatchery,
                   search_fields=["hatchery_name", "owner_name"], ordering=["hatchery_name"])
    register_model(router, "hatchery/setters", Setter,
                   search_fields=["setter_no"], ordering=["setter_no"])
    register_model(router, "hatchery/hatchers", Hatcher,
                   search_fields=["hatcher_no"], ordering=["hatcher_no"])
    register_model(router, "hatchery/expense-types", ExpenseType,
                   search_fields=["name"], ordering=["name"])

    # --- Transactions (full CRUD, cursor feeds) -------------------------
    register_model(router, "hatchery/egg-purchases", EggPurchase, cursor=True,
                   serializer=EggPurchaseSerializer,
                   mixins=(_bring("items__item", "attachments"),))
    register_model(router, "hatchery/egg-gradings", EggGrading, cursor=True,
                   serializer=EggGradingSerializer,
                   mixins=(_GradingReach, _bring("hatch_items__hatch_item", "attachments")))
    register_model(router, "hatchery/delivery-challans", DeliveryChallan, cursor=True,
                   serializer=DeliveryChallanSerializer,
                   mixins=(_bring("items", "attachments", "chick_sales"),))
    register_model(router, "hatchery/hatch-entries", HatchEntry, cursor=True,
                   serializer=HatchEntrySerializer,
                   mixins=(_bring("tray_setting__hatchery", "attachments"),),
                   extra_filters={"hatch_date__gte": _hatched("gte"),
                                  "hatch_date__lte": _hatched("lte")})
    register_model(router, "hatchery/chick-sales", ChickSale, cursor=True,
                   serializer=ChickSaleSerializer,
                   mixins=(_bring("items__item", "attachments"),))
    register_model(router, "hatchery/expenses", HatcheryExpense, cursor=True)
    # Money received from a chick customer — read-only: the web books it against the customer's ledger.
    register_model(router, "hatchery/chick-sale-receipts", ChickSaleReceipt, read_only=True,
                   serializer=ChickSaleReceiptSerializer, mixins=(_bring("attachments"),),
                   search_fields=["receipt_no", "reference_no", "customer__name"],
                   ordering=["-date", "-id"], cursor=True)

    # --- Line items (CRUD; filter by parent via ?<fk>=<id>) -------------
    register_model(router, "hatchery/egg-purchase-items", EggPurchaseItem)
    register_model(router, "hatchery/delivery-challan-items", DeliveryChallanItem)
    register_model(router, "hatchery/chick-sale-items", ChickSaleItem)

    # --- Change-request approval queue (read-only) ----------------------
    register_model(router, "hatchery/change-requests", ChangeRequest, read_only=True,
                   search_fields=["object_label", "module"], ordering=["-id"])


# --- Change-request review action (mobile) ---------------------------------
from django.db import transaction  # noqa: E402
from django.utils import timezone  # noqa: E402
from rest_framework.exceptions import (  # noqa: E402
    NotFound,
    PermissionDenied,
    ValidationError,
)
from rest_framework.permissions import IsAuthenticated  # noqa: E402
from rest_framework.response import Response  # noqa: E402
from rest_framework.views import APIView  # noqa: E402

from api.viewsets import V1ViewMixin  # noqa: E402

from .models import ChangeRequest  # noqa: E402


class TraySettingLookupView(V1ViewMixin, APIView):
    """GET /hatchery/tray-setting-lookup?tray_setting=<id> — the setting's dates
    and its source purchase figures (net qty/rate/amount), for the Hatch Entry
    form's auto-filled Eggs Total / Egg Rate / Hatch Date. Mirrors
    ``applySetting()`` in the web ``hatch_entry_form``."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        ts_id = request.query_params.get("tray_setting")
        ts = (TraySetting.objects
              .filter(id=ts_id)
              .select_related("grading__purchase_invoice")
              .first() if ts_id else None)
        if not ts:
            return Response({})

        inv = getattr(getattr(ts, "grading", None), "purchase_invoice", None)

        def _num(fn):
            try:
                return str(fn())
            except Exception:
                return "0"

        return Response({
            "setting_date": ts.setting_date.isoformat() if ts.setting_date else None,
            "hatch_date": ts.hatch_date.isoformat() if ts.hatch_date else None,
            "eggs_total": _num(inv.net_quantity) if inv else "0",
            "egg_rate": _num(inv.net_rate) if inv else "0",
            "eggs_amount": _num(inv.net_amount) if inv else "0",
            "eggs_set": _num(ts.total_eggs_set),
        })


class ChangeRequestReviewView(V1ViewMixin, APIView):
    """POST /hatchery/change-requests/<id>/<approve|reject> — apply the web's
    review logic (permission check + apply payload on approve)."""

    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request, pk, decision):
        # Lazy imports: the web views module is heavy and only needed here.
        from user.access import user_can
        from .views import CHANGE_REQUEST_HANDLERS

        cr = ChangeRequest.objects.filter(pk=pk).first()
        if not cr:
            raise NotFound("Change request not found.")
        if cr.status != "pending":
            raise ValidationError("This request has already been reviewed.")
        handler = CHANGE_REQUEST_HANDLERS.get(cr.module)
        if not handler:
            raise ValidationError("Unknown module for change request.")
        if not user_can(request.user, handler["tab"], cr.action):
            raise PermissionDenied("You do not have permission to review this request.")
        from user.services.record_reach import reach
        target = handler["model"].objects.filter(id=cr.object_id).first()
        if target is not None and not reach(request.user, target)[1]:
            raise PermissionDenied("This record is outside your limits, so you cannot "
                                   "review a change to it.")

        if decision == "approve":
            obj = handler["model"].objects.filter(id=cr.object_id).first()
            if obj is None:
                raise ValidationError("The record no longer exists.")
            if cr.action == "delete":
                # See hatchery/change_requests.py's ChangeRequestReviewAPI for
                # why this isn't a plain obj.delete() — a stock-bearing
                # document needs its recompute chain re-run afterward.
                delete_fn = handler.get("delete")
                if delete_fn:
                    delete_fn(obj)
                else:
                    obj.delete()
            else:
                handler["save"](cr.payload, cr.object_id)
            cr.status = "approved"
        elif decision == "reject":
            cr.status = "rejected"
        else:
            raise ValidationError("Invalid decision.")

        cr.reviewed_by = request.user
        cr.reviewed_at = timezone.now()
        cr.review_note = str(request.data.get("review_note") or "")
        cr.save()
        return Response({"status": cr.status, "id": cr.id})


class ChangeRequestCreateView(V1ViewMixin, APIView):
    """POST /hatchery/change-requests/create — a phone's way in to the same
    workflow the web's /change_request_api/ offers: {module, object_id,
    action, payload?, note?}. Kept separate from the read-only
    hatchery/change-requests list (register_model) and from the web's own
    endpoint (session + CSRF, not JWT) rather than trying to share either."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        from user.access import user_can

        from .change_requests import CHANGE_REQUEST_HANDLERS

        data = request.data
        handler = CHANGE_REQUEST_HANDLERS.get(data.get("module"))
        if not handler:
            raise ValidationError("Unknown module for change request.")
        if not user_can(request.user, handler["tab"], "view"):
            raise PermissionDenied("You do not have access to this module.")
        action = data.get("action")
        if action not in ("edit", "delete"):
            raise ValidationError("Invalid action.")
        from user.services.record_reach import reach
        obj = handler["model"].objects.filter(id=data.get("object_id")).first()
        if obj is None or not reach(request.user, obj)[0]:
            raise NotFound("Record not found.")
        if action == "edit" and not data.get("payload"):
            raise ValidationError("No proposed changes supplied.")
        cr = ChangeRequest.objects.create(
            module=data["module"], object_id=obj.id,
            object_label=handler["number"](obj),
            action=action,
            payload=data.get("payload") if action == "edit" else None,
            note=str(data.get("note") or ""),
            requested_by=request.user,
        )
        return Response({"id": cr.id, "message": "Change request submitted for approval."}, status=201)
