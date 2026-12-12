"""Sales domain — mobile API v1 resources.

Mirrors the web Sales module. Master data (customer groups, customers, sales
price list, shipping addresses) gets full CRUD via the generic form; the sales
invoice carries line-item children + GST side-effects the generic mobile form
can't author safely, so it (and its items) are exposed **read-only**.

Registered under ``/api/v1/sales/…`` by :func:`register` (called from
``api/urls.py``).
"""
from __future__ import annotations

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.serializers import serializer_factory
from api.viewsets import V1ViewMixin, register_model
from broiler.api import _attached, _WebFilesView
from user.services.record_reach import records_in_reach

from .models import (
    Customer,
    CustomerCreditNote,
    CustomerDebitNote,
    CustomerGroup,
    CustomerShippingAddress,
    SalesInvoice,
    SalesInvoiceItem,
    SalesPriceMaster,
    SalesReceipt,
)


def shipping_address_serializer(model, owner: str):
    """The web's shipping address rules, for a customer's or a supplier's addresses: the label is
    the address itself (as the party page composes it) unless one is given, and only one address
    of a party is the default. ``owner`` names the party field on ``model``."""

    class ShippingAddressSerializer(serializer_factory(model)):
        def to_internal_value(self, data):
            data = data.copy() if hasattr(data, "copy") else dict(data)
            if not str(data.get("label") or "").strip():
                kept = self.instance.label if self.instance is not None else ""
                data["label"] = kept or str(data.get("address") or "").strip()[:100]
            return super().to_internal_value(data)

        @staticmethod
        def _one_default(record):
            if record.is_default:
                model.objects.filter(**{owner: getattr(record, owner), "is_default": True})                     .exclude(pk=record.pk).update(is_default=False)

        @transaction.atomic
        def create(self, validated_data):
            record = super().create(validated_data)
            self._one_default(record)
            return record

        @transaction.atomic
        def update(self, instance, validated_data):
            record = super().update(instance, validated_data)
            self._one_default(record)
            return record

    return ShippingAddressSerializer


class CustomerBalanceView(V1ViewMixin, APIView):
    """GET /api/v1/sales/customer-balance?customer=<id> — what one customer
    owes, for a form raising a document against them.

    The same payload the web Bird Sale and Delivery Challan forms fetch, from
    the same ``_customer_balance_row`` the Customer Balance report is built
    from — so the figure a supervisor is shown on the farm gate cannot differ
    from the figure the branch judges that customer by.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        from .views import _customer_balance_row

        raw = (request.query_params.get("customer") or "").strip()
        customer = (Customer.objects.select_related("customer_group")
                    .filter(id=raw).first()) if raw.isdigit() else None
        if not customer:
            return Response({"balance": "", "label": "", "credit_limit": "",
                             "available": "", "limit_exceeded": ""})

        row = _customer_balance_row(customer, None, None, timezone.localdate())
        if row["debit"] > 0:
            label = "%s Dr" % row["debit"]           # customer owes us
        elif row["credit"] > 0:
            label = "%s Cr" % row["credit"]          # customer is in advance
        else:
            label = "0.00"
        return Response({
            "balance": str(row["debit"] - row["credit"]),
            "label": label,
            "credit_limit": str(row["credit_limit"]),
            "available": str(row["available"]),
            "limit_exceeded": str(row["limit_exceeded"]),
        })


def _customer_serializer():
    """The web Customer page's rules for the phone: the code is given by the server, a new customer
    is saved with its delivery address, and each row carries what the customer owes."""

    class CustomerSerializer(serializer_factory(Customer, read_only=["code"])):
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

        def to_representation(self, obj):
            from . import views

            data = super().to_representation(obj)
            # Worked out for the whole page at once, as the web list does.
            balances = self.context.setdefault("balances", {})
            if obj.pk not in balances:
                page = self.parent.instance if self.parent is not None else [obj]
                balances.update(views._customer_closing_balances(list(page)))
            data["ledger_debit"] = str(balances[obj.pk]["debit"])
            data["ledger_credit"] = str(balances[obj.pk]["credit"])
            return data

    return CustomerSerializer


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
    """Held to the user's own places, as the web note lists are
    (``views._customer_note_api``)."""

    def get_queryset(self):
        qs = records_in_reach(self.request.user, super().get_queryset())
        return qs.prefetch_related("attachments")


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
    "invoices": _files_view(SalesInvoice, "sales_invoice_list", "sales_invoice_attachments"),
    "receipts": _files_view(SalesReceipt, "sales_receipt_list", "sales_receipt_attachments"),
    "customer-debit-notes": _files_view(
        CustomerDebitNote, "customer_debit_note_list", "customer_debit_note_attachments"),
    "customer-credit-notes": _files_view(
        CustomerCreditNote, "customer_credit_note_list", "customer_credit_note_attachments"),
}


def register(router) -> None:
    # --- Master data (full CRUD; list also serves as picker data) -------
    register_model(router, "sales/customer-groups", CustomerGroup,
                   search_fields=["code", "description"], ordering=["code"])
    register_model(router, "sales/customers", Customer,
                   serializer=_customer_serializer(),
                   search_fields=["code", "name", "mobile", "gstin", "place"],
                   ordering=["name"])
    register_model(router, "sales/prices", SalesPriceMaster,
                   search_fields=["item__item_code", "item__description"],
                   ordering=["-date", "-id"])
    register_model(router, "sales/shipping-addresses", CustomerShippingAddress,
                   serializer=shipping_address_serializer(CustomerShippingAddress, "customer"),
                   search_fields=["label", "contact_person", "mobile"])

    # --- Invoices (read-only: line-item children + GST computations) ----
    register_model(router, "sales/invoices", SalesInvoice, read_only=True,
                   serializer=_as_listed(SalesInvoice, "_sales_invoice_list_dict"),
                   mixins=(_bring("items", "attachments"),),
                   search_fields=["invoice_no", "reference_no", "vehicle_no", "gstin",
                                  "customer__name"], cursor=True)
    register_model(router, "sales/invoice-items", SalesInvoiceItem, read_only=True)

    # --- Receipts (read-only list; created via the /sales/receipts/save API) --
    register_model(router, "sales/receipts", SalesReceipt, read_only=True,
                   serializer=_as_listed(SalesReceipt, "_sales_receipt_to_dict"),
                   mixins=(_bring("attachments"),),
                   search_fields=["receipt_no", "reference_no", "customer__name"], cursor=True)

    # --- Customer debit / credit notes (read-only: each moves the customer's ledger) --
    register_model(router, "sales/customer-debit-notes", CustomerDebitNote, read_only=True,
                   serializer=_as_listed(CustomerDebitNote, "_customer_note_list_dict"),
                   mixins=(_NoteReach,),
                   search_fields=["note_no", "against_bill", "customer__name"], ordering=["-date", "-id"])
    register_model(router, "sales/customer-credit-notes", CustomerCreditNote, read_only=True,
                   serializer=_as_listed(CustomerCreditNote, "_customer_note_list_dict"),
                   mixins=(_NoteReach,),
                   search_fields=["note_no", "against_bill", "customer__name"], ordering=["-date", "-id"])
