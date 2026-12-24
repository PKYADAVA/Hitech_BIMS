"""Keeps the append-only feed requirement ledger in step with the records.

``sync_batch`` is the only writer. It works out, from the operational records,
what the ledger *should* say for a batch — one row per bird-removing
transaction, feed and phase — and appends only what differs from what the
ledger already says:

* unchanged                    -> nothing written (idempotent);
* changed or removed           -> a reversal of the old row (negative kg),
                                  then a replacement row if one is still due;
* new                          -> a row.

Nothing is ever updated or deleted, so every earlier figure stays readable,
and ``adjustments_as_of`` can replay the ledger as it stood at any moment.

The batch row is locked for the duration, so two simultaneous saves on the
same batch queue up rather than both appending; the unique constraint on the
table is the backstop if one ever slips past.
"""
import hashlib
import json
import logging
from decimal import Decimal

from django.db import transaction

from broiler.services import feed_requirement as fr

log = logging.getLogger(__name__)

#: Bump when the arithmetic in feed_requirement changes, so old rows stay
#: attributable to the rules they were written under.
CALC_VERSION = "1"

SOURCE_LABEL = {"daily_entry": "Daily Entry", "bird_sale": "Bird Sale", "lifting": "Lifting"}


def departure_sources(batch, before_date=None):
    """Every bird-removing transaction of a batch, one dict each.

    The same three sources, de-duplicated the same way, as the flock count:
    deaths and culls on Daily Entries, Bird Sales, and posted lifting challans
    no sale has taken over yet. Each bird therefore appears once.
    """
    from broiler.models import BirdSale, DailyEntry, LiftingChallan
    out = []
    de = DailyEntry.objects.filter(batch=batch)
    sales = BirdSale.objects.filter(batch=batch)
    chal = LiftingChallan.objects.filter(batch=batch, status=LiftingChallan.STATUS_POSTED,
                                         bird_sale__isnull=True)
    if before_date:
        de, sales, chal = (q.filter(date__lt=before_date) for q in (de, sales, chal))
    for e in de.values("id", "date", "mortality", "culls"):
        if (e["mortality"] or 0) > 0:
            out.append({"type": "mortality", "id": e["id"], "date": e["date"], "birds": int(e["mortality"])})
        if (e["culls"] or 0) > 0:
            out.append({"type": "cull", "id": e["id"], "date": e["date"], "birds": int(e["culls"])})
    for r in sales.values("id", "date", "birds"):
        if (r["birds"] or 0) > 0:
            out.append({"type": "sale", "id": r["id"], "date": r["date"], "birds": int(r["birds"])})
    for r in chal.values("id", "date", "total_birds"):
        if (r["total_birds"] or 0) > 0:
            out.append({"type": "lifting", "id": r["id"], "date": r["date"], "birds": int(r["total_birds"])})
    return out


def standard_for(batch):
    """(daily standard {age: feed_intake}, last standard age)."""
    from broiler.models import BreedStandard
    if not batch.breed_id:
        return {}, None
    std = {a: Decimal(str(v)) for a, v in
           BreedStandard.objects.filter(breed_id=batch.breed_id).values_list("age", "feed_intake")}
    return std, (max(std) if std else None)


def standard_version(daily_std, lines):
    blob = json.dumps({"std": sorted((a, str(v)) for a, v in daily_std.items()),
                       "lines": sorted((l["item"], l["from_age"], l["to_age"] or 0, str(l["cap"]))
                                       for l in lines)}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()


def master_date(as_of=None):
    """The date the Feed Phase Master is read as of.

    One rule for the ledger, the reconciliation and any replay: the master in
    force on the day of the calculation (today unless a date is given). The
    Daily Entry lookup reads it as of the entry date, which is the same thing
    whenever the entry is today's; for a backfilled date it is the program that
    applied then. Whatever the ledger used is captured in ``standard_version``.
    """
    from django.utils.timezone import localdate
    return as_of or localdate()


def _desired(batch, as_of=None):
    """{(type, id, item, phase_from): row-data} the ledger should hold now."""
    from broiler.views import _placement_date, phase_lines_for
    placed_on = _placement_date(batch)
    if not placed_on:
        return {}, "", None
    lines = phase_lines_for(batch, master_date(as_of))
    daily_std, last_age = standard_for(batch)
    sver = standard_version(daily_std, lines)
    want = {}
    for src in departure_sources(batch):
        age = max((src["date"] - placed_on).days, 0)
        for ln in lines:
            fut = fr.future_entitlement_per_bird(ln["cap"], ln["from_age"], ln["to_age"],
                                                 age, daily_std, last_age)
            if fut is None or fut == 0:
                continue
            cap = Decimal(str(ln["cap"]))
            fp = hashlib.sha256("|".join(str(x) for x in (
                src["birds"], age, src["date"], ln["from_age"], ln["to_age"], cap,
                fut.quantize(Decimal("0.000001")), sver)).encode()).hexdigest()
            want[(src["type"], src["id"], ln["item"], ln["from_age"])] = {
                "source_date": src["date"], "source_age": age, "birds": src["birds"],
                "phase_to_age": ln["to_age"], "original": cap,
                "historical": cap - fut, "future": fut,
                "kg": src["birds"] * fut, "fingerprint": fp}
    return want, sver, getattr(batch, "breed_id", None)


REASON_KEYS = ("reason", "change_reason", "edit_reason", "correction_reason")


def _request_reason(request):
    """A correction reason the person typed, where the request carries one:
    the ``X-Change-Reason`` header, or a ``reason``-style form/query field.
    (The Daily Entry edit screens have no such field today; this picks one up
    as soon as they do, and ``alerts.context.add_extra_meta(reason=...)``
    stays the explicit way to set it from server code.)"""
    try:
        v = request.META.get("HTTP_X_CHANGE_REASON", "")
        if v:
            return v
        for src in (getattr(request, "POST", None), getattr(request, "GET", None)):
            for k in REASON_KEYS:
                if src is not None and src.get(k):
                    return src.get(k)
    except Exception:  # pragma: no cover - never let a lookup break a save
        pass
    return ""


def _actor():
    """(user, reason) for whoever caused the change, from the request context."""
    try:
        from alerts.context import get_current_request, get_current_user, get_extra_meta
        user = get_current_user()
        reason = str(get_extra_meta().get("reason", "")) or str(
            _request_reason(get_current_request()) if get_current_request() is not None else "")
        return (user if user is not None and getattr(user, "pk", None) else None), reason[:255]
    except Exception:  # pragma: no cover - context is optional
        return None, ""


def sync_batch(batch_id, reason="", user=None):
    """Bring the ledger up to date for one batch. Returns counts written."""
    from broiler.models import BroilerBatch, FeedRequirementLedger as L
    ctx_user, ctx_reason = _actor()
    user = user or ctx_user
    # An explicit reason from the caller wins; then one found in the request
    # context (a correction note); then a generic description.
    reason = (reason or ctx_reason or "Recalculated from records")[:255]
    wrote = {"adjustments": 0, "reversals": 0}
    with transaction.atomic():
        batch = BroilerBatch.objects.select_for_update().get(pk=batch_id)
        want, sver, breed_id = _desired(batch)
        active = {}
        revs = {}
        for r in L.objects.filter(batch=batch).order_by("id"):
            key = (r.source_type, r.source_id, r.feed_item_id, r.phase_from_age)
            revs[key] = max(revs.get(key, 0), r.revision)
            if r.entry_kind == L.KIND_ADJUSTMENT:
                active[key] = r
        reversed_ids = set(L.objects.filter(batch=batch, reverses__isnull=False)
                           .values_list("reverses_id", flat=True))
        active = {k: r for k, r in active.items() if r.id not in reversed_ids}
        # Keep only the newest unreversed row per key (there is at most one).
        label = (getattr(user, "get_username", lambda: "")() if user else "")[:150]

        def stamp(**kw):
            return L(batch=batch, farm_id=batch.broiler_farm_id, calc_version=CALC_VERSION,
                     standard_version=sver, standard_breed_id=breed_id, created_by=user,
                     created_by_label=label, reason=reason, **kw)

        for key in sorted(set(active) | set(want), key=lambda k: tuple(str(x) for x in k)):
            cur, new = active.get(key), want.get(key)
            if cur and new and cur.fingerprint == new["fingerprint"]:
                continue
            if cur:
                stamp(source_type=cur.source_type, source_id=cur.source_id,
                      source_date=cur.source_date, source_age=cur.source_age,
                      feed_item_id=cur.feed_item_id, phase_from_age=cur.phase_from_age,
                      phase_to_age=cur.phase_to_age, birds=cur.birds,
                      original_entitlement_kg=cur.original_entitlement_kg,
                      historical_entitlement_kg=cur.historical_entitlement_kg,
                      future_entitlement_kg=cur.future_entitlement_kg,
                      adjustment_kg=-cur.adjustment_kg, entry_kind=L.KIND_REVERSAL,
                      reverses=cur, revision=cur.revision, fingerprint=cur.fingerprint).save()
                wrote["reversals"] += 1
            if new:
                stamp(source_type=key[0], source_id=key[1], feed_item_id=key[2],
                      phase_from_age=key[3], source_date=new["source_date"],
                      source_age=new["source_age"], phase_to_age=new["phase_to_age"],
                      birds=new["birds"], original_entitlement_kg=new["original"],
                      historical_entitlement_kg=new["historical"],
                      future_entitlement_kg=new["future"], adjustment_kg=new["kg"],
                      entry_kind=L.KIND_ADJUSTMENT, revision=revs.get(key, 0) + 1,
                      fingerprint=new["fingerprint"]).save()
                wrote["adjustments"] += 1
        from broiler.models import FeedLedgerIssue
        FeedLedgerIssue.resolve(batch.pk, FeedLedgerIssue.KIND_SYNC_FAILED)
    return wrote


def sync_batch_safely(batch_id, reason="", user=None):
    """For signal receivers: a ledger fault must never block the operational
    save that triggered it — but it must not vanish either. The attempt runs in
    a savepoint; on failure the error is logged and an open ``sync_failed``
    issue is raised for the batch, which ``reconcile_feed_ledger --retry``
    re-attempts and the next successful sync closes."""
    try:
        with transaction.atomic():
            return sync_batch(batch_id, reason, user)
    except Exception as exc:
        log.exception("feed ledger sync failed for batch %s", batch_id)
        try:
            from broiler.models import FeedLedgerIssue
            FeedLedgerIssue.raise_issue(batch_id, FeedLedgerIssue.KIND_SYNC_FAILED,
                                        f"{type(exc).__name__}: {exc}")
        except Exception:  # pragma: no cover - last resort: the log line above
            log.exception("could not record the feed ledger failure for batch %s", batch_id)
        return None


def adjustments_as_of(batch, moment=None, through_date=None):
    """{item_id: kg} of adjustments, replayed on two independent clocks.

    ``moment``       ledger time: what the ledger *said* at that instant. A row
                     counts from its creation and a reversal cancels it from
                     the reversal's creation, so a later correction does not
                     change an earlier replay.
    ``through_date`` transaction time: only departures dated *before* this day
                     (the Daily Entry lookup's cut-off for an entry on that
                     day). Reversal rows carry their original's date, so the
                     two clocks combine cleanly.

    Both omitted: the current total across all dates.
    """
    from broiler.models import FeedRequirementLedger as L
    qs = L.objects.filter(batch=batch)
    if moment is not None:
        qs = qs.filter(created_at__lte=moment)
    if through_date is not None:
        qs = qs.filter(source_date__lt=through_date)
    out = {}
    for r in qs.values("feed_item_id", "adjustment_kg"):
        out[r["feed_item_id"]] = out.get(r["feed_item_id"], Decimal("0")) + r["adjustment_kg"]
    return {k: v for k, v in out.items() if v != 0}


def late_placements(batch):
    """Dates chicks were placed on, when there is more than one.

    Age is measured from the first placement (``_placement_date``). Chicks
    placed later are younger than that, so their entitlement is aged too far
    and deaths among them give back too little. Reported, not corrected: the
    usual batch is placed in one day.
    """
    from broiler.views import chick_items
    from inventory.models import StockTransfer
    dates = sorted(set(StockTransfer.objects.filter(
        to_batch=batch, item_id__in=list(chick_items().values_list("id", flat=True)))
        .values_list("date", flat=True)))
    return dates if len(dates) > 1 else []
