import json
import logging
import re

from django.db import DatabaseError, IntegrityError, transaction
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .models import IdempotencyRecord

logger = logging.getLogger(__name__)

HEADER = "HTTP_IDEMPOTENCY_KEY"
# What the phone tells us about an entry that waited on the device.
OFFLINE_NO_HEADER = "HTTP_X_OFFLINE_NO"
OFFLINE_AT_HEADER = "HTTP_X_OFFLINE_CREATED_AT"
DEVICE_HEADER = "HTTP_X_DEVICE_ID"
# Checksums of the photos that travel with the write (see _parse_evidence).
EVIDENCE_HEADER = "HTTP_X_EVIDENCE"
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
API_PREFIX = "/api/"

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_MAX_EVIDENCE_HEADER = 4000
_MAX_EVIDENCE_FILES = 12


def _parse_evidence(raw):
    """The photo checksums the phone reported, cleaned, or None.

    The header is written by the phone, so nothing in it is trusted: it is size
    capped, must be a JSON list, and only well-formed entries are kept, with
    every string clipped. Never fatal — a write whose evidence cannot be read
    is still a write the ERP wants, so a bad header just records nothing.
    """
    if not raw or len(raw) > _MAX_EVIDENCE_HEADER:
        return None
    try:
        items = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(items, list):
        return None
    kept = []
    for item in items[:_MAX_EVIDENCE_FILES]:
        if not isinstance(item, dict):
            continue
        digest = item.get("h")
        if not isinstance(digest, str) or not _HEX64.match(digest):
            continue
        size = item.get("s")
        kept.append({
            "field": str(item.get("f", ""))[:100],
            "name": str(item.get("n", ""))[:200],
            "sha256": digest,
            "size": size if isinstance(size, int) and not isinstance(size, bool)
            and 0 <= size < 10**10 else None,
            "captured_at": str(item.get("t", ""))[:40],
        })
    return kept or None


def _parse_when(value):
    """The device's own timestamp, or None if it sent nothing usable.

    Never fatal: an entry that reaches the ERP with an unreadable timestamp is
    still an entry the ERP wants. The column is left empty and the record still
    carries when it was received.
    """
    if not value:
        return None
    try:
        parsed = parse_datetime(value)
    except (TypeError, ValueError):
        return None
    if parsed and timezone.is_naive(parsed):
        return timezone.make_aware(parsed, timezone.utc)
    return parsed


def _requesting_user(request):
    """Who is making this call, before DRF has had a chance to say.

    Middleware runs ahead of the view, so ``request.user`` is still anonymous
    for a bearer token — DRF authenticates inside the view. The phone uses
    bearer tokens for everything, so reading ``request.user`` alone would mean
    this never applied to the one client it exists for. The token is resolved
    here instead, and the session user is accepted too so the same guarantee
    holds if the browser ever posts a key.

    A bad or expired token returns None: the view is about to reject it, and
    refusing it here as well would only change the error the phone sees.
    """
    # The same check as the views, so a signed-out phone's write is not remembered as answered.
    from security.auth import DeviceJWTAuthentication

    try:
        resolved = DeviceJWTAuthentication().authenticate(request)
    except Exception:
        return None
    if resolved:
        return resolved[0]
    user = getattr(request, "user", None)
    return user if (user and user.is_authenticated) else None


#: The hidden field main.js puts on a form that posts the ordinary way. A
#: header cannot be attached to a plain form submit, and those are the forms
#: that file most of this ERP's documents.
FORM_FIELD = "idempotency_key"


def _key_of(request):
    """The idempotency key and where it came from.

    A header when a script sent the request, a form field when the browser
    did. Reading POST here is deliberate and narrow: only for an unsafe
    request that carried no header, and only when the body is a form — Django
    caches the parsed body, so the view that follows re-reads nothing.
    """
    key = request.META.get(HEADER, "").strip()
    if key:
        return key, False
    if request.method not in UNSAFE:
        return "", False
    content_type = (request.content_type or "").lower()
    if content_type.startswith(("application/x-www-form-urlencoded",
                                "multipart/form-data")):
        return (request.POST.get(FORM_FIELD) or "").strip(), True
    return "", False


def _is_web_write(request):
    """A write from the ERP's own pages, made by a signed-in browser.

    Only the scripted saves carry a key — main.js puts it on jQuery's AJAX and
    on fetch, and cannot put a header on a plain form post. Those are the saves
    that answer in JSON, which is what makes replaying one of them safe.
    """
    user = getattr(request, "user", None)
    return bool(user and user.is_authenticated)


def _content_type_of(body):
    """What a stored response should be replayed as.

    Read back off the body rather than recorded, so this needed no new column
    on a table that is written on every queued write. Everything keyed today
    answers in JSON; guessing from the body means a caller that one day does
    not is replayed as what it was rather than as JSON it never sent.
    """
    text = (body or "").lstrip()
    if text.startswith("{") or text.startswith("["):
        return "application/json"
    if text.startswith("<"):
        return "text/html; charset=utf-8"
    return "text/plain; charset=utf-8"


class IdempotencyMiddleware:
    """Performs a keyed write once, however many times the phone sends it.

    The phone queues writes made with no signal and replays them on reconnect.
    A replay cannot tell "never arrived" from "arrived, and the answer was lost
    on the way back" — so without this, coming back into signal files the same
    day's entry twice, and a duplicated mortality figure moves stock.

    Only requests carrying an ``Idempotency-Key`` are treated this way. The web
    ERP sends none and is untouched; so is every GET, which is already
    repeatable.

    Two requests with one key can be in flight at once — a retry fired while
    the first is still climbing a slow rural link. The unique constraint lets
    exactly one of them through, and the loser is told to retry rather than
    being allowed to double-post or being served a half-written answer.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        key, from_form = _key_of(request)
        if not key or request.method not in UNSAFE:
            return self.get_response(request)
        # The ERP's own forms send a key too now, on the same header. They are
        # not under /api/, so the prefix alone would exclude the client this
        # was extended for. Anything else carrying a key is left alone: a path
        # nobody has thought about is not somewhere to start replaying
        # responses from.
        if not (request.path.startswith(API_PREFIX) or _is_web_write(request)):
            return self.get_response(request)

        user = _requesting_user(request)
        if user is None:
            return self.get_response(request)

        key = key[:100]
        try:
            with transaction.atomic():
                record = IdempotencyRecord.objects.create(
                    key=key, user=user, method=request.method,
                    path=request.path[:500],
                    offline_no=request.META.get(OFFLINE_NO_HEADER, "")[:32],
                    device_id=request.META.get(DEVICE_HEADER, "")[:120],
                    device_created_at=_parse_when(request.META.get(OFFLINE_AT_HEADER)),
                    server_received_at=timezone.now(),
                    evidence=_parse_evidence(request.META.get(EVIDENCE_HEADER)))
        except IntegrityError:
            # The key is already held. This is the mechanism, not a fault.
            return self._already_seen(key, user)
        except DatabaseError:
            # Anything else the database refused — a column this code expects
            # and the schema has not got yet, most of all. That happens for
            # the width of one deploy whenever the migration lands after the
            # code, and it must not take the save down with it: this is a
            # guard against filing a record twice, and a guard that stops the
            # record being filed at all is worse than the thing it prevents.
            logger.exception("idempotency: could not record %s; saving anyway",
                             request.path)
            return self.get_response(request)

        try:
            response = self.get_response(request)
        except Exception:
            # The view blew up, so nothing is settled. Leaving the record in
            # place with no response would answer every retry with "still
            # running" for ever, which is worse than the error itself.
            IdempotencyRecord.objects.filter(pk=record.pk).delete()
            raise
        try:
            self._remember(record, response, from_form)
        except DatabaseError:
            # Same reasoning, at the other end: the save has already happened
            # and the person is owed its answer. Failing to write down what it
            # was costs a replay, not the record.
            logger.exception("idempotency: could not store the answer for %s",
                             request.path)
        return response

    # -- replay ------------------------------------------------------------

    def _already_seen(self, key, user):
        """Answer a key that has been used before, or say it is still running."""
        record = IdempotencyRecord.objects.filter(user=user, key=key).first()
        if record is None or record.status_code is None:
            # Either still in flight, or deleted between the collision and this
            # read. Asking the phone to retry is safer than doing the work
            # twice, and the outbox will come back to it.
            return self._in_progress()

        if record.location:
            # A saved form answers "go and look at the list". Replaying the
            # status without the destination would send the browser nowhere.
            replay = HttpResponseRedirect(record.location)
            replay.status_code = record.status_code
        else:
            replay = HttpResponse(record.response or "", status=record.status_code,
                                  content_type=_content_type_of(record.response))
        # Says the write was not performed again, so a reader of the logs is
        # not left thinking the phone posted twice and got away with it.
        replay["Idempotent-Replay"] = "true"
        return replay

    @staticmethod
    def _in_progress():
        return JsonResponse(
            {"error": {"code": "idempotency_in_progress",
                       "message": "An identical request is still being processed.",
                       "fields": {}}},
            status=409)

    # -- recording ---------------------------------------------------------

    @staticmethod
    def _remember(record, response, from_form=False):
        """Store the answer, so a replay can be given it.

        Only settled outcomes are kept. A 5xx may well have left nothing
        behind, and storing it would answer the retry with the failure instead
        of letting it do the work — so the record is dropped and the key
        becomes usable again. Client errors *are* kept: a 400 is a verdict on
        the payload and will not change on a second try.

        A 401 or 403 is not such a verdict. It is about who is asking, not what
        was sent: nothing was written, and putting a role right changes the
        answer. The phone sends a refused entry again under the same key, so
        remembering the refusal would leave that entry stuck however the role
        was then set.

        A key that arrived in a form field is narrower: only a redirect is
        remembered. The ERP's own forms answer a rejected save by rendering
        the page again with the message on it — a 200 — and the person then
        corrects the field and presses save. That is a different save, and
        replaying the stored complaint about what they have just fixed would
        be worse than not recognising them at all. A redirect is unambiguous:
        it is what these views do when the record was written.
        """
        if (response.status_code >= 500 or response.status_code in (401, 403)
                or getattr(response, "nothing_saved", False)):
            IdempotencyRecord.objects.filter(pk=record.pk).delete()
            return
        if from_form and not (300 <= response.status_code < 400):
            IdempotencyRecord.objects.filter(pk=record.pk).delete()
            return
        body = ""
        if not getattr(response, "streaming", False):
            try:
                body = response.content.decode(response.charset or "utf-8")
            except (UnicodeDecodeError, AttributeError):
                logger.warning("idempotency: response for %s is not text; storing empty",
                               record.key)
        IdempotencyRecord.objects.filter(pk=record.pk).update(
            status_code=response.status_code, response=body,
            location=(response.get("Location") or "")[:500])


def purge_idempotency_records(older_than_days=7):
    """Drop keys old enough that no phone could still be holding them.

    The outbox gives up on a write long before this, so anything still here is
    a record of work already done and acknowledged.
    """
    from datetime import timedelta

    from django.utils import timezone

    cutoff = timezone.now() - timedelta(days=older_than_days)
    deleted, _ = IdempotencyRecord.objects.filter(created_at__lt=cutoff).delete()
    return deleted
