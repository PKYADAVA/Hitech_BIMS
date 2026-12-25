"""Reconciliation: does the ledger still say what the records say?

Operational records stay the source of truth. The Feed Summary is computed
from them, and the ledger is the audit shadow of that computation. This
service re-derives the adjustments straight from the records (through the
engine, not through the ledger writer) and compares them with what the ledger
holds, so a ledger that has drifted — a missed signal, a failed sync, a Feed
Phase Master or standard edited since the last sync — shows up instead of
sitting quietly wrong.

Findings become ``FeedLedgerIssue`` rows (visible in the admin and announced
through the alerts stream). ``fix=True`` re-syncs the batch, which appends the
reversals and replacements needed; nothing is ever overwritten.
"""
from decimal import Decimal

from django.db.models import Q

from broiler.services import feed_ledger as fl
from broiler.services import feed_requirement as fr

TOLERANCE = Decimal("0.005")     # kg


def _q(d):
    return {k: v.quantize(Decimal("0.0001")) for k, v in d.items() if v}


def records_adjustments(batch, as_of=None):
    """Adjustments recomputed from the operational records alone."""
    from broiler.views import _departures_by_age, _placement_date, phase_lines_for
    placed_on = _placement_date(batch)
    if not placed_on:
        return {}, []
    lines = phase_lines_for(batch, fl.master_date(as_of))
    std, last = fl.standard_for(batch)
    adj, _ledger, unresolved = fr.mortality_adjustment(
        lines, _departures_by_age(batch, None, placed_on), std, last)
    return adj, lines


def reconcile_batch(batch, as_of=None, fix=False):
    from broiler.models import FeedLedgerIssue as I, FeedRequirementLedger as L
    result = {"batch": batch.pk, "ok": True, "differences": {}, "stale_rows": 0,
              "standard_gaps": [], "late_placements": [], "missing_placement": False,
              "fixed": False}

    def compare():
        expected, lines = records_adjustments(batch, as_of)
        held = fl.adjustments_as_of(batch)
        diff = {}
        for item in set(expected) | set(held):
            e, h = expected.get(item, Decimal(0)), held.get(item, Decimal(0))
            if abs(e - h) > TOLERANCE:
                diff[item] = {"records": str(e.quantize(Decimal("0.0001"))),
                              "ledger": str(h.quantize(Decimal("0.0001")))}
        # Same totals but written under another standard / master: stale too.
        want, _sver, _b = fl._desired(batch, as_of)
        rev = set(L.objects.filter(batch=batch, reverses__isnull=False).values_list("reverses_id", flat=True))
        have = {r.fingerprint for r in L.objects.filter(batch=batch, entry_kind="adjustment")
                if r.id not in rev}
        stale = len(have ^ {w["fingerprint"] for w in want.values()})
        return diff, stale, lines

    diff, stale, lines = compare()
    if (diff or stale) and fix:
        fl.sync_batch(batch.pk, "Reconciliation: ledger re-synced to the records")
        result["fixed"] = True
        diff, stale, lines = compare()
    result["differences"], result["stale_rows"] = diff, stale
    result["ok"] = not diff and not stale
    if result["ok"]:
        I.resolve(batch.pk, I.KIND_MISMATCH)
    else:
        I.raise_issue(batch.pk, I.KIND_MISMATCH,
                      f"Ledger differs from the records by item: {diff}; stale rows: {stale}")

    # Diagnostics that are not mismatches.
    std, last = fl.standard_for(batch)
    gaps = [{"item": l["item"], "ages": fr.standard_gaps(l["from_age"], l["to_age"], std, last)}
            for l in lines]
    gaps = [g for g in gaps if g["ages"]]
    result["standard_gaps"] = gaps
    if gaps:
        I.raise_issue(batch.pk, I.KIND_STANDARD_GAP,
                      "No usable daily standard for ages " + "; ".join(
                          f"item {g['item']}: {g['ages']}" for g in gaps)
                      + ". Deaths inside these phases are not adjusted.")
    else:
        I.resolve(batch.pk, I.KIND_STANDARD_GAP)
    late = fl.late_placements(batch)
    result["late_placements"] = [d.isoformat() for d in late]
    if late:
        I.raise_issue(batch.pk, I.KIND_LATE_PLACEMENT,
                      f"Chicks were placed on {len(late)} dates ({late[0]} to {late[-1]}); "
                      "age is measured from the first.")
    else:
        I.resolve(batch.pk, I.KIND_LATE_PLACEMENT)

    # An open flock whose birds have left but whose placement date is unknown:
    # no age can be worked out, so the ledger holds nothing for it and the
    # comparison above agrees with that silently. Say so instead. This is
    # deliberately not a mismatch — nothing is invented, nothing is written to
    # the ledger — it is a request for someone to supply the date.
    evidence = missing_placement_evidence(batch)
    result["missing_placement"] = bool(evidence)
    if evidence:
        I.raise_issue(batch.pk, I.KIND_MISSING_PLACEMENT, evidence)
    else:
        I.resolve(batch.pk, I.KIND_MISSING_PLACEMENT)
    return result


def missing_placement_evidence(batch):
    """Why this batch cannot be aged, in words — or "" when it can, is closed,
    or has had no birds leave.

    Placement is the batch's start date, else its earliest chick transfer
    (``_placement_date``); when neither exists the age of every departing bird
    is unknown. Read only: nothing here changes a record.
    """
    from broiler.views import _placement_date
    if batch.is_closed or _placement_date(batch):
        return ""
    sources = fl.departure_sources(batch)
    if not sources:
        return ""
    kinds = {"sale": "Bird Sales", "mortality": "Daily Entry deaths", "cull": "Daily Entry culls",
             "lifting": "posted Lifting challans"}
    parts = []
    for t, label in kinds.items():
        rows = [s for s in sources if s["type"] == t]
        if rows:
            parts.append(f"{len(rows)} {label} ({sum(s['birds'] for s in rows)} birds)")
    first, last = min(s["date"] for s in sources), max(s["date"] for s in sources)
    return (f"Batch {batch.batch_name} (id {batch.pk}) has birds leaving from {first} to {last}: "
            + "; ".join(parts) + ". It has no start date and no chick transfer into the batch, so the "
            "age of those birds cannot be worked out and the ledger holds nothing for it. "
            "To fix: set the batch's Start Date, or record the chick placement as a stock "
            "transfer into this batch. The ledger fills in on the next save or sync; nothing "
            "is guessed meanwhile.")


def reconcile_all(fix=False, retry=False, only_open=True):
    """Reconcile every batch that is open or has ledger rows; with ``retry``
    first re-attempt batches whose last sync failed.

    A batch that cannot be checked is counted and logged and the rest carry on:
    one broken flock must not hide the state of every other one."""
    import logging
    import time

    from broiler.models import BroilerBatch, FeedLedgerIssue as I
    log = logging.getLogger(__name__)
    started = time.monotonic()
    out = {"checked": 0, "mismatched": 0, "fixed": 0, "retried": 0, "failed": 0,
           "mismatched_batches": [], "failed_batches": [], "results": []}
    if retry:
        for bid in I.objects.filter(kind=I.KIND_SYNC_FAILED, resolved_at__isnull=True) \
                .values_list("batch_id", flat=True).distinct():
            if fl.sync_batch_safely(bid, "Retry after failed sync") is not None:
                out["retried"] += 1
    qs = BroilerBatch.objects.all()
    if only_open:
        qs = qs.filter(Q(is_closed=False) | Q(feed_ledger__isnull=False)).distinct()
    for b in qs:
        try:
            r = reconcile_batch(b, fix=fix)
        except Exception:
            log.exception("feed ledger reconcile: batch %s could not be checked", b.pk)
            out["failed"] += 1
            out["failed_batches"].append(b.pk)
            continue
        out["checked"] += 1
        out["mismatched"] += (not r["ok"])
        if not r["ok"]:
            out["mismatched_batches"].append(b.pk)
        out["fixed"] += bool(r["fixed"] and r["ok"])
        out["results"].append(r)
    out["seconds"] = round(time.monotonic() - started, 2)
    return out


#: Arbitrary constant naming the database lock that keeps two reconciliations
#: from running at once (two could each open the same issue).
_LOCK_KEY = 70_452_001


def detect_only():
    """The scheduled run: look, record what differs, change nothing else.

    Never fixes and never retries a failed sync — both write to the ledger, and
    repairing the audit trail is a decision for a person. Opening or counting a
    ``FeedLedgerIssue`` is all it writes. Returns the ``reconcile_all`` summary,
    or ``None`` when another run holds the lock.
    """
    import logging

    from django.db import connection
    log = logging.getLogger(__name__)
    with connection.cursor() as cur:
        cur.execute("SELECT pg_try_advisory_lock(%s)", [_LOCK_KEY])
        if not cur.fetchone()[0]:
            log.warning("feed ledger reconcile: another run is in progress, skipped")
            return None
    try:
        out = reconcile_all(fix=False, retry=False, only_open=True)
    finally:
        with connection.cursor() as cur:
            cur.execute("SELECT pg_advisory_unlock(%s)", [_LOCK_KEY])
    log.info("feed ledger reconcile (detect only): checked %d batches, %d mismatched, "
             "%d could not be checked, in %.2fs", out["checked"], out["mismatched"],
             out["failed"], out["seconds"])
    if out["mismatched"]:
        log.warning("feed ledger reconcile: batches differing from the records: %s",
                    out["mismatched_batches"])
    return out
