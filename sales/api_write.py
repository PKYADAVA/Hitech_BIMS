"""Sales transaction write endpoints for the mobile API v1.

Two shapes, both reusing the web posting logic:

* **Sales Invoice** — the web view is form-POST + redirect, so we reuse its
  posting helpers (``_apply_posted_invoice`` / ``_save_invoice_items``, which
  compute per-line taxable + GST and the net amount) via a small request shim.
* **Sales Receipt** — the web ``SalesReceiptAPI`` is already a JSON API, so we
  delegate to it directly (injecting the JWT user), reusing its whole
  create/update/delete path verbatim.

Mounted under ``/api/v1/sales/<txn>/save[/<id>]`` by ``api/urls.py``.
"""
from __future__ import annotations

import json

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import ProtectedError
from django.http import Http404 as DjangoHttp404
from django.urls import path
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import DocumentPermission
from api.viewsets import V1ViewMixin

from . import views as web
from .models import CustomerCreditNote, CustomerDebitNote, SalesInvoice, SalesReceipt


def _s(v) -> str:
    if v is None:
        return ""
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return str(v)


def _invoice_header(o) -> dict:
    return {
        "transaction_type": o.transaction_type or "Sales Invoice",
        "date": _s(o.date), "customer": _s(o.customer_id),
        "billing_address": o.billing_address or "", "shipping_address": o.shipping_address or "",
        "gstin": o.gstin or "",
        "reference_no": o.reference_no or "", "reference_date": _s(o.reference_date),
        "transportation": o.transportation or "", "vehicle_no": o.vehicle_no or "",
        "place_of_supply": o.place_of_supply or "", "eway_bill_no": o.eway_bill_no or "",
        "branch": _s(o.branch_id), "organization_centre": _s(o.organization_centre_id),
        "sales_person": o.sales_person or "", "payment_terms": o.payment_terms or "",
        "due_date": _s(o.due_date), "remarks": o.remarks or "",
        "terms_conditions": _s(o.terms_conditions_id), "bank_account": _s(o.bank_account_id),
        "print_bank_details": "on" if o.print_bank_details else "",
        "other_charges_amount": _s(o.other_charges_amount), "round_off": _s(o.round_off),
    }


def _load_invoice(o) -> dict:
    return {
        "header": _invoice_header(o),
        "items": [{
            "item": _s(i.item_id), "uom": i.uom or "", "quantity": _s(i.quantity),
            "free_qty": _s(i.free_qty), "rate": _s(i.rate),
            "discount_percent": _s(i.discount_percent), "gst_percent": _s(i.gst_percent),
            "batch_no": i.batch_no or "", "hsn_sac": i.hsn_sac or "",
        } for i in o.items.all()],
    }


def _load_receipt(o) -> dict:
    return {
        "header": {"date": _s(o.date), "location": _s(o.location_id)},
        "items": [{
            "customer": _s(o.customer_id), "mode": o.mode or "Cash",
            "receipt_account": _s(o.receipt_account_id), "amount": _s(o.amount),
            "reference_no": o.reference_no or "", "remarks": o.remarks or "",
        }],
    }


class _ShimRequest:
    """Stand-in Django request for the invoice posting helpers (they read
    ``.POST`` and ``.POST['items_json']`` only)."""

    def __init__(self, post: dict, user):
        self.POST = post
        self.FILES = {}
        self.user = user
        self.method = "POST"


def _messages(exc: DjangoValidationError) -> str:
    return " ".join(exc.messages) if hasattr(exc, "messages") else str(exc)


# --- Sales Invoice: reuse the web posting helpers via a shim ---------------

def _write_invoice(request, instance=None) -> Response:
    data = dict(request.data)
    items = data.pop("items", None)
    post = {k: ("" if v is None else v) for k, v in data.items()}
    if instance is not None:
        # An edit keeps whatever the phone did not send (see purchase.api_write).
        for key, value in _invoice_header(instance).items():
            post.setdefault(key, value)
    post["items_json"] = json.dumps(items or [])
    shim = _ShimRequest(post, request.user)

    inst = instance or SalesInvoice(
        created_by=request.user if request.user.is_authenticated else None)
    try:
        web._apply_posted_invoice(inst, shim)
        if not inst.customer_id:
            raise DjangoValidationError("Select a customer.")
        if instance is None:
            # The web form fills both addresses in from the customer.
            address = (inst.customer.address or "") if inst.customer else ""
            inst.billing_address = inst.billing_address or address
            inst.shipping_address = inst.shipping_address or inst.billing_address
        inst.full_clean(exclude=["invoice_no"])
        with transaction.atomic():
            inst.save()
            web._save_invoice_items(inst, shim)
            if not inst.items.exists():
                raise DjangoValidationError("Add at least one item.")
    except DjangoValidationError as exc:
        raise ValidationError(_messages(exc))
    return Response({"id": inst.id, "message": "Sales Invoice saved."}, status=201)


class SalesInvoiceWriteView(V1ViewMixin, APIView):
    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "sales_invoice_list"
    record_model = SalesInvoice

    def get(self, request, pk):
        instance = SalesInvoice.objects.prefetch_related("items").filter(pk=pk).first()
        if not instance:
            raise NotFound("Sales Invoice not found.")
        return Response(_load_invoice(instance))

    def post(self, request):
        return _write_invoice(request)

    def put(self, request, pk):
        instance = SalesInvoice.objects.filter(pk=pk).first()
        if not instance:
            raise NotFound("Sales Invoice not found.")
        return _write_invoice(request, instance=instance)

    def delete(self, request, pk):
        instance = SalesInvoice.objects.filter(pk=pk).first()
        if not instance:
            raise NotFound("Sales Invoice not found.")
        try:
            instance.delete()
        except ProtectedError:
            raise ValidationError("Cannot delete: this invoice is referenced elsewhere.")
        return Response({"deleted": True})


# --- Sales Receipt: delegate to the existing JSON web API ------------------

def _delegate(bound_method, request, *args) -> Response:
    django_request = request._request
    django_request.user = request.user
    try:
        resp = bound_method(django_request, *args)
    except DjangoHttp404 as exc:
        raise NotFound(str(exc) or "Receipt not found.")
    payload = json.loads(resp.content or b"{}")
    if resp.status_code >= 400:
        detail = payload.get("error") if isinstance(payload, dict) else None
        raise ValidationError(detail or payload or "Could not save.")
    return Response(payload, status=resp.status_code)


class SalesReceiptWriteView(V1ViewMixin, APIView):
    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "sales_receipt_list"
    record_model = SalesReceipt

    def get(self, request, pk):
        instance = SalesReceipt.objects.filter(pk=pk).first()
        if not instance:
            raise NotFound("Receipt not found.")
        return Response(_load_receipt(instance))

    def post(self, request):
        return _delegate(web.SalesReceiptAPI().post, request)

    def put(self, request, pk):
        return _delegate(web.SalesReceiptAPI().put, request, pk)

    def delete(self, request, pk):
        return _delegate(web.SalesReceiptAPI().delete, request, pk)


# --- Customer Debit / Credit Notes: the web's own row rules -----------------
#
# The web saves a note through ``_apply_customer_note_row`` (customer required, amount above zero,
# date, account, sector) and ``full_clean``, one transaction for every row on the screen. This runs
# the same two calls. Adding takes ``{"rows": [...]}`` like the web's grid; editing takes one flat row.

def _load_note(o) -> dict:
    return {
        "header": {"date": _s(o.date), "sector": _s(o.sector_id)},
        "items": [{
            "customer": _s(o.customer_id), "against_bill": o.against_bill or "",
            "account": _s(o.account_id), "amount": _s(o.amount), "remarks": o.remarks or "",
        }],
    }


def _make_note_view(model, tab):
    class _NoteWriteView(V1ViewMixin, APIView):
        permission_classes = [IsAuthenticated, DocumentPermission]
        tab_code = tab
        record_model = model

        def get(self, request, pk):
            instance = model.objects.filter(pk=pk).first()
            if not instance:
                raise NotFound(f"{model.__name__} not found.")
            return Response(_load_note(instance))

        def post(self, request):
            data = dict(request.data)
            rows = data.get("rows") or []
            rows = [r for r in rows if isinstance(r, dict) and any(str(v).strip() for v in r.values() if v is not None)]
            if not rows:
                raise ValidationError("Add at least one row.")
            ids = []
            try:
                with transaction.atomic():
                    for row in rows:
                        note = model()
                        web._apply_customer_note_row(note, row)
                        note.full_clean(exclude=["note_no"])
                        note.save()
                        ids.append(note.id)
            except DjangoValidationError as exc:
                raise ValidationError(_messages(exc))
            return Response({"ids": ids, "message": f"{model.__name__} saved."}, status=201)

        def put(self, request, pk):
            instance = model.objects.filter(pk=pk).first()
            if not instance:
                raise NotFound(f"{model.__name__} not found.")
            try:
                with transaction.atomic():
                    web._apply_customer_note_row(instance, dict(request.data))
                    instance.full_clean(exclude=["note_no"])
                    instance.save()
            except DjangoValidationError as exc:
                raise ValidationError(_messages(exc))
            return Response({"id": instance.id, "message": f"{model.__name__} saved."}, status=201)

        def delete(self, request, pk):
            instance = model.objects.filter(pk=pk).first()
            if not instance:
                raise NotFound(f"{model.__name__} not found.")
            instance.delete()
            return Response({"deleted": True})

    _NoteWriteView.__name__ = f"{model.__name__}WriteView"
    return _NoteWriteView


CustomerDebitNoteWriteView = _make_note_view(CustomerDebitNote, "customer_debit_note_list")
CustomerCreditNoteWriteView = _make_note_view(CustomerCreditNote, "customer_credit_note_list")


def write_urls() -> list:
    views = [("invoices", SalesInvoiceWriteView), ("receipts", SalesReceiptWriteView),
             ("customer-debit-notes", CustomerDebitNoteWriteView),
             ("customer-credit-notes", CustomerCreditNoteWriteView)]
    urls = []
    for suffix, view in views:
        urls.append(path(f"sales/{suffix}/save", view.as_view(), name=f"sales-{suffix}-save-new"))
        urls.append(path(f"sales/{suffix}/save/<int:pk>", view.as_view(), name=f"sales-{suffix}-save"))
    return urls
