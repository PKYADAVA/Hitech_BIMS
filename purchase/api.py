"""Purchase domain — mobile API v1 resources.

Mirrors the web Purchase module. Master data + flat debit/credit notes get full
CRUD via the generic form; the purchase/payment transactions carry line-item
children + stock/ledger side-effects the generic mobile form can't author
safely, so they (and their line tables) are exposed **read-only**.

Registered under ``/api/v1/purchase/…`` by :func:`register` (called from
``api/urls.py``).
"""
from __future__ import annotations

from django.db import transaction
from django.db.models import Q
from rest_framework import serializers

from api.serializers import serializer_factory
from api.viewsets import dated_filter, register_model
from broiler.api import _attached, _ListFiltersView, _warehouse_choices, _WebFilesView
from inventory.models import ItemCategory
from sales.api import shipping_address_serializer
from user.services.record_reach import records_in_reach
from user.services.scoping import allowed_ids, suppliers_for

from .models import (
    ChicksPurchase,
    ChicksPurchaseItem,
    CreditNote,
    CreditTerm,
    DebitNote,
    GeneralPurchase,
    GeneralPurchaseItem,
    Supplier,
    SupplierPayment,
    SupplierPaymentLine,
    SupplierShippingAddress,
    TaxMaster,
    VendorGroup,
)


def _as_listed(model, row_name):
    """The model's serializer plus the web register's own row for it, built by
    the web's function so the two cannot drift."""
    base = serializer_factory(model)

    class Listed(base):
        files = serializers.SerializerMethodField()

        def get_files(self, obj):
            return _attached(obj)

        def to_representation(self, obj):
            from . import views

            data = super().to_representation(obj)
            row = getattr(views, row_name)(obj)
            row.pop("attachments", None)
            for key, value in row.items():
                data.setdefault(key, value)
            return data

    Listed.__name__ = f"{model.__name__}ListedSerializer"
    return Listed


def _bring(*paths):
    class _Bring:
        def get_queryset(self):
            return super().get_queryset().prefetch_related(*paths)
    return _Bring


class _NoteReach:
    """Held to the user's own places and supplier groups, as the web note
    lists are (``views._note_api``)."""

    def get_queryset(self):
        user = self.request.user
        qs = records_in_reach(user, super().get_queryset())
        if allowed_ids(user, "supplier_groups") is not None:
            qs = qs.filter(Q(supplier__in=suppliers_for(user)) | Q(supplier__isnull=True))
        return qs.prefetch_related("attachments")


def _of_lines(lookup):
    """A filter on the lines, which can match a purchase more than once."""
    def apply(qs, value):
        return qs.filter(**{lookup: value}).distinct() if value.isdigit() else qs
    return apply


_DATED = {"from_date": dated_filter("date__gte"), "to_date": dated_filter("date__lte")}

_GENERAL_PURCHASE_FILTERS = dict(
    _DATED, category=_of_lines("items__item__category_id"),
    warehouse=_of_lines("items__farm_warehouse_id"))


class GeneralPurchaseFiltersView(_ListFiltersView):
    tab_code = "general_purchase_list"

    def places(self, user):
        return {
            "category": [{"id": c.id, "name": c.name}
                         for c in ItemCategory.objects.order_by("name")],
            "warehouse": _warehouse_choices(user),
        }


class _Files(_WebFilesView):
    view_name = ""

    def web_view(self, pk):
        from . import views

        return getattr(views, self.view_name)


def _files_view(model, tab, view_name):
    return type(f"{model.__name__}FilesView", (_Files,),
                {"tab_code": tab, "record_model": model, "view_name": view_name})


#: path segment -> the view adding files to that register's records.
FILE_VIEWS = {
    "general-purchases": _files_view(
        GeneralPurchase, "general_purchase_list", "general_purchase_attachments"),
    "chicks-purchases": _files_view(
        ChicksPurchase, "chicks_purchase_list", "chicks_purchase_attachments"),
    "supplier-payments": _files_view(SupplierPayment, "payment_list", "payment_attachments"),
    "debit-notes": _files_view(DebitNote, "debit_note_list", "debit_note_attachments"),
    "credit-notes": _files_view(CreditNote, "credit_note_list", "credit_note_attachments"),
}


def _supplier_serializer():
    """The web Supplier page's rules for the phone: the code is given by the server and a new
    supplier is saved with its delivery address."""

    class SupplierSerializer(serializer_factory(Supplier, read_only=["code"])):
        shipping_addresses_json = serializers.CharField(
            write_only=True, required=False, allow_blank=True)

        @transaction.atomic
        def create(self, validated_data):
            from . import views

            addresses = validated_data.pop("shipping_addresses_json", "")
            record = super().create(validated_data)
            views._create_shipping_addresses(record, addresses)
            return record

        @transaction.atomic
        def update(self, instance, validated_data):
            from . import views

            validated_data.pop("shipping_addresses_json", None)
            billing_before = instance.address
            record = super().update(instance, validated_data)
            views._sync_default_shipping_address(record, billing_before)
            return record

    return SupplierSerializer


def register(router) -> None:
    # --- Master data (full CRUD; list also serves as picker data) -------
    register_model(router, "purchase/vendor-groups", VendorGroup,
                   search_fields=["code", "description"], ordering=["code"])
    register_model(router, "purchase/suppliers", Supplier,
                   serializer=_supplier_serializer(),
                   search_fields=["code", "name", "mobile", "gstin", "place"],
                   ordering=["name"])
    register_model(router, "purchase/credit-terms", CreditTerm,
                   search_fields=["term"], ordering=["term"])
    register_model(router, "purchase/tax-masters", TaxMaster,
                   search_fields=["tax_code", "description"], ordering=["tax_code"])
    register_model(router, "purchase/shipping-addresses", SupplierShippingAddress,
                   serializer=shipping_address_serializer(SupplierShippingAddress, "supplier"),
                   search_fields=["label", "contact_person", "mobile"])

    # --- Debit / credit notes (flat docs — full CRUD) -------------------
    register_model(router, "purchase/debit-notes", DebitNote,
                   serializer=_as_listed(DebitNote, "_note_list_dict"), mixins=(_NoteReach,),
                   search_fields=["note_no", "against_bill"], ordering=["-date", "-id"])
    register_model(router, "purchase/credit-notes", CreditNote,
                   serializer=_as_listed(CreditNote, "_note_list_dict"), mixins=(_NoteReach,),
                   search_fields=["note_no", "against_bill"], ordering=["-date", "-id"])

    # --- Transactions (read-only: line-item children + ledger effects) --
    register_model(router, "purchase/general-purchases", GeneralPurchase, read_only=True,
                   serializer=_as_listed(GeneralPurchase, "_general_purchase_list_dict"),
                   mixins=(_bring("items__item", "items__farm_warehouse", "attachments"),),
                   extra_filters=_GENERAL_PURCHASE_FILTERS,
                   search_fields=["purchase_no", "bill_no", "vehicle_no", "driver_name",
                                  "supplier__name"], cursor=True)
    register_model(router, "purchase/chicks-purchases", ChicksPurchase, read_only=True,
                   serializer=_as_listed(ChicksPurchase, "_chicks_purchase_list_dict"),
                   mixins=(_bring("items__farm_warehouse", "items__farm", "attachments"),),
                   search_fields=["purchase_no", "bill_no"], cursor=True)
    register_model(router, "purchase/supplier-payments", SupplierPayment, read_only=True,
                   serializer=_as_listed(SupplierPayment, "_payment_list_dict"),
                   mixins=(_bring("lines__pay_account", "lines__supplier", "attachments"),),
                   search_fields=["payment_no"], cursor=True)

    # --- Line items (read-only; shown inside their parent's detail) -----
    register_model(router, "purchase/general-purchase-items", GeneralPurchaseItem, read_only=True)
    register_model(router, "purchase/chicks-purchase-items", ChicksPurchaseItem, read_only=True)
    register_model(router, "purchase/supplier-payment-lines", SupplierPaymentLine, read_only=True)
