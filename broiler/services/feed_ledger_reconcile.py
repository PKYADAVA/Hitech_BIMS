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
              "standard_gaps": [], "late_placements": [], "fixed": False}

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
    return result


def reconcile_all(fix=False, retry=False, only_open=True):
    """Reconcile every batch that is open or has ledger rows; with ``retry``
    first re-attempt batches whose last sync failed."""
    from broiler.models import BroilerBatch, FeedLedgerIssue as I
    out = {"checked": 0, "mismatched": 0, "fixed": 0, "retried": 0, "results": []}
    if retry:
        for bid in I.objects.filter(kind=I.KIND_SYNC_FAILED, resolved_at__isnull=True) \
                .values_list("batch_id", flat=True).distinct():
            if fl.sync_batch_safely(bid, "Retry after failed sync") is not None:
                out["retried"] += 1
    qs = BroilerBatch.objects.all()
    if only_open:
        qs = qs.filter(Q(is_closed=False) | Q(feed_ledger__isnull=False)).distinct()
    for b in qs:
        r = reconcile_batch(b, fix=fix)
        out["checked"] += 1
        out["mismatched"] += (not r["ok"])
        out["fixed"] += bool(r["fixed"] and r["ok"])
        out["results"].append(r)
    return out
