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


class SalesInvoiceFormDataView(V1ViewMixin, APIView):
    """GET /api/v1/sales/invoice-form[?record=<id>] — what the web New Sales Invoice page is
    rendered with: the next number, customers (with the address, place, GSTIN and state the
    page copies in), branches, centres, items, terms and the company's bank details."""

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "sales_invoice_list"

    def get(self, request):
        from account.models import CompanyProfile, OrganizationCentre, TermsConditions, company_for_warehouse
        from hatchery_master.models import STATES_AND_TERRITORIES
        from inventory.models import Item
        from user.services.record_reach import records_in_reach
        from user.services.scoping import customers_for, warehouse_choices
        from sales.models import Customer

        raw = request.query_params.get("record") or ""
        record = None
        if raw.isdigit():
            record = records_in_reach(request.user, SalesInvoice.objects.all()).filter(pk=raw).first()
            if record is None:
                raise NotFound("Sales Invoice not found.")
        customers = customers_for(request.user, Customer.objects.order_by("name"))
        if record is not None:
            customers = customers | Customer.objects.filter(pk=record.customer_id)
        items = (Item.objects.for_entry(
            keep=list(record.items.values_list("item_id", flat=True)) if record else [])
            .select_related("storage_uom").order_by("item_code"))
        company = company_for_warehouse(record.branch) if record else CompanyProfile.get_solo()
        terms = TermsConditions.objects.order_by("type")
        return Response({
            "next_invoice_no": "" if record else SalesInvoice._next_no(),
            "transaction_types": [{"value": v, "label": l}
                                  for v, l in SalesInvoice.TRANSACTION_TYPE_CHOICES],
            "customers": [{
                "id": c.id, "name": c.name, "code": c.code or "", "mobile": c.mobile or "",
                "address": c.address or "", "place": c.place or "", "state": c.state or "",
                "gstin": c.gstin or "",
            } for c in customers.distinct().order_by("name")],
            "branches": [{"id": w.id, "name": w.name} for w in warehouse_choices(request.user, record)],
            "centres": [{"id": o.id, "name": o.name} for o in OrganizationCentre.objects.order_by("name")],
            "items": [{
                "id": i.id, "code": i.item_code, "name": i.description, "hsn": i.hsn_code or "",
                "unit": (i.storage_uom.symbol or i.storage_uom.name) if i.storage_uom else "",
                "rate": _s(i.standard_cost_per_unit),
            } for i in items],
            "terms": [{"id": t.id, "name": f"{t.type}{' — ' + t.party_type if t.party_type else ''}",
                       "condition": t.condition or ""} for t in terms],
            "bank": {
                "name": company.bank_name, "account_no": company.bank_account_no,
                "ifsc": company.ifsc_code, "branch": company.bank_branch,
            },
            # The letterhead of the invoice's Preview, as the web page prints it.
            "company": {
                "name": company.name, "address": company.address, "mobile": company.mobile,
                "email": company.email, "gstin": company.gstin, "pan": company.pan,
            },
            "states": list(STATES_AND_TERRITORIES),
        })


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


def _receipt_form_data(request, record_model, balance_view):
    """What the web Add Receipt page is rendered with — the locations and customers the user may
    use, the payment modes with the codes each allows, every Bank/Cash code — plus, when a
    customer is named, the ledger balance the page shows beside the row (``balance_view`` is the
    web's own lookup, so the figure cannot drift)."""
    from account.services.bank_cash import active_payment_modes, bank_cash_accounts, payment_mode_map
    from user.services.record_reach import records_in_reach
    from user.services.scoping import customers_for, warehouse_choices
    from .models import Customer

    raw = request.query_params.get("record") or ""
    record = None
    if raw.isdigit():
        record = records_in_reach(request.user, record_model.objects.all()).filter(pk=raw).first()
        if record is None:
            raise NotFound("Receipt not found.")
    balance = None
    customer = request.query_params.get("customer") or ""
    if customer:
        balance = json.loads(balance_view(request._request).content).get("balance", "0")
    customers = customers_for(request.user, Customer.objects.order_by("name"))
    if record is not None and record.customer_id:
        customers = customers | Customer.objects.filter(pk=record.customer_id)
    return {
        "balance": balance,
        "locations": [{"id": w.id, "name": w.name} for w in warehouse_choices(request.user, record)],
        "customers": [{"id": c.id, "name": c.name} for c in customers.distinct().order_by("name")],
        "modes": list(active_payment_modes("receipt")),
        "mode_codes": payment_mode_map("receipt"),
        "accounts": [{"id": a.id, "label": str(a)} for a in bank_cash_accounts()],
    }


class SalesReceiptFormDataView(V1ViewMixin, APIView):
    """GET /api/v1/sales/receipt-form[?record=<id>][&customer=<id>&exclude_id=<id>]."""

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "sales_receipt_list"

    def get(self, request):
        return Response(_receipt_form_data(request, SalesReceipt, web.sales_receipt_balance_lookup))


# --- Customer Debit / Credit Notes: the web's own row rules -----------------
#
# The web saves a note through ``_apply_customer_note_row`` (customer required, amount above zero,
# date, account, sector) and ``full_clean``, one transaction for every row on the screen. This runs
# the same two calls. Adding takes ``{"rows": [...]}`` like the web's grid; editing takes one flat row.

def _load_note(o, party="customer") -> dict:
    return {
        "header": {"date": _s(o.date), "sector": _s(o.sector_id)},
        "items": [{
            # The web grid carries the date and sector on each row; the header is kept for
            # the generic form.
            "note_no": o.note_no or "", "date": _s(o.date), "sector": _s(o.sector_id),
            party: _s(getattr(o, f"{party}_id")), "against_bill": o.against_bill or "",
            "account": _s(o.account_id), "amount": _s(o.amount), "remarks": o.remarks or "",
        }],
    }


def _note_form_data(request, model, party="customer"):
    """What the web Add Customer Debit/Credit Note page is rendered with: the next number, the
    customers, accounts and sectors (stock points) the user may pick."""
    from account.models import ChartOfAccount
    from user.services.record_reach import records_in_reach
    from user.services.scoping import customers_for, suppliers_for, warehouse_choices
    from .models import Customer

    raw = request.query_params.get("record") or ""
    record = None
    if raw.isdigit():
        record = records_in_reach(request.user, model.objects.all()).filter(pk=raw).first()
        if record is None:
            raise NotFound("Note not found.")
    if party == "supplier":
        from purchase.models import Supplier
        parties = suppliers_for(request.user, Supplier.objects.order_by("name"))
        parties_model = Supplier
    else:
        parties = customers_for(request.user, Customer.objects.order_by("name"))
        parties_model = Customer
    if record is not None and getattr(record, f"{party}_id"):
        parties = parties | parties_model.objects.filter(pk=getattr(record, f"{party}_id"))
    listed = [{"id": c.id, "name": c.name} for c in parties.distinct().order_by("name")]
    return {
        "next_no": "" if record else model._next_no(),
        "parties": listed,
        "customers": listed if party == "customer" else [],
        "accounts": [{"id": a.id, "label": f"{a.code} - {a.description}"}
                     for a in ChartOfAccount.objects.order_by("code")],
        "sectors": [{"id": w.id, "name": w.name} for w in warehouse_choices(request.user, record)],
    }


def _make_note_view(model, tab, party="customer", apply=None):
    apply = apply or web._apply_customer_note_row

    class _NoteWriteView(V1ViewMixin, APIView):
        permission_classes = [IsAuthenticated, DocumentPermission]
        tab_code = tab
        record_model = model

        def get(self, request, pk):
            instance = model.objects.filter(pk=pk).first()
            if not instance:
                raise NotFound(f"{model.__name__} not found.")
            return Response(_load_note(instance, party))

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
                        apply(note, row)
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
                    apply(instance, dict(request.data))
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


def _make_note_form_view(model, tab, party="customer"):
    class _NoteFormDataView(V1ViewMixin, APIView):
        permission_classes = [IsAuthenticated, DocumentPermission]
        tab_code = tab

        def get(self, request):
            return Response(_note_form_data(request, model, party))

    _NoteFormDataView.__name__ = f"{model.__name__}FormDataView"
    return _NoteFormDataView


CustomerDebitNoteFormDataView = _make_note_form_view(CustomerDebitNote, "customer_debit_note_list")
CustomerCreditNoteFormDataView = _make_note_form_view(CustomerCreditNote, "customer_credit_note_list")


def write_urls() -> list:
    views = [("invoices", SalesInvoiceWriteView), ("receipts", SalesReceiptWriteView),
             ("customer-debit-notes", CustomerDebitNoteWriteView),
             ("customer-credit-notes", CustomerCreditNoteWriteView)]
    urls = [path("sales/invoice-form", SalesInvoiceFormDataView.as_view(), name="sales-invoice-form"),
            path("sales/receipt-form", SalesReceiptFormDataView.as_view(), name="sales-receipt-form"),
            path("sales/customer-debit-note-form", CustomerDebitNoteFormDataView.as_view(),
                 name="sales-customer-debit-note-form"),
            path("sales/customer-credit-note-form", CustomerCreditNoteFormDataView.as_view(),
                 name="sales-customer-credit-note-form")]
    for suffix, view in views:
        urls.append(path(f"sales/{suffix}/save", view.as_view(), name=f"sales-{suffix}-save-new"))
        urls.append(path(f"sales/{suffix}/save/<int:pk>", view.as_view(), name=f"sales-{suffix}-save"))
    return urls
