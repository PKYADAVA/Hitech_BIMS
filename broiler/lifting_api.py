"""Ready Bird Lifting — the phone's API.

Resources (registered in ``broiler.api``):

* ``broiler/lifting-challans``  — the challan, plus the actions start / finish /
  post / cancel, ``sync-weighments`` for an offline batch, and ``stock``.
* ``broiler/lifting-weighments`` — one row per weighment (edit / delete a row).
* ``broiler/lifting-photos``     — vehicle / dispatch evidence.

Rights are Bird Sale's (see ``api.permissions.MODEL_TABS``). The server decides
status, totals and posting; the client never sets them.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import F, Q, Sum
from django.utils import timezone
from rest_framework import serializers, status as http
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.renderers import BaseRenderer
from rest_framework.response import Response

from api.serializers import serializer_factory

from .models import LiftingChallan, LiftingPhoto, LiftingWeighment
from .services import lifting as svc


def _as_api_error(exc):
    msgs = getattr(exc, "messages", None) or [str(exc)]
    return ValidationError({"detail": msgs[0]} if len(msgs) == 1 else {"detail": msgs})


# --- serializers ---------------------------------------------------------

class LiftingWeighmentSerializer(serializer_factory(LiftingWeighment)):
    def validate(self, attrs):
        attrs = super().validate(attrs)
        challan = attrs.get("challan") or getattr(self.instance, "challan", None)
        if challan is not None and not challan.is_open:
            raise ValidationError({"detail": "This challan is %s; its weighments can no longer be changed."
                                   % challan.get_status_display().lower()})
        birds = attrs.get("birds", getattr(self.instance, "birds", None))
        weight = attrs.get("weight", getattr(self.instance, "weight", None))
        if birds is not None and birds <= 0:
            raise ValidationError({"birds": "Birds must be more than zero."})
        if weight is not None and Decimal(weight) <= 0:
            raise ValidationError({"weight": "Weight must be more than zero."})
        # Serial is the phone's running number; the unique constraint is the backstop,
        # this just words it.
        serial = attrs.get("serial", getattr(self.instance, "serial", None))
        if challan is not None and serial is not None:
            clash = LiftingWeighment.objects.filter(challan=challan, serial=serial)
            if self.instance is not None:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                raise ValidationError({"serial": "Serial %d is already recorded on this challan." % serial})
        return attrs


class LiftingChallanSerializer(serializer_factory(LiftingChallan, read_only=["status"])):
    """Challan write rules mirror the Bird Sale serializer: the batch is resolved from
    the farm and the farmer is the farm's own, never trusted from the client."""

    weighments = serializers.SerializerMethodField()
    files = serializers.SerializerMethodField()
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    invoice_prefill = serializers.SerializerMethodField()
    history = serializers.SerializerMethodField()
    bird_sale_no = serializers.SerializerMethodField()

    def get_bird_sale_no(self, obj):
        return obj.bird_sale.sale_no if obj.bird_sale_id else None

    def get_history(self, obj):
        """The audit trail, newest last. On the single-challan read only."""
        if not self.context.get("with_rows"):
            return None
        return [{"action": l.action, "detail": l.detail, "at": l.at,
                 "user": l.user.get_username() if l.user_id else ""}
                for l in obj.logs.select_related("user")]

    def get_weighments(self, obj):
        # Only on the single-challan read; a register page of challans carries just the totals.
        if not self.context.get("with_rows"):
            return None
        return [{"id": w.id, "serial": w.serial, "birds": w.birds, "weight": str(w.weight),
                 "source": w.source, "device_id": w.device_id, "captured_at": w.captured_at,
                 "client_uuid": str(w.client_uuid) if w.client_uuid else None}
                for w in obj.weighments.all()]

    def get_files(self, obj):
        return [{"id": p.id, "kind": p.kind, "url": p.image.url} for p in obj.photos.all() if p.image]

    def get_invoice_prefill(self, obj):
        """What the existing Bird Sale form is opened with. Only a posted, un-invoiced challan has one."""
        if obj.status != LiftingChallan.STATUS_POSTED or obj.bird_sale_id:
            return None
        return {
            "challan": obj.id, "challan_no": obj.challan_no, "date": obj.date.isoformat(),
            "sale_type": obj.sale_type, "customer": obj.customer_id, "farm": obj.farm_id,
            "batch": obj.batch_id, "birds": obj.total_birds, # The challan weighs to three decimals, the Bird Sale stores two: rounded here, once,
            # so the invoice form is opened with a figure it will accept.
            "net_weight": str(obj.total_weight.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            "avg_weight": str(obj.avg_weight.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)), "vehicle": obj.vehicle, "driver": obj.driver,
            "lifting_supervisor": obj.lifting_supervisor_id,
            "lifting_supervisor_other": obj.lifting_supervisor_other,
            "doc_no": obj.challan_no,
        }

    def validate(self, attrs):
        from .views import _resolve_batch

        attrs = super().validate(attrs)
        instance = self.instance
        if instance is None and not attrs.get("date"):
            # The model's default is a datetime; the API wants a date. Say today explicitly.
            attrs["date"] = timezone.localdate()
        if instance is not None and not instance.is_open:
            raise ValidationError({"detail": "This challan is %s and can no longer be edited."
                                   % instance.get_status_display().lower()})
        farm = attrs.get("farm") or getattr(instance, "farm", None)
        if farm is not None and (instance is None or "farm" in attrs or "batch" in attrs):
            chosen = attrs.get("batch")
            batch = _resolve_batch(farm.id, chosen.id if chosen else None)
            attrs["batch"] = batch
            if batch is not None and attrs.get("shed") is None and batch.shed_id:
                attrs["shed"] = batch.shed
            attrs["farmer"] = farm.farmer
        sale_type = attrs.get("sale_type") or getattr(instance, "sale_type", "customer")
        customer = attrs.get("customer", getattr(instance, "customer", None))
        if sale_type == "customer" and not customer:
            raise ValidationError({"customer": "Buyer is required for a Customer Sale."})
        if sale_type == "farmer":
            attrs["customer"] = None
        if "lifting_supervisor" in attrs or "lifting_supervisor_other" in attrs:
            picked = attrs.get("lifting_supervisor", getattr(instance, "lifting_supervisor", None))
            typed = attrs.get("lifting_supervisor_other", getattr(instance, "lifting_supervisor_other", "")) or ""
            attrs["lifting_supervisor_other"] = "" if picked else typed.strip()[:100]
        if "paper_signatures" in attrs:
            attrs["paper_signatures"] = [p for p in ("farmer", "buyer", "supervisor")
                                         if p in (attrs["paper_signatures"] or [])]
        if "checklist" in attrs:
            attrs["checklist"] = {k: bool((attrs["checklist"] or {}).get(k)) for k in LiftingChallan.CHECKLIST_KEYS}
        for sig in ("supervisor_signature", "buyer_signature", "farmer_signature"):
            if attrs.get(sig):
                strokes = attrs[sig]
                if not (isinstance(strokes, list) and len(strokes) <= 60 and all(
                        isinstance(s, list) and len(s) <= 2000 for s in strokes)):
                    raise ValidationError({sig: "The signature could not be read."})
        return attrs

    def create(self, validated_data):
        request = self.context.get("request")
        if request is not None and not validated_data.get("entry_by"):
            validated_data["entry_by"] = request.user
        challan = super().create(validated_data)
        svc.log(challan, "create", getattr(request, "user", None))
        return challan


class LiftingPhotoSerializer(serializer_factory(LiftingPhoto)):
    def validate(self, attrs):
        attrs = super().validate(attrs)
        challan = attrs.get("challan") or getattr(self.instance, "challan", None)
        kind = attrs.get("kind") or getattr(self.instance, "kind", None)
        if challan is not None and kind:
            held = LiftingPhoto.objects.filter(challan=challan, kind=kind)
            if self.instance is not None:
                held = held.exclude(pk=self.instance.pk)
            if held.count() >= LiftingPhoto.MAX_PER_KIND:
                raise ValidationError({"image": "This challan already has %d %s photos."
                                       % (LiftingPhoto.MAX_PER_KIND, kind)})
        return attrs


# --- viewset behaviour ---------------------------------------------------

class _AnyAccept(BaseRenderer):
    """Lets the print sheet be asked for with any Accept header.

    The action returns a ready-made HttpResponse, which DRF never renders, but it still negotiates the
    Accept header first and answers 406 when no renderer matches. The API's renderers speak JSON only,
    so a caller asking for text/html would be refused before the view ran.
    """

    media_type = "*/*"
    format = "html"

    def render(self, data, accepted_media_type=None, renderer_context=None):
        return data if isinstance(data, (bytes, str)) else b""


class _ChallanActions:
    """Mixed ahead of the generic viewset for ``broiler/lifting-challans``."""

    def get_queryset(self):
        return (super().get_queryset()
                .select_related("farm", "batch", "customer", "farmer", "shed", "lifting_supervisor"))

    def get_serializer_context(self):
        ctx = super().get_serializer_context()
        # The rows ride along when one challan is opened or acted on, not on every register page.
        ctx["with_rows"] = bool(getattr(self, "detail", False))
        return ctx

    def create(self, request, *args, **kwargs):
        # A retry of a create that already landed returns that challan rather than a second one.
        raw = request.data.get("client_uuid")
        if raw:
            existing = self.get_queryset().filter(client_uuid=raw).first()
            if existing is not None:
                self.detail = True
                return Response(self.get_serializer(existing).data, status=http.HTTP_200_OK)
        return super().create(request, *args, **kwargs)

    TIMING_FIELDS = ("lift_start", "lift_end", "vehicle_out")

    def perform_update(self, serializer):
        """A time that was already recorded and is then changed is a correction: it is logged."""
        before = {f: getattr(serializer.instance, f) for f in self.TIMING_FIELDS}
        super().perform_update(serializer)
        challan = serializer.instance
        for f in self.TIMING_FIELDS:
            old, new = before[f], getattr(challan, f)
            if old and old != new:
                fmt = lambda v: timezone.localtime(v).strftime("%d-%m-%Y %H:%M") if v else "cleared"
                svc.log(challan, "timing", self.request.user, "%s: %s -> %s" % (f.replace("_", " "), fmt(old), fmt(new)))

    def destroy(self, request, *args, **kwargs):
        challan = self.get_object()
        if challan.status not in (LiftingChallan.STATUS_DRAFT, LiftingChallan.STATUS_CANCELLED):
            raise ValidationError({"detail": "Only a draft or cancelled challan can be deleted. Cancel it first."})
        return super().destroy(request, *args, **kwargs)

    def _respond(self, challan):
        self.detail = True
        return Response(self.get_serializer(challan).data)

    @action(detail=True, methods=["post"])
    def start(self, request, pk=None):
        challan = self.get_object()
        try:
            return self._respond(svc.start(challan, request.user))
        except DjangoValidationError as exc:
            raise _as_api_error(exc)

    @action(detail=True, methods=["post"])
    def finish(self, request, pk=None):
        challan = self.get_object()
        try:
            return self._respond(svc.finish(challan, request.user))
        except DjangoValidationError as exc:
            raise _as_api_error(exc)

    # Named post_challan, not post: a method called ``post`` would replace the viewset's own
    # handler for every POST, create included. The URL is still .../post/.
    @action(detail=True, methods=["post"], url_path="post")
    def post_challan(self, request, pk=None):
        challan = self.get_object()
        try:
            expected = None
            if request.data.get("expected_birds") is not None and request.data.get("expected_weight") is not None:
                expected = (request.data["expected_birds"], request.data["expected_weight"])
            challan, already = svc.post(challan, request.user, expected)
        except DjangoValidationError as exc:
            raise _as_api_error(exc)
        self.detail = True
        data = dict(self.get_serializer(challan).data)
        data["already_posted"] = already
        return Response(data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        challan = self.get_object()
        try:
            return self._respond(svc.cancel(challan, request.user, str(request.data.get("reason", ""))))
        except DjangoValidationError as exc:
            raise _as_api_error(exc)

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        """Take a posted challan back for correction. Needs the Edit tick, and a reason."""
        from user.access import user_can

        challan = self.get_object()
        if not user_can(request.user, "ready_bird_lifting_list", "edit"):
            raise PermissionDenied("You may not reopen a posted challan.")
        try:
            return self._respond(svc.reopen(challan, request.user, str(request.data.get("reason", ""))))
        except DjangoValidationError as exc:
            raise _as_api_error(exc)

    @action(detail=True, methods=["post"], url_path="sync-weighments")
    def sync_weighments(self, request, pk=None):
        """Upload weighments taken offline. Safe to repeat.

        Append mode (default): a row already on the server (same ``client_uuid``) is skipped,
        and a serial held by a *different* row is reported back as a conflict.

        ``replace: true``: the phone's list is the whole truth for rows the phone knows about —
        existing rows are updated in place (so an edited weight or a renumbered serial lands),
        and rows the phone has deleted are deleted. A row on the server that the phone has
        never seen (``known_uuids`` lists the ones it has) was added from another device: it is
        kept and reported as a conflict, not silently removed.
        """
        challan = self.get_object()
        if not challan.is_open:
            raise ValidationError({"detail": "This challan is %s; weighments can no longer be added."
                                   % challan.get_status_display().lower()})
        rows = request.data.get("weighments")
        if not isinstance(rows, list):
            raise ValidationError({"weighments": "Send a list of weighments."})
        replace = bool(request.data.get("replace"))
        known = {str(u) for u in (request.data.get("known_uuids") or [])}
        saved, conflicts = [], []

        with transaction.atomic():
            existing = {str(w.client_uuid): w
                        for w in challan.weighments.select_for_update() if w.client_uuid}
            audit = svc.was_reopened(challan)
            before = {u: (w.serial, w.birds, str(w.weight)) for u, w in existing.items()} if audit else {}
            incoming = {str(r.get("client_uuid")) for r in rows if r.get("client_uuid")}

            if replace:
                for uid, w in list(existing.items()):
                    if uid in incoming:
                        continue
                    if uid in known:
                        w.delete()
                        del existing[uid]
                    else:
                        conflicts.append({"client_uuid": uid, "serial": w.serial,
                                          "errors": "Added from another device; kept."})
                # Rows about to be renumbered step out of the way first, so two rows swapping
                # serials do not trip the unique constraint halfway through.
                LiftingWeighment.objects.filter(
                    pk__in=[existing[u].pk for u in incoming if u in existing]
                ).update(serial=F("serial") + 1_000_000)

            for raw in rows:
                uid = str(raw.get("client_uuid") or "")
                if not uid:
                    conflicts.append({"client_uuid": None, "serial": raw.get("serial"),
                                      "errors": "Each weighment needs a client_uuid."})
                    continue
                if uid in existing and not replace:
                    saved.append({"client_uuid": uid, "duplicate": True})
                    continue
                inst = existing.get(uid)
                ser = LiftingWeighmentSerializer(inst, data={**raw, "challan": challan.id},
                                                 context={"request": request}, partial=inst is not None)
                if not ser.is_valid():
                    conflicts.append({"client_uuid": uid, "serial": raw.get("serial"), "errors": ser.errors})
                    continue
                try:
                    with transaction.atomic():
                        row = ser.save()
                except (IntegrityError, DjangoValidationError) as exc:
                    conflicts.append({"client_uuid": uid, "serial": raw.get("serial"), "errors": str(exc)})
                    continue
                saved.append({"client_uuid": uid, "id": row.id, "serial": row.serial})

        if audit:
            # A reopened challan is being corrected: say exactly which rows moved.
            now = {str(w.client_uuid): (w.serial, w.birds, str(w.weight))
                   for w in challan.weighments.all() if w.client_uuid}
            fmt = lambda t: "#%s %s birds %s kg" % t
            for uid, new in now.items():
                if uid not in before:
                    svc.log(challan, "row_add", request.user, fmt(new))
                elif before[uid][1:] != new[1:]:
                    svc.log(challan, "row_edit", request.user, "%s -> %s" % (fmt(before[uid]), fmt(new)))
            for uid, old in before.items():
                if uid not in now:
                    svc.log(challan, "row_delete", request.user, fmt(old))
        challan.recompute_totals()
        if saved and challan.status == LiftingChallan.STATUS_DRAFT:
            svc.start(challan, request.user)
        challan.refresh_from_db()
        return Response({"saved": saved, "conflicts": conflicts,
                         "total_birds": challan.total_birds, "total_weight": str(challan.total_weight),
                         "avg_weight": str(challan.avg_weight), "status": challan.status})

    @action(detail=True, methods=["get"], url_path="print-html", renderer_classes=[_AnyAccept])
    def print_html(self, request, pk=None):
        """The Ready Bird Delivery Challan exactly as the website prints it, for the phone's Print and Share.

        One template (``lifting_print.html``) draws the pink form for both, so the paper from the phone and
        from the website cannot drift apart. It is the page without its Print/Close bar. A cancelled challan
        has nothing to print, as on the website.
        """
        from django.http import Http404, HttpResponse
        from django.template.loader import render_to_string

        from .lifting_web import _challan_context

        challan = self.get_object()
        if challan.status == LiftingChallan.STATUS_CANCELLED:
            raise Http404("This challan was cancelled.")
        context = _challan_context(request, challan)
        context["hide_toolbar"] = True
        html = render_to_string("lifting_print.html", context, request=request)
        return HttpResponse(html, content_type="text/html; charset=utf-8")

    @action(detail=False, methods=["get"])
    def stock(self, request):
        """The flock the lifting comes from, and the feed on hand at the farm."""
        farm = request.query_params.get("farm")
        if not farm:
            raise ValidationError({"farm": "Choose a farm."})
        snap = svc.stock_snapshot(farm, request.query_params.get("batch"))
        snap["feed"] = svc.feed_balance(farm)
        return Response(snap)

    @action(detail=False, methods=["get"])
    def summary(self, request):
        """Dashboard tiles: today's posted liftings with their birds and weight, and challans still open."""
        from django.utils import timezone

        today = timezone.localdate()
        qs = self.filter_queryset(self.get_queryset())
        todays = qs.filter(date=today, status=LiftingChallan.STATUS_POSTED)
        agg = todays.aggregate(b=Sum("total_birds"), w=Sum("total_weight"))
        pending = qs.filter(Q(status=LiftingChallan.STATUS_PENDING) | Q(status=LiftingChallan.STATUS_IN_PROGRESS)
                            | Q(status=LiftingChallan.STATUS_DRAFT)).count()
        return Response({"today_count": todays.count(), "birds": int(agg["b"] or 0),
                         "weight": str(agg["w"] or 0), "pending_challans": pending})


class _WeighmentRecompute:
    """Every change to a weighment re-derives the challan's totals and wakes a draft."""

    def _touched(self, challan):
        challan.recompute_totals()
        if challan.status == LiftingChallan.STATUS_DRAFT:
            svc.start(challan, self.request.user)

    def create(self, request, *args, **kwargs):
        raw = request.data.get("client_uuid")
        if raw:
            existing = LiftingWeighment.objects.filter(client_uuid=raw).first()
            if existing is not None:
                return Response(self.get_serializer(existing).data, status=http.HTTP_200_OK)
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        super().perform_create(serializer)
        self._audit(serializer.instance.challan, "add", self._row(serializer.instance))
        self._touched(serializer.instance.challan)

    def _audit(self, challan, what, row):
        """After a correction to a reopened challan, every row change is on the record."""
        if svc.was_reopened(challan):
            svc.log(challan, "row_" + what, self.request.user, row)

    @staticmethod
    def _row(w):
        return "#%s %s birds %s kg" % (w.serial, w.birds, w.weight)

    def perform_update(self, serializer):
        before = self._row(serializer.instance)
        super().perform_update(serializer)
        self._audit(serializer.instance.challan, "edit",
                    "%s -> %s" % (before, self._row(serializer.instance)))
        self._touched(serializer.instance.challan)

    def perform_destroy(self, instance):
        challan = instance.challan
        self._audit(challan, "delete", self._row(instance))
        try:
            super().perform_destroy(instance)
        except DjangoValidationError as exc:
            raise _as_api_error(exc)
        self._touched(challan)
