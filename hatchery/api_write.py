"""Hatchery document write endpoints for the mobile API v1.

Same approach as ``inventory.api_write``: each mobile view delegates to the
web module's own document ``*API`` (``hatchery.views``), so a phone save runs
the identical header+item-row validation and replacement the web form does —
no second copy of that logic here.

Mounted under ``/api/v1/hatchery/<txn>/save[/<id>]`` by ``api/urls.py``.
"""
from __future__ import annotations

import json

from django.urls import path
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from account.models import ChartOfAccount, TermsConditions
from account.services.bank_cash import bank_cash_accounts
from api.permissions import DocumentPermission
from api.viewsets import V1ViewMixin
from hatchery_master.models import STATES_AND_TERRITORIES
from inventory.api_write import _delegate, _make_write_view, _s
from sales.api_write import _receipt_form_data
from sales.models import Customer
from sales.views import CustomerShippingAddressAPI
from user.services.record_reach import records_in_reach
from user.services.scoping import allowed_ids, customers_for, warehouse_choices

from . import views as web
from .api_print import ChickSalePrintView, DeliveryChallanPrintView
from .models import (ChickSale, ChickSaleReceipt, DeliveryChallan, EggGrading,
                     EggPurchase, HatchSetting, TraySetting)


def _load_egg_purchase(o) -> dict:
    """An existing egg purchase in the shape the phone's form fields use."""
    return {
        "transaction_no": o.transaction_no or "",
        "date": _s(o.date),
        "supplier": _s(o.supplier_id),
        "warehouse": _s(o.warehouse_id),
        "dc_no": o.dc_no or "",
        "vehicle": o.vehicle or "",
        "driver": o.driver or "",
        "freight_type": o.freight_type or "Exclude",
        "payment_mode": o.payment_mode or "pay_later",
        "pay_account": _s(o.pay_account_id),
        "freight_account": _s(o.freight_account_id),
        "freight_amount": _s(o.freight_amount),
        "tcs_applicable": bool(o.tcs_applicable),
        "tcs_percent": _s(o.tcs_percent),
        "remarks": o.remarks or "",
        "items": [{
            "item": _s(row.item_id),
            "sent_qty": _s(row.sent_qty),
            "rcv_qty": _s(row.rcv_qty),
            "free_qty": _s(row.free_qty),
            "no_of_boxes": _s(row.no_of_boxes),
            "rate": _s(row.rate),
            "discount_percent": _s(row.discount_percent),
            "discount_amount": _s(row.discount_amount),
        } for row in o.items.all()],
    }


EggPurchaseWriteView = _make_write_view(web.EggPurchaseAPI, EggPurchase, _load_egg_purchase)


def _load_hatch_setting(o) -> dict:
    """An existing hatch setting in the shape the phone's form fields use,
    including its three independently-repeatable row groups."""
    return {
        "setting_no": o.setting_no,
        "batch_flock_no": o.batch_flock_no or "",
        "supplier_name": o.supplier_name or "",
        "primary_machine_nos": o.primary_machine_nos or "",
        "avg_egg_weight": o.avg_egg_weight or "",
        "received_date": _s(o.received_date),
        "received_time": _s(o.received_time),
        "setting_date": _s(o.setting_date),
        "transfer_date": _s(o.transfer_date),
        "hatch_date": _s(o.hatch_date),
        "push_time": _s(o.push_time),
        "received_qty": _s(o.received_qty),
        "breakage_qty": _s(o.breakage_qty),
        "crack_qty": _s(o.crack_qty),
        "setting_qty": _s(o.setting_qty),
        "setter_temperature": o.setter_temperature or "",
        "setter_humidity": o.setter_humidity or "",
        "hatcher_temperature": o.hatcher_temperature or "",
        "hatcher_humidity": o.hatcher_humidity or "",
        "avg_chick_weight": o.avg_chick_weight or "",
        "medicine_vaccine": o.medicine_vaccine or "",
        "packing_boxes_used": _s(o.packing_boxes_used),
        "remarks": o.remarks or "",
        "prepared_by": o.prepared_by or "",
        "verified_by": o.verified_by or "",
        "egg_intakes": [{
            "sub_lot_flock": r.sub_lot_flock or "",
            "setter_no": r.setter_no,
            "no_trays": _s(r.no_trays),
            "tray_size": _s(r.tray_size),
            "total_eggs": _s(r.total_eggs),
        } for r in o.egg_intakes.all()],
        "hatcher_outputs": [{
            "hatcher_no": r.hatcher_no,
            "infertile_qty": _s(r.infertile_qty),
            "early_dead_qty": _s(r.early_dead_qty),
            "blasting_qty": _s(r.blasting_qty),
            "transfer_qty": _s(r.transfer_qty),
            "dead_in_shell_qty": _s(r.dead_in_shell_qty),
            "culls_malf_qty": _s(r.culls_malf_qty),
            "saleable_chicks": _s(r.saleable_chicks),
        } for r in o.hatcher_outputs.all()],
        "sales_lines": [{
            "trader_customer_name": r.trader_customer_name,
            "chicks_sold": _s(r.chicks_sold),
            "discount_percent": _s(r.discount_percent),
            "free_chicks": _s(r.free_chicks),
            "billed_chicks": _s(r.billed_chicks),
            "rate": _s(r.rate),
            "total_amount": _s(r.total_amount),
            "payment_status": r.payment_status,
            "delivery_notes": r.delivery_notes or "",
        } for r in o.sales_lines.all()],
    }


HatchSettingWriteView = _make_write_view(web.HatchSettingAPI, HatchSetting, _load_hatch_setting)


def _load_chick_receipt(o) -> dict:
    """A saved receipt in the shape the phone's form fields use."""
    return {
        "header": {"date": _s(o.date), "location": _s(o.location_id)},
        "items": [{
            "customer": _s(o.customer_id), "mode": o.mode or "Cash",
            "receipt_account": _s(o.receipt_account_id), "amount": _s(o.amount),
            "reference_no": o.reference_no or "", "remarks": o.remarks or "",
        }],
    }


# The web's ChickSaleReceiptAPI is already JSON ({"rows": [...]} to create, a flat body to update).
ChickSaleReceiptWriteView = _make_write_view(web.ChickSaleReceiptAPI, ChickSaleReceipt, _load_chick_receipt)


def _load_egg_grading(o) -> dict:
    return {
        "header": {
            "date": _s(o.date), "storage_location": _s(o.storage_location_id),
            "supplier": _s(o.supplier_id), "item": _s(o.item_id),
            "purchase_invoice": _s(o.purchase_invoice_id), "quantity": _s(o.quantity),
            "broken_eggs": _s(o.broken_eggs), "damage_eggs": _s(o.damage_eggs),
            "misshapped_eggs": _s(o.misshapped_eggs), "dirty_eggs": _s(o.dirty_eggs),
        },
        "items": [{"hatch_item": _s(r.hatch_item_id), "quantity": _s(r.quantity)}
                  for r in o.hatch_items.all()],
    }


def _load_tray_setting(o) -> dict:
    return {
        "header": {
            "hatchery": _s(o.hatchery_id), "grading": _s(o.grading_id),
            "setting_date": _s(o.setting_date), "transfer_date": _s(o.transfer_date),
            "hatch_date": _s(o.hatch_date),
            "setting_time": o.setting_time.strftime("%H:%M") if o.setting_time else "",
            "loaded_by": o.loaded_by or "",
        },
        "items": [{
            "supplier": _s(r.supplier_id), "setter": _s(r.setter_id), "item": _s(r.item_id),
            "no_trays": _s(r.no_trays), "tray_size": _s(r.tray_size), "broken": _s(r.broken),
            "damaged": _s(r.damaged), "eggs_set": _s(r.eggs_set), "avg_weight": _s(r.avg_weight),
            "expected_chicks": _s(r.expected_chicks),
        } for r in o.lines.all()],
    }


EggGradingWriteView = _make_write_view(web.EggGradingAPI, EggGrading, _load_egg_grading)
TraySettingWriteView = _make_write_view(web.TraySettingAPI, TraySetting, _load_tray_setting)


# --------------------------------------------------------------------------
# Delivery Challan: the whole document, and what its form needs to be filled.
# --------------------------------------------------------------------------

def _load_delivery_challan(o) -> dict:
    """An existing challan in the shape the phone's form fields use."""
    return {
        "challan_no": o.challan_no,
        "date": _s(o.date),
        "warehouse": _s(o.warehouse_id),
        "place_of_supply": o.place_of_supply,
        "customer": _s(o.customer_id),
        "shipping_address": o.shipping_address,
        "transport_mode": o.transport_mode,
        "vehicle_no": o.vehicle_no,
        "driver_name": o.driver_name,
        "driver_mobile": o.driver_mobile,
        "transporter_name": o.transporter_name,
        "transport_document_no": o.transport_document_no,
        "transport_document_date": _s(o.transport_document_date),
        "eway_bill_no": o.eway_bill_no,
        "eway_bill_date": _s(o.eway_bill_date),
        "overall_discount": _s(o.overall_discount),
        "print_price_details": o.print_price_details,
        "terms": o.terms,
        "items": [{
            "item": _s(row.item_id),
            "packing_size": _s(row.packing_size),
            "units": _s(row.units),
            "quantity": _s(row.quantity),
            "unit": row.unit,
            "price": _s(row.price),
            "discount_percent": _s(row.discount_percent),
            "discount_amount": _s(row.discount_amount),
            "discount_basis": row.discount_basis,
            "tax_percent": _s(row.tax_percent),
        } for row in o.items.all()],
    }


def _check_document(request, record, what):
    """The web form will not send a document with no items, and offers only the
    user's own stock points; the web save itself asks neither."""
    try:
        data = json.loads(request._request.body or b"{}")
    except ValueError:
        raise ValidationError(f"The {what} could not be read.")
    rows = data.get("items") if isinstance(data, dict) else None
    if not rows or not all(isinstance(r, dict) and r.get("item") for r in rows):
        raise ValidationError("Add at least one item.")
    warehouse = str(data.get("warehouse") or "")
    if warehouse and allowed_ids(request.user, "sectors") is not None:
        offered = warehouse_choices(request.user, record).values_list("id", flat=True)
        if warehouse not in {str(i) for i in offered}:
            raise PermissionDenied("That stock point is outside your access.")


class DeliveryChallanWriteView(
        _make_write_view(web.DeliveryChallanAPI, DeliveryChallan, _load_delivery_challan)):

    def post(self, request):
        _check_document(request, None, "challan")
        return super().post(request)

    def put(self, request, pk):
        _check_document(request, DeliveryChallan.objects.filter(pk=pk).first(), "challan")
        return super().put(request, pk)


def _form_record(request, model):
    """The saved record a form is being opened on (``?record=``), if any."""
    raw = request.query_params.get("record") or ""
    if not raw.isdigit():
        return None
    record = records_in_reach(request.user, model.objects.all()).filter(pk=raw).first()
    if record is None:
        raise NotFound("Record not found.")
    return record


def _form_parties(user, record, item_model, item_parent, extra_items=()):
    """The stock points, customers, items and terms a sale-side form offers."""
    customers = customers_for(user, Customer.objects.filter(
        contact_type__in=["Customer", "Supplier & Customer"]))
    if record is not None:
        customers = customers | Customer.objects.filter(pk=record.customer_id)
    items = web._items_for_form(
        record.id if record else None, (item_model, item_parent, "item_id"),
        extra=extra_items,
    ).select_related("storage_uom")
    terms = (TermsConditions.objects
             .filter(party_type=TermsConditions.PartyType.CUSTOMER)
             .exclude(condition__isnull=True).exclude(condition__exact="")
             .order_by("type"))
    return {
        "warehouses": [{"id": w.id, "name": w.name}
                       for w in warehouse_choices(user, record)],
        "customers": [{
            "id": c.id, "name": c.name, "mobile": c.mobile or "",
            "address": c.address or "", "state": c.state or "",
            "gstin": c.gstin or "",
        } for c in customers.distinct().order_by("name")],
        "items": [{
            "id": i.id, "code": i.item_code, "name": i.description,
            "hsn": i.hsn_code or "",
            "unit": (i.storage_uom.symbol or i.storage_uom.name) if i.storage_uom else "",
        } for i in items],
        "terms": [{"name": t.type or "Unnamed", "condition": t.condition} for t in terms],
        "states": list(STATES_AND_TERRITORIES),
    }


class DeliveryChallanFormDataView(V1ViewMixin, APIView):
    """GET /api/v1/hatchery/delivery-challan-form[?record=<id>] — what the web
    form is rendered with: the next number, stock points, customers, items and
    terms. The web hands these to anyone holding the page, so the phone does
    not also ask for the masters."""

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "delivery_challan_list"

    def get(self, request):
        record = _form_record(request, DeliveryChallan)
        return Response({
            "next_challan_no": "" if record else DeliveryChallan.next_challan_no(),
            **_form_parties(request.user, record,
                            "hatchery.DeliveryChallanItem", "challan_id"),
        })


# --------------------------------------------------------------------------
# Chick Sale: the same two pieces as the challan.
# --------------------------------------------------------------------------

def _load_chick_sale(o) -> dict:
    """An existing chick sale in the shape the phone's form fields use."""
    return {
        "bill_no": o.bill_no,
        "date": _s(o.date),
        "customer": _s(o.customer_id),
        "warehouse": _s(o.warehouse_id),
        # Carried through an edit, or the sale loses the challan it came from.
        "delivery_challan": _s(o.delivery_challan_id),
        "dc_no": o.delivery_challan.challan_no if o.delivery_challan else "",
        "shipping_address": o.shipping_address,
        "vehicle": o.vehicle,
        "driver": o.driver,
        "freight_type": o.freight_type,
        "payment_mode": o.payment_mode,
        "pay_account": _s(o.pay_account_id),
        "freight_account": _s(o.freight_account_id),
        "freight_amount": _s(o.freight_amount),
        "profit_amount": _s(o.profit_amount),
        "terms": o.terms,
        "remarks": o.remarks,
        "items": [{
            "item": _s(row.item_id),
            "farm": row.farm,
            "total_qty": _s(row.total_qty),
            "mortality": _s(row.mortality),
            "culls": _s(row.culls),
            "sale_qty": _s(row.sale_qty),
            "discount_percent": _s(row.discount_percent),
            "discount_amount": _s(row.discount_amount),
            "discount_basis": row.discount_basis,
            "free_qty": _s(row.free_qty),
            "net_qty": _s(row.net_qty),
            "sale_rate": _s(row.sale_rate),
            "tax_percent": _s(row.tax_percent),
        } for row in o.items.all()],
    }


class ChickSaleWriteView(
        _make_write_view(web.ChickSaleAPI, ChickSale, _load_chick_sale)):

    def post(self, request):
        _check_document(request, None, "chick sale")
        return super().post(request)

    def put(self, request, pk):
        _check_document(request, ChickSale.objects.filter(pk=pk).first(), "chick sale")
        return super().put(request, pk)


def _converting(request):
    """The challan a new chick sale is converting (``?from_challan=``), if any."""
    wanted = request.query_params.get("from_challan")
    if not wanted:
        return None
    challan = (records_in_reach(request.user, DeliveryChallan.objects.all())
               .filter(pk=wanted if wanted.isdigit() else 0).first())
    if challan is None:
        raise NotFound("That delivery challan was not found.")
    if challan.chick_sales.exists():
        raise ValidationError("That challan has already been converted.")
    return web._challan_prefill(challan)


class ChickSaleFormDataView(V1ViewMixin, APIView):
    """GET /api/v1/hatchery/chick-sale-form[?record=<id>|?from_challan=<id>] —
    what the web Chick Sale form is rendered with, accounts included."""

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "chick_sale_list"

    def get(self, request):
        record = _form_record(request, ChickSale)
        prefill = None if record else _converting(request)

        def account(a):
            return {"id": a.id, "name": f"{a.code} - {a.description}"}

        return Response({
            "next_bill_no": "" if record else ChickSale.next_bill_no(),
            "from_challan": prefill,
            **_form_parties(request.user, record, "hatchery.ChickSaleItem", "sale_id",
                            extra_items=[row["item"] for row in (prefill or {}).get("items", [])]),
            # Pay Account = Bank/Cash master only, as on the web.
            "pay_accounts": [account(a) for a in bank_cash_accounts()],
            "accounts": [account(a) for a in ChartOfAccount.objects.all().order_by("code")],
        })


class ChickSaleReceiptFormDataView(V1ViewMixin, APIView):
    """GET /api/v1/hatchery/chick-sale-receipt-form — the same lookups as the Sales Receipt form."""

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "chick_sale_receipt_list"

    def get(self, request):
        return Response(_receipt_form_data(
            request, ChickSaleReceipt, web.chick_sale_receipt_balance_lookup))


class ChallanShippingAddressView(V1ViewMixin, APIView):
    """POST / PUT a customer's shipping address from the challan or chick sale
    form, through the web's own address save (which keeps one default). Writing
    it needs the Customer master's rights, as on the web."""

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "customer"

    def _customer(self, request, customer_id):
        if not customers_for(request.user, Customer.objects.all()).filter(pk=customer_id).exists():
            raise NotFound("Customer not found.")

    def post(self, request, customer_id):
        self._customer(request, customer_id)
        return _delegate(CustomerShippingAddressAPI().post, request, customer_id)

    def put(self, request, customer_id, address_id):
        self._customer(request, customer_id)
        return _delegate(CustomerShippingAddressAPI().put, request, customer_id, address_id)


def write_urls() -> list:
    """URL patterns for the hatchery document write endpoints."""
    return [
        path("hatchery/egg-gradings/save", EggGradingWriteView.as_view(),
             name="hatchery-egg-gradings-save-new"),
        path("hatchery/egg-gradings/save/<int:pk>", EggGradingWriteView.as_view(),
             name="hatchery-egg-gradings-save"),
        path("hatchery/tray-settings/save", TraySettingWriteView.as_view(),
             name="hatchery-tray-settings-save-new"),
        path("hatchery/tray-settings/save/<int:pk>", TraySettingWriteView.as_view(),
             name="hatchery-tray-settings-save"),
        path("hatchery/egg-purchases/save", EggPurchaseWriteView.as_view(),
             name="hatchery-egg-purchases-save-new"),
        path("hatchery/egg-purchases/save/<int:pk>", EggPurchaseWriteView.as_view(),
             name="hatchery-egg-purchases-save"),
        path("hatchery/hatch-settings/save", HatchSettingWriteView.as_view(),
             name="hatchery-hatch-settings-save-new"),
        path("hatchery/hatch-settings/save/<int:pk>", HatchSettingWriteView.as_view(),
             name="hatchery-hatch-settings-save"),
        path("hatchery/chick-sale-receipts/save", ChickSaleReceiptWriteView.as_view(),
             name="hatchery-chick-sale-receipts-save-new"),
        path("hatchery/chick-sale-receipts/save/<int:pk>", ChickSaleReceiptWriteView.as_view(),
             name="hatchery-chick-sale-receipts-save"),
        path("hatchery/chick-sale-receipt-form", ChickSaleReceiptFormDataView.as_view(),
             name="hatchery-chick-sale-receipt-form"),
        path("hatchery/delivery-challans/save", DeliveryChallanWriteView.as_view(),
             name="hatchery-delivery-challans-save-new"),
        path("hatchery/delivery-challans/save/<int:pk>", DeliveryChallanWriteView.as_view(),
             name="hatchery-delivery-challans-save"),
        path("hatchery/delivery-challan-form", DeliveryChallanFormDataView.as_view(),
             name="hatchery-delivery-challan-form"),
        path("hatchery/delivery-challan-form/addresses/<int:customer_id>",
             ChallanShippingAddressView.as_view(), name="hatchery-challan-address-new"),
        path("hatchery/delivery-challan-form/addresses/<int:customer_id>/<int:address_id>",
             ChallanShippingAddressView.as_view(), name="hatchery-challan-address"),
        path("hatchery/chick-sales/save", ChickSaleWriteView.as_view(),
             name="hatchery-chick-sales-save-new"),
        path("hatchery/chick-sales/save/<int:pk>", ChickSaleWriteView.as_view(),
             name="hatchery-chick-sales-save"),
        path("hatchery/chick-sale-form", ChickSaleFormDataView.as_view(),
             name="hatchery-chick-sale-form"),
        path("hatchery/delivery-challans/print/<int:pk>", DeliveryChallanPrintView.as_view(),
             name="hatchery-delivery-challans-print"),
        path("hatchery/chick-sales/print/<int:pk>", ChickSalePrintView.as_view(),
             name="hatchery-chick-sales-print"),
    ]
