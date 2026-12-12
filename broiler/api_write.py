"""Broiler document write endpoints for the mobile API v1.

Same approach as ``inventory.api_write``, and it imports that module's
machinery rather than restating it: each view hands the JWT-authenticated
request to the web module's own ``*API`` view, so a phone save runs the
identical validation, running-stock calculation and chain recompute the web
form runs. A second copy of that arithmetic is exactly what would drift.

Medicine/Vaccine Consumption is a *document*, not a row: one supervisor and
one date over many entry rows, which is the shape the web API already accepts
(``{"supervisor": id, "date": iso, "rows": [...]}``) and the shape the phone's
form has. Posting rows one at a time would work for the first row and corrupt
the rest — ``stock`` is a running balance, so each row's value depends on the
ones saved before it, and the chain is recomputed once at the end.

Mounted under ``/api/v1/broiler/medicine-entries/save[/<id>]``.
"""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.urls import path
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import DocumentPermission
from api.viewsets import V1ViewMixin
from inventory.api_write import _delegate, _make_write_view, _s
from user.services.scoping import farms_for

from . import views as web
from . import views_gc_payment as gc_web
from .models import (BirdSaleReceipt, BroilerBatch, BroilerFarm, DailyEntry, FarmerFarmSetupRequest,
                     FarmerGCPayment, FarmLocationCapture, GrowingChargeSettlement,
                     MedicineVaccineEntry)
from .api_print import GCSettlementPrintView
from .services import gc_posting


def _load_medicine_entry(o) -> dict:
    """An existing entry in the shape the phone's form fields use."""
    return {
        "supervisor": _s(o.supervisor_id),
        "date": _s(o.date),
        "rows": [{
            "id": o.id,
            "farm": _s(o.farm_id),
            "batch": _s(o.batch_id),
            "age_days": _s(o.age_days),
            "item": _s(o.item_id),
            "qty": _s(o.qty),
            "stock": _s(o.stock),
            "remarks": o.remarks or "",
        }],
    }


def _load_bird_sale_receipt(o) -> dict:
    """A saved receipt in the shape the phone's form fields use."""
    return {
        "date": _s(o.date),
        "location": _s(o.location_id),
        "sale_type": o.sale_type or "customer",
        "rows": [{
            "id": o.id,
            "customer": _s(o.customer_id),
            "farmer": _s(o.farmer_id),
            "mode": o.mode or "",
            "receipt_account": _s(o.receipt_account_id),
            "amount": _s(o.amount),
            "reference_no": o.reference_no or "",
            "remarks": o.remarks or "",
        }],
    }


MedicineEntryWriteView = _make_write_view(
    web.MedicineEntryAPI, MedicineVaccineEntry, _load_medicine_entry)
BirdSaleReceiptWriteView = _make_write_view(
    web.BirdSaleReceiptAPI, BirdSaleReceipt, _load_bird_sale_receipt)


def _load_batch(o) -> dict:
    """A saved batch in the shape the phone's form fields use."""
    return {
        "id": o.id,
        "broiler_farm": _s(o.broiler_farm_id),
        "broiler_farm_name": o.broiler_farm.farm_name if o.broiler_farm_id else "",
        "shed": _s(o.shed_id),
        "batch_name": o.batch_name or "",
        "book_number": o.book_number or "",
        "lot_no": o.lot_no or "",
        "breed": _s(o.breed_id),
    }


class _FormRequest:
    """A JSON request presented as the form post a web view expects.

    ``BroilerBatchAPI.post`` reads ``request.POST``, which is empty for a JSON
    body — and reading it once DRF has parsed that body raises rather than
    re-reading a consumed stream. Same reasoning as :class:`_CaptureRequest`,
    without the files: the point is to reuse the web view exactly as it stands
    rather than keep a second copy of the auto-numbering and the shed
    occupancy check on this side.
    """

    def __init__(self, request):
        self.POST = request.data
        self.user = request.user


class BroilerBatchWriteView(V1ViewMixin, APIView):
    """POST/PUT/DELETE /api/v1/broiler/batches/save[/<id>].

    Delegates to the web ``BroilerBatchAPI`` so the phone gets the same rules
    the browser does, and cannot drift from them: the batch number is generated
    on save and never accepted from a form, a shed already holding an open
    batch is refused, and an edit may change only the book number, lot number,
    breed and shed — the farm is fixed at creation.
    """

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "broiler_batch"
    record_model = BroilerBatch

    def get(self, request, pk):
        obj = (BroilerBatch.objects.select_related("broiler_farm")
               .filter(pk=pk).first())
        if obj is None:
            raise NotFound("Batch not found.")
        return Response(_load_batch(obj))

    def post(self, request):
        return _delegate(web.BroilerBatchAPI().post, _FormRequest(request))

    def put(self, request, pk):
        return _delegate(web.BroilerBatchAPI().put, request, pk)

    def delete(self, request, pk):
        return _delegate(web.BroilerBatchAPI().delete, request, pk)


class _CaptureRequest:
    """What ``_save_capture`` reads off a request, taken from a DRF one.

    The web view reads ``request.POST`` and ``request.FILES`` directly. Under
    DRF those are not the same object — the multipart body has already been
    parsed into ``request.data``, and touching the underlying Django request's
    ``POST`` afterwards raises rather than re-reading a consumed stream. This
    presents the DRF values under the names the web code expects, so that code
    is reused as it stands rather than copied and left to drift.
    """

    def __init__(self, request):
        self.POST = request.data
        self.FILES = request.FILES
        self.user = request.user


class FarmLocationCaptureWriteView(V1ViewMixin, APIView):
    """POST /api/v1/broiler/location-captures/save[/<id>] — create or update.

    Multipart-first, because a capture is the photos and scans as much as the
    pin: farm pictures and other documents take any number of files, and each
    master slot (PAN, Aadhar, cheques…) takes one. ``_save_capture`` places
    them and mirrors them onto the farm and farmer masters; doing that here
    again is exactly the copy that would drift. But nothing here is required
    on a re-save that attaches no new file, so ``writeThrough`` sends plain
    JSON (no ``Content-Type: multipart/form-data``) whenever it has nothing to
    attach — JSON still has to parse then, or DRF answers 415 before the view
    ever runs (same reasoning as ``FarmerFarmSetupRequestWriteView`` below).
    """

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "farm_location_capture_list"
    record_model = FarmLocationCapture
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    @transaction.atomic
    def post(self, request, pk=None):
        if pk is None:
            instance = FarmLocationCapture()
        else:
            instance = FarmLocationCapture.objects.filter(pk=pk).first()
            if instance is None:
                raise NotFound("Farm location capture not found.")
        if pk is not None:
            # A saved capture keeps the farm it was taken at. Saving pushes the
            # pin and address onto the farm master (sync_farm), so re-pointing
            # one at a different farm stamps this visit's location onto a farm
            # nobody visited and leaves the visited one holding a reading with
            # nothing behind it. The phone locks the picker; this is the rule
            # itself, for anything that does not.
            sent = str(request.data.get("farm") or "")
            if sent and sent != str(instance.farm_id):
                raise ValidationError(
                    {"farm": "A capture cannot be moved to a different farm. "
                             "Record a new capture against that farm instead."})

        try:
            saved = web._save_capture(_CaptureRequest(request), instance)
        except DjangoValidationError as exc:
            raise ValidationError(getattr(exc, "message_dict", None) or exc.messages)
        return Response(
            {"id": saved.id, "capture_no": saved.capture_no},
            status=201 if pk is None else 200)


class _MessageSink:
    """Where a flash message goes when there is no next page to show it on."""

    def add(self, level, message, extra_tags=""):
        return True


class _PostRequest(_CaptureRequest):
    """A DRF request presented as the plain Django POST a web view expects.

    Both capture views are wrapped in ``@login_required`` and ``@require_POST``,
    which read attributes a bare shim does not carry — ``method`` above all, and
    the path a login redirect would bounce back to. Without them the decorators
    raise before the view is reached at all.
    """

    method = "POST"

    def __init__(self, request):
        super().__init__(request)
        self.META = request.META
        self.path = request.path
        # A web view flashes a message on its way to a redirect. There is no
        # next page here to read it, but django.contrib.messages raises without
        # somewhere to put one, so it gets a sink that is never emptied.
        self._messages = _MessageSink()

    def get_full_path(self):
        return self.path


def _web_result(response, done):
    """A web view's answer as the phone's.

    These two answer a browser: one returns JSON, the other redirects back to
    the register. A redirect is a success with nowhere to go on a phone, so it
    becomes the message it would have flashed.
    """
    import json

    if response.status_code in (301, 302, 303, 307, 308):
        return Response({"message": done})
    payload = json.loads(response.content or b"{}")
    if response.status_code >= 400:
        raise ValidationError(payload.get("error") or payload or "Could not save.")
    return Response(payload)


class FarmCaptureFillView(V1ViewMixin, APIView):
    """POST /api/v1/broiler/location-captures/<id>/fill — the register's "+".

    Fills only what a capture is still missing. Delegates to the web view so
    the rule that decides what may be written lives in one place: the phone
    locking what is already held is a courtesy, not the guard, and a hand-made
    request must not be able to replace a document or a GPS reading either.
    Filling only text fields (no new file) sends plain JSON, same as the save
    view above — JSON still has to parse then, or DRF answers 415.
    """

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "farm_location_capture_list"
    record_model = FarmLocationCapture
    # Filling a blank is adding. The web view writes only what is missing.
    add_completes = True
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def post(self, request, pk):
        return _web_result(
            web.farm_location_capture_complete(_PostRequest(request), pk),
            "Capture updated.")


class FarmerFarmSetupRequestWriteView(V1ViewMixin, APIView):
    """POST /api/v1/broiler/farmer-farm-setup-requests/save[/<id>].

    Delegates to the web ``FarmerFarmSetupRequestAPI`` so a phone save runs
    the identical draft/submit validation and shed-row replacement the web
    form runs — reviewable only means something if both sides built the
    request the same way. Every field is optional on a draft, including
    every file, so ``writeThrough`` sends plain JSON (no ``Content-Type:
    multipart/form-data``) whenever nothing was attached that save — JSON
    still has to parse then, or DRF answers 415 before the view ever runs.
    """

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "farmer_farm_setup_request_list"
    record_model = FarmerFarmSetupRequest
    # Whoever may add may finish a draft, as the app offers. The web view
    # refuses a post to anything but a draft.
    add_completes = True
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def post(self, request, pk=None):
        args = () if pk is None else (pk,)
        return _delegate(web.FarmerFarmSetupRequestAPI().post, _CaptureRequest(request), *args)

    def delete(self, request, pk):
        return _delegate(web.FarmerFarmSetupRequestAPI().delete, _CaptureRequest(request), pk)


class FarmCaptureClearView(V1ViewMixin, APIView):
    """POST /api/v1/broiler/location-captures/<id>/clear — drop the pin.

    For a reading taken at the wrong place. The capture and its photographs
    stay; only the location goes, so the farm can be re-pinned on the next
    visit without losing the visit itself.
    """

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "farm_location_capture_list"
    record_model = FarmLocationCapture

    def post(self, request, pk):
        return _web_result(
            web.farm_location_capture_clear(_PostRequest(request), pk),
            "Location cleared.")


class FarmerFarmSetupRequestClearLocationView(V1ViewMixin, APIView):
    """POST /api/v1/broiler/farmer-farm-setup-requests/<id>/clear-location —
    the register's eraser on a draft, same reasoning as
    ``FarmCaptureClearView`` above. Delegates to the web view so the
    draft-only + submitter/reviewer rule lives in one place.
    """

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "farmer_farm_setup_request_list"
    record_model = FarmerFarmSetupRequest

    def post(self, request, pk):
        return _web_result(
            web.farmer_farm_setup_request_clear_location(_PostRequest(request), pk),
            "Location cleared.")


class DailyEntryGroupDeleteView(V1ViewMixin, APIView):
    """DELETE /api/v1/broiler/daily-entries/group?batch=<id> or ?farm=<id> —
    the register's group-level Delete, wiping every Daily Entry for one batch
    (or, with no active batch, one farm) at once. Mirrors the web
    ``daily_entry_group_delete``: safe in one shot regardless of the
    tail-only rule on individual deletes, since wiping the whole group at
    once leaves no later row anywhere still chained to it.
    """

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "daily_entry_list"

    def delete(self, request):
        from django.db import transaction

        from user.access import user_can

        from .services.daily_entry_rules import batch_is_closed, delete_entries
        if not user_can(request.user, "daily_entry_list", "delete"):
            return Response({"error": "Not permitted."}, status=403)
        batch_id = (request.query_params.get("batch") or "").strip()
        farm_id = (request.query_params.get("farm") or "").strip()
        if batch_id:
            qs = DailyEntry.objects.filter(batch_id=batch_id)
        elif farm_id:
            qs = DailyEntry.objects.filter(farm_id=farm_id, batch__isnull=True)
        else:
            return Response({"error": "batch or farm is required"}, status=400)
        count = qs.count()
        if not count:
            return Response({"error": "No entries found for this batch"}, status=404)
        if web._scope_rows(request.user, qs).count() != count:
            return Response({"error": web.FARM_REFUSED}, status=403)
        if batch_id and batch_is_closed(BroilerBatch.objects.filter(id=batch_id).first()):
            return Response(
                {"error": "This batch is closed, so its entries cannot be deleted."},
                status=400)
        with transaction.atomic():
            delete_entries(qs)
        return Response({"message": f"Deleted {count} entries"})


# --- Farmer GC Payment -------------------------------------------------------
#
# Money paid to a farmer against their growing charge. The web's own ``_save`` writes each row as a
# payment of its own (so a farmer can be told one number that means only theirs), fills the narration
# and books the payment with ``gc_posting`` inside the same transaction. This calls that function
# unchanged; a delete cancels the booking first, as the web's does.

class _ShimRequest:
    """Stand-in for the request ``views_gc_payment._save`` reads: ``.POST`` and ``.user``."""

    def __init__(self, post: dict, user):
        self.POST = post
        self.FILES = {}
        self.user = user
        self.method = "POST"


def _load_gc_payment(o) -> dict:
    return {
        "header": {"date": _s(o.date)},
        "items": [{
            "farm": _s(ln.farm_id), "batch": _s(ln.batch_id), "pay_type": ln.pay_type or "GC Pay",
            "mode": ln.mode or "Cash", "pay_account": _s(ln.pay_account_id),
            "gc_amount": _s(ln.gc_amount), "amount": _s(ln.amount),
            "bank_charges": _s(ln.bank_charges), "reference_no": ln.reference_no or "",
            "remarks": ln.remarks or "",
            "narration": ("" if o.narration == o.compose_narration() else o.narration),
        } for ln in o.lines.all()],
    }


def _write_gc_payment(request, payment) -> Response:
    import json

    data = request.data.dict() if hasattr(request.data, "dict") else dict(request.data)
    lines = data.pop("lines", None)
    if lines is None:
        lines = data.pop("items", None)
    if isinstance(lines, str):
        try:
            lines = json.loads(lines)
        except json.JSONDecodeError:
            lines = []
    post = {k: ("" if v is None else v) for k, v in data.items()}
    post["lines_json"] = json.dumps(lines or [])
    try:
        saved = gc_web._save(_ShimRequest(post, request.user), payment)
    except DjangoValidationError as exc:
        raise ValidationError(" ".join(exc.messages) if hasattr(exc, "messages") else str(exc))
    return Response({"ids": [p.id for p in saved], "payment_nos": [p.payment_no for p in saved],
                     "message": "GC payment saved."}, status=201)


class GCPaymentWriteView(V1ViewMixin, APIView):
    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "farmer_gc_payment"
    record_model = FarmerGCPayment

    def get(self, request, pk):
        instance = FarmerGCPayment.objects.prefetch_related("lines").filter(pk=pk).first()
        if not instance:
            raise NotFound("GC payment not found.")
        return Response(_load_gc_payment(instance))

    def post(self, request):
        return _write_gc_payment(request, FarmerGCPayment())

    def put(self, request, pk):
        instance = FarmerGCPayment.objects.filter(pk=pk).first()
        if not instance:
            raise NotFound("GC payment not found.")
        return _write_gc_payment(request, instance)

    def delete(self, request, pk):
        instance = FarmerGCPayment.objects.filter(pk=pk).first()
        if not instance:
            raise NotFound("GC payment not found.")
        with transaction.atomic():
            # Unpost before deleting: the voucher is found through a link to this record.
            gc_posting.reverse_if_posted(instance, user=request.user, reason="Payment deleted")
            instance.delete()
        return Response({"deleted": True})


# --- Farmer Rearing Charges (growing-charge settlement) ----------------------
#
# The phone's "Add Rearing Charges". Every answer comes from the web page's own views: the batch and
# scheme lists, the worked-out figures, and the save — which checks the stock balances, closes the
# batch and posts the charge exactly as the website does. Add only: correcting, unlocking and deleting
# a settlement stay on the website.

class _GCFormView(V1ViewMixin, APIView):
    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "gc_settlement"
    record_model = GrowingChargeSettlement


def _batch_in_reach(user, batch_id):
    """The batch, when it is on a farm this user may work with."""
    if not str(batch_id or "").isdigit():
        return False
    return web._scope_rows(user, BroilerBatch.objects.all(), farm_field="broiler_farm").filter(
        id=batch_id).exists()


class GCSettlementFarmsView(_GCFormView):
    def get(self, request):
        farms = farms_for(request.user, BroilerFarm.objects.order_by("farm_name"))
        return Response([{"id": f.id, "farm_name": f.farm_name} for f in farms])


class GCSettlementBatchesView(_GCFormView):
    def get(self, request):
        farm = request.query_params.get("farm")
        if not (str(farm or "").isdigit() and web._farm_in_scope(request.user, farm)):
            return Response([])
        return _delegate(web.gc_settlement_batches, request)


class GCSettlementSchemesView(_GCFormView):
    def get(self, request):
        if not _batch_in_reach(request.user, request.query_params.get("batch")):
            raise NotFound("Batch not found.")
        return _delegate(web.gc_settlement_schemes, request)


class GCSettlementFiguresView(_GCFormView):
    def get(self, request):
        if not _batch_in_reach(request.user, request.query_params.get("batch")):
            raise NotFound("Batch not found.")
        return _delegate(web.gc_settlement_autofill_api, request)


class GCSettlementCreateView(_GCFormView):
    def post(self, request):
        data = request.data.dict() if hasattr(request.data, "dict") else dict(request.data)
        # Both marked required on the web form; the web's own save fails on an empty one.
        for name, label in (("batch", "Batch"), ("scheme", "Scheme Name")):
            if not str(data.get(name) or "").isdigit():
                raise ValidationError(f"Select a {label}.")
        for name in web.GC_SETTLEMENT_INPUT_FIELDS:
            value = data.get(name)
            if value not in (None, ""):
                try:
                    if not Decimal(str(value)).is_finite():
                        raise InvalidOperation
                except InvalidOperation:
                    raise ValidationError(f"{name.replace('_', ' ').capitalize()} must be a number.")
        if data.get("gc_date"):
            try:
                date.fromisoformat(str(data["gc_date"]))
            except ValueError:
                raise ValidationError("GC Date is not a date.")

        # What the web's ``post`` reads: a JSON body and who is asking.
        web_request = SimpleNamespace(body=json.dumps(data).encode(), user=request.user)
        with transaction.atomic():
            return _delegate(web.GCSettlementAPI().post, web_request)


class GCPaymentFormView(V1ViewMixin, APIView):
    """What the web's payment grid shows beside a row: the number the next
    payment will be given, and what is still owed on the chosen batch."""
    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "farmer_gc_payment"
    record_model = FarmerGCPayment

    def get(self, request):
        batch = request.query_params.get("batch")
        outstanding = "0.00"
        if batch:
            if not _batch_in_reach(request.user, batch):
                raise NotFound("Batch not found.")
            outstanding = _delegate(gc_web.farmer_gc_payment_gc_amount,
                                    request).data["outstanding"]
        return Response({"next_no": FarmerGCPayment._next_payment_no(),
                         "outstanding": outstanding})


class GCPaymentBatchesView(V1ViewMixin, APIView):
    """The web grid's Batch list: every batch of the farm, closed ones too,
    since a growing charge is settled as the batch closes."""
    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "farmer_gc_payment"
    record_model = FarmerGCPayment

    def get(self, request):
        farm = str(request.query_params.get("farm") or "")
        if not (farm.isdigit() and farms_for(
                request.user, BroilerFarm.objects.all()).filter(id=farm).exists()):
            raise NotFound("Farm not found.")
        return _delegate(gc_web.farmer_gc_payment_batches, request)


class GCPaymentChoicesView(V1ViewMixin, APIView):
    """The web grid's Mode and Code lists: modes from the Payment Mode master,
    and which Bank/Cash accounts each one may pay from."""
    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "farmer_gc_payment"
    record_model = FarmerGCPayment

    def get(self, request):
        from account.services.bank_cash import (active_payment_modes, bank_cash_accounts,
                                                payment_mode_map)
        return Response({
            "modes": active_payment_modes("payment"),
            "mode_map": payment_mode_map("payment"),
            "accounts": [{"id": a.id, "label": f"{a.code} - {a.description}"}
                         for a in bank_cash_accounts()],
        })


def write_urls() -> list:
    """URL patterns for the broiler document write endpoints."""
    return [
        path("broiler/gc-settlements/print/<int:pk>", GCSettlementPrintView.as_view(),
             name="broiler-gc-settlements-print"),
        path("broiler/gc-settlements/form/farms", GCSettlementFarmsView.as_view(),
             name="broiler-gc-settlements-farms"),
        path("broiler/gc-settlements/form/batches", GCSettlementBatchesView.as_view(),
             name="broiler-gc-settlements-batches"),
        path("broiler/gc-settlements/form/schemes", GCSettlementSchemesView.as_view(),
             name="broiler-gc-settlements-schemes"),
        path("broiler/gc-settlements/form/figures", GCSettlementFiguresView.as_view(),
             name="broiler-gc-settlements-figures"),
        path("broiler/gc-settlements/save", GCSettlementCreateView.as_view(),
             name="broiler-gc-settlements-save"),
        path("broiler/bird-sale-receipts/save", BirdSaleReceiptWriteView.as_view(),
             name="broiler-receipts-save-new"),
        path("broiler/bird-sale-receipts/save/<int:pk>", BirdSaleReceiptWriteView.as_view(),
             name="broiler-receipts-save"),
        path("broiler/gc-payments/form", GCPaymentFormView.as_view(),
             name="broiler-gc-payments-form"),
        path("broiler/gc-payments/form/batches", GCPaymentBatchesView.as_view(),
             name="broiler-gc-payments-batches"),
        path("broiler/gc-payments/form/choices", GCPaymentChoicesView.as_view(),
             name="broiler-gc-payments-choices"),
        path("broiler/gc-payments/save", GCPaymentWriteView.as_view(),
             name="broiler-gc-payments-save-new"),
        path("broiler/gc-payments/save/<int:pk>", GCPaymentWriteView.as_view(),
             name="broiler-gc-payments-save"),
        path("broiler/location-captures/save",
             FarmLocationCaptureWriteView.as_view(), name="broiler-captures-save-new"),
        path("broiler/location-captures/<int:pk>/fill",
             FarmCaptureFillView.as_view(), name="broiler-captures-fill"),
        path("broiler/location-captures/<int:pk>/clear",
             FarmCaptureClearView.as_view(), name="broiler-captures-clear"),
        path("broiler/farmer-farm-setup-requests/<int:pk>/clear-location",
             FarmerFarmSetupRequestClearLocationView.as_view(), name="broiler-ffsr-clear-location"),
        path("broiler/location-captures/save/<int:pk>",
             FarmLocationCaptureWriteView.as_view(), name="broiler-captures-save"),
        path("broiler/daily-entries/group",
             DailyEntryGroupDeleteView.as_view(), name="broiler-daily-entries-group-delete"),
        path("broiler/batches/save", BroilerBatchWriteView.as_view(),
             name="broiler-batches-save-new"),
        path("broiler/batches/save/<int:pk>", BroilerBatchWriteView.as_view(),
             name="broiler-batches-save"),
        path("broiler/medicine-entries/save", MedicineEntryWriteView.as_view(),
             name="broiler-medicine-entries-save-new"),
        path("broiler/medicine-entries/save/<int:pk>", MedicineEntryWriteView.as_view(),
             name="broiler-medicine-entries-save"),
        path("broiler/farmer-farm-setup-requests/save",
             FarmerFarmSetupRequestWriteView.as_view(), name="broiler-ffsr-save-new"),
        path("broiler/farmer-farm-setup-requests/save/<int:pk>",
             FarmerFarmSetupRequestWriteView.as_view(), name="broiler-ffsr-save"),
    ]
