"""Change-request infrastructure shared across the whole ERP.

A user who lacks the edit/delete right on a transaction tab can still raise
a request for one; a user who holds the right reviews and applies it. The
``ChangeRequest`` model (hatchery/models.py) is deliberately generic — it
carries a ``module`` string rather than a model FK — because the workflow
does not belong to hatchery, only its first seven modules happened to.

Each module registers itself into ``CHANGE_REQUEST_HANDLERS`` from its own
app's views.py (import this module, then assign a key), rather than this
file importing every app's models — that would make every transaction
module a hard dependency of hatchery, the wrong way round.
"""
import json
import logging

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone as _tz
from django.utils.decorators import method_decorator
from django.views import View

from user.access import user_can

from .models import ChangeRequest

logger = logging.getLogger(__name__)

#: module key -> handler dict. Populated by every app's views.py at import
#: time (Django loads every app's views before the first request, via
#: urls.py's own imports, so lookups here — which only ever happen at
#: request time — always see every app's registrations).
#:
#: Handler shape: {
#:     "api": "/foo_api/",              # GET <api><id>/ loads the current record
#:     "label": "Human Name",
#:     "tab": "foo_list",                # permission tab_code reviewed against
#:     "model": FooModel,
#:     "save": lambda data, oid: FooAPI()._save(data, oid),
#:     "number": lambda obj: obj.display_field,
#: }
CHANGE_REQUEST_HANDLERS = {}


class BaseAPIView(View):
    """Same error-handling shape as hatchery.views.BaseAPIView, duplicated
    rather than imported so this module never has to import hatchery.views
    (which imports every transaction app right back)."""

    def handle_exception(self, e: Exception) -> JsonResponse:
        logger.error(f"Error in {self.__class__.__name__}: {str(e)}", exc_info=True)
        if isinstance(e, ValidationError):
            message = " ".join(e.messages) if hasattr(e, "messages") else str(e)
            return JsonResponse({"error": message}, status=400)
        return JsonResponse({"error": "An unexpected error occurred."}, status=500)

    def refuse(self, e: Exception) -> JsonResponse:
        """For a save inside ``transaction.atomic``: undo what was written, then
        answer. Catching the error there would otherwise commit half a change."""
        transaction.set_rollback(True)
        return self.handle_exception(e)


@method_decorator(login_required, name="dispatch")
class ChangeRequestListTemplateView(View):
    def get(self, request):
        return render(request, "change_request_list.html")


def _record_url(handler, user):
    """The page the record actually lives on, or "" if this user cannot open it.

    Every handler registers the permission tab it is reviewed against, and a
    tab's code is also the URL name of its page — see ``URLNAME_TO_TAB``, which
    maps a tab's code to itself. So the tab is enough to find the page, without
    each of the twenty-nine modules having to register a second thing that would
    be forgotten by the thirtieth.

    Withheld from a reviewer who lacks access to that tab: offering a link that
    can only end in a permission error is worse than showing none, and the
    reviewer can still read the record through the proposed-changes view.
    """
    tab = handler.get("tab", "")
    if not tab or not user_can(user, tab, "view"):
        return ""
    try:
        return reverse(tab)
    except NoReverseMatch:
        # A module whose tab code is not its page's url name. Not fatal - the
        # record simply shows as plain text, as it did before this existed.
        logger.warning("Change request: no page url for tab %r", tab)
        return ""


def _date_field(model):
    """The field that carries a record's own date, or None.

    The first plain DateField on the model. auto_now / auto_now_add fields are
    skipped: those are when the row was typed, not when the transaction
    happened, and a register filters on the latter.

    Found from the model rather than registered per module, for the same reason
    the page url is: twenty-nine registrations kept in step is twenty-nine
    chances for the thirtieth to be forgotten.
    """
    for field in model._meta.fields:
        if isinstance(field, models.DateField) and not isinstance(field, models.DateTimeField):
            if getattr(field, "auto_now", False) or getattr(field, "auto_now_add", False):
                continue
            return field.name
    return None


def record_dates(change_requests):
    """Which records still exist, and on what date, a query per module.

    Returns ``{(module, object_id): "YYYY-MM-DD" or ""}``. A key that is absent
    means the record is gone — an approved deletion request, most often — and
    the caller drops the link rather than sending a reviewer to a register that
    cannot contain it. A key present with an empty value is a record that simply
    has no date on it.

    One query per module rather than one per row: the register loads three
    hundred requests at a time, and a lookup per row would be three hundred
    queries to decorate a column.
    """
    by_module = {}
    for cr in change_requests:
        by_module.setdefault(cr.module, set()).add(cr.object_id)

    dates = {}
    for module, ids in by_module.items():
        handler = CHANGE_REQUEST_HANDLERS.get(module)
        model = handler.get("model") if handler else None
        if not model:
            continue
        field = _date_field(model)
        columns = ["id"] + ([field] if field else [])
        for row in model.objects.filter(id__in=ids).values_list(*columns):
            pk, value = (row[0], row[1] if field else None)
            dates[(module, pk)] = value.isoformat() if value else ""
    return dates


def _change_request_to_dict(cr, user, dates=None):
    handler = CHANGE_REQUEST_HANDLERS.get(cr.module, {})
    return {
        "id": cr.id, "module": cr.module, "module_label": handler.get("label", cr.module),
        "object_id": cr.object_id, "object_label": cr.object_label,
        "action": cr.action, "action_label": cr.get_action_display(),
        "status": cr.status, "note": cr.note,
        "payload": cr.payload,
        "requested_by": cr.requested_by.username,
        "requested_at": _tz.localtime(cr.requested_at).strftime("%Y-%m-%d %H:%M"),
        "reviewed_by": cr.reviewed_by.username if cr.reviewed_by else "",
        "reviewed_at": _tz.localtime(cr.reviewed_at).strftime("%Y-%m-%d %H:%M") if cr.reviewed_at else "",
        "review_note": cr.review_note,
        "can_review": user_can(user, handler.get("tab", ""), cr.action) if handler else False,
        "detail_api": handler.get("api", ""),
        # No link once the record is gone — an approved deletion leaves the
        # request on this page but nothing for it to point at, and a link to a
        # register that cannot contain it reads as the register being broken.
        "record_url": (_record_url(handler, user)
                       if handler and (cr.module, cr.object_id) in (dates or {})
                       else ""),
        # The register the link lands on filters by date and opens on today or
        # the last week, so a link to an older record would show an empty page.
        # The date travels with the link and the page opens on it.
        "record_date": (dates or {}).get((cr.module, cr.object_id), ""),
    }


def _requests_in_reach(user, change_requests, limits):
    """The requests about records this user may read.  A request carries the
    record's contents, so it follows the same limits as the record.

    Whoever raised or reviewed one keeps seeing it.  Once the record is gone
    there is no place left to check, so for a kind that belongs to places a
    limited user sees only those two cases.
    """
    from user.services.record_reach import names_places, reach

    wanted = {}
    for cr in change_requests:
        wanted.setdefault(cr.module, set()).add(cr.object_id)
    records = {}
    for module, ids in wanted.items():
        model = CHANGE_REQUEST_HANDLERS.get(module, {}).get("model")
        if model:
            records.update({(module, pk): record for pk, record
                            in model.objects.in_bulk(ids).items()})

    kept = []
    for cr in change_requests:
        if user.pk in (cr.requested_by_id, cr.reviewed_by_id):
            kept.append(cr)
            continue
        record = records.get((cr.module, cr.object_id))
        if record is None:
            model = CHANGE_REQUEST_HANDLERS.get(cr.module, {}).get("model")
            if model and not names_places(model):
                kept.append(cr)
        elif reach(user, record, limits=limits)[0]:
            kept.append(cr)
    return kept


#: Payload fields whose labels are the names of places.
_PLACE_LABELS = {"farm": "farm", "batch": "batch",
                 "warehouse": "warehouse", "storage_location": "warehouse"}


def _ids_named(payload, found):
    """The places the shown requests themselves name, so their diff can still
    put a name on the far end of a movement that is the user's to read."""
    if isinstance(payload, dict):
        for key, value in payload.items():
            if key in _PLACE_LABELS and isinstance(value, (str, int)):
                found[_PLACE_LABELS[key]].add(str(value))
            else:
                _ids_named(value, found)
    elif isinstance(payload, list):
        for value in payload:
            _ids_named(value, found)


def _labels_in_reach(user, labels, change_requests, limits):
    from broiler.models import BroilerBatch
    from user.services.record_reach import records_in_reach

    from .models import DeliveryChallan, EggGrading, EggPurchase

    # The labels that are other records' numbers.
    for key, model in (("grading", EggGrading), ("purchase_invoice", EggPurchase),
                       ("delivery_challan", DeliveryChallan)):
        shown = {str(pk) for pk in records_in_reach(user, model.objects.all())
                 .values_list("id", flat=True)}
        labels[key] = {pk: name for pk, name in labels[key].items() if pk in shown}

    named = {"farm": set(), "batch": set(), "warehouse": set()}
    for cr in change_requests:
        _ids_named(cr.payload, named)

    farms, offices = limits["farm"], limits["warehouse"]
    batches = None if farms is None else set(
        BroilerBatch.objects.filter(broiler_farm_id__in=farms)
        .values_list("id", flat=True))
    for key, kind, ids in (("farm", "farm", farms), ("batch", "batch", batches),
                           ("warehouse", "warehouse", offices),
                           ("storage_location", "warehouse", offices)):
        if ids is None:
            continue
        shown = {str(pk) for pk in ids} | named[kind]
        labels[key] = {pk: name for pk, name in labels[key].items() if pk in shown}
    return labels


@method_decorator(login_required, name="dispatch")
class ChangeRequestAPI(BaseAPIView):
    @staticmethod
    def _fk_labels():
        """id -> human label per payload field name, so the diff viewer can show
        names instead of raw foreign-key ids (both current and proposed sides).

        Extended by each module as it registers — a field name absent here
        just shows its raw id, so leaving one out is never a hard failure.
        """
        from account.models import ChartOfAccount
        from broiler.models import BroilerBatch, BroilerFarm
        from hatchery_master.models import Hatchery, Setter
        from inventory.models import Item, Warehouse
        from purchase.models import Supplier
        from sales.models import Customer

        from .models import DeliveryChallan, EggGrading, EggPurchase, TraySetting

        items = {str(i.id): f"{i.item_code} - {i.description}" for i in Item.objects.all()}
        warehouses = {str(w.id): w.name for w in Warehouse.objects.all()}
        accounts = {str(a.id): f"{a.code} - {a.description}" for a in ChartOfAccount.objects.all()}
        return {
            "supplier": {str(s.id): s.name for s in Supplier.objects.all()},
            "customer": {str(c.id): c.name for c in Customer.objects.all()},
            "warehouse": warehouses,
            "storage_location": warehouses,
            "item": items,
            "hatch_item": items,
            "pay_account": accounts,
            "freight_account": accounts,
            "chart_of_account": accounts,
            "hatchery": {str(h.id): h.hatchery_name for h in Hatchery.objects.all()},
            "setter": {str(s.id): s.setter_no for s in Setter.objects.all()},
            "grading": {str(g.id): g.transaction_no for g in EggGrading.objects.all()},
            "purchase_invoice": {str(p.id): p.transaction_no for p in EggPurchase.objects.all()},
            "tray_setting": {str(t.id): t.setting_no for t in TraySetting.objects.all()},
            "delivery_challan": {str(d.id): d.challan_no for d in DeliveryChallan.objects.all()},
            "farm": {str(f.id): f.farm_name for f in BroilerFarm.objects.all()},
            "batch": {str(b.id): b.batch_name for b in BroilerBatch.objects.all()},
        }

    def get(self, request):
        try:
            from user.services.record_reach import limits_for

            requests_qs = list(ChangeRequest.objects
                               .select_related("requested_by", "reviewed_by").all()[:300])
            limits = limits_for(request.user)
            labels = self._fk_labels()
            if limits is not None:
                requests_qs = _requests_in_reach(request.user, requests_qs, limits)
                labels = _labels_in_reach(request.user, labels, requests_qs, limits)
            dates = record_dates(requests_qs)
            return JsonResponse({
                "requests": [_change_request_to_dict(cr, request.user, dates)
                             for cr in requests_qs],
                "labels": labels,
            })
        except Exception as e:
            return self.handle_exception(e)

    def post(self, request):
        """Create a change request: {module, object_id, action, payload?, note?}."""
        try:
            data = json.loads(request.body)
            handler = CHANGE_REQUEST_HANDLERS.get(data.get("module"))
            if not handler:
                raise ValidationError("Unknown module for change request.")
            if not user_can(request.user, handler["tab"], "view"):
                raise ValidationError("You do not have access to this module.")
            action = data.get("action")
            if action not in ("edit", "delete"):
                raise ValidationError("Invalid action.")
            obj = get_object_or_404(handler["model"], id=data.get("object_id"))
            from user.services.record_reach import reach
            if not reach(request.user, obj)[0]:
                return JsonResponse({"error": "Record not found."}, status=404)
            if action == "edit" and not data.get("payload"):
                raise ValidationError("No proposed changes supplied.")
            cr = ChangeRequest.objects.create(
                module=data["module"], object_id=obj.id,
                object_label=handler["number"](obj),
                action=action,
                payload=data.get("payload") if action == "edit" else None,
                note=data.get("note") or "",
                requested_by=request.user,
            )
            return JsonResponse({"id": cr.id, "message": "Change request submitted for approval."}, status=201)
        except Exception as e:
            return self.handle_exception(e)


def change_reason(cr) -> str:
    """The reason recorded against whatever an approved request changes: the
    requester's own note, led by the request's number so the correction can be
    traced back to it. Capped at the 255 characters the ledger stores."""
    head = f"Change request #{cr.pk}"
    note = " ".join((cr.note or "").split())
    return (f"{head}: {note}" if note else f"{head} approved")[:255]


def _set_change_reason(cr):
    """Put the reason on the alerts context for the rest of this request and
    return a function that puts back what was there."""
    from alerts import context as actx
    before = actx.get_extra_meta()
    actx.add_extra_meta(reason=change_reason(cr))
    return lambda: actx._extra_var.set(before)


@method_decorator(login_required, name="dispatch")
class ChangeRequestReviewAPI(BaseAPIView):
    """POST /change_request_api/<id>/approve|reject/ — reviewer must hold the
    matching edit/delete right on the target module's tab."""

    @transaction.atomic
    def post(self, request, id, decision):
        restore_reason = None
        try:
            cr = get_object_or_404(ChangeRequest, id=id)
            if cr.status != "pending":
                raise ValidationError("This request has already been reviewed.")
            handler = CHANGE_REQUEST_HANDLERS.get(cr.module)
            if not handler:
                raise ValidationError("Unknown module for change request.")
            if not user_can(request.user, handler["tab"], cr.action):
                return JsonResponse(
                    {"error": "You do not have permission to review this request."}, status=403)
            # The address carries the request's number, so the check on records
            # opened by number never sees which record is being changed.
            from user.services.record_reach import reach
            target = handler["model"].objects.filter(id=cr.object_id).first()
            if target is not None and not reach(request.user, target)[1]:
                return JsonResponse(
                    {"error": "This record is outside your limits, so you cannot "
                              "review a change to it."}, status=403)
            data = json.loads(request.body) if request.body else {}
            if decision == "approve":
                # What the requester wrote travels with the change: records
                # that keep a correction trail (the feed requirement ledger,
                # the alerts stream) read it from this context instead of
                # inventing "edited".
                restore_reason = _set_change_reason(cr)
                obj = handler["model"].objects.filter(id=cr.object_id).first()
                if obj is None:
                    raise ValidationError("The record no longer exists.")
                if cr.action == "delete":
                    # Snapshotted before the row is gone, so a reviewer can
                    # still see what was deleted after the fact — without
                    # this, cr.payload stays null for a deletion (there is
                    # nothing "proposed" to store at request time) and the
                    # record itself is no longer fetchable once removed.
                    detail_fn = handler.get("detail")
                    if detail_fn:
                        try:
                            snapshot = json.loads(json.dumps(detail_fn(obj), default=str))
                            # Letterhead data (name/GSTIN/bank details for
                            # printing), not a property of the record itself —
                            # the review screen has no renderer for a nested
                            # object and showing it serves no reviewer need.
                            snapshot.pop("company", None)
                            cr.payload = snapshot
                        except Exception:
                            logger.warning("Could not snapshot %s #%s before deletion", cr.module, cr.object_id)
                    # A stock-bearing document (Stock Transfer, Medicine
                    # Transfer, …) needs its recompute chain re-run after the
                    # row is gone, using the location/item captured before
                    # the delete — a bare .delete() would leave every later
                    # row's running "stock" column silently stale, with no
                    # signal anywhere that it happened. Handlers without that
                    # concern (every flat-record module so far) just omit
                    # "delete" and get the plain behaviour.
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
            cr.reviewed_at = _tz.now()
            cr.review_note = data.get("review_note") or ""
            cr.save()
            return JsonResponse({"message": f"Request {cr.status}."})
        except Exception as e:
            return self.refuse(e)
        finally:
            if restore_reason is not None:
                restore_reason()
