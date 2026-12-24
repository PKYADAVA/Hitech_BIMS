"""Keep the feed requirement ledger in step with the records that feed it.

Syncs run on commit, not inside the source's own transaction:

* a Bird Sale and the challan it takes over are saved together; syncing on
  commit sees the finished state, so the same birds are never briefly
  adjusted twice;
* a ledger fault cannot roll back, or even slow, the operational save; it is
  recorded as a ``FeedLedgerIssue`` and retried (see ``feed_ledger.py``);
* if the transaction rolls back, no sync runs.

The user and reason are captured when the signal fires, while the request
context still exists, and handed to the deferred sync.

A record moved to a different batch syncs both: the old batch must give the
adjustment back and the new one take it up.
"""
from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_save

_OLD_BATCH = "_feed_ledger_old_batch"


def _schedule(batch_ids, label):
    from broiler.services.feed_ledger import _actor, sync_batch_safely
    user, ctx_reason = _actor()
    reason = ctx_reason or label
    for bid in {b for b in batch_ids if b}:
        transaction.on_commit(lambda bid=bid: sync_batch_safely(bid, reason, user))


def _make(label):
    def on_pre_save(sender, instance, **kw):
        old = None
        if instance.pk and not kw.get("raw"):
            old = (sender._base_manager.filter(pk=instance.pk)
                   .values_list("batch_id", flat=True).first())
        instance.__dict__[_OLD_BATCH] = old

    def on_save(sender, instance, created=False, **kw):
        if kw.get("raw"):
            return
        old = instance.__dict__.pop(_OLD_BATCH, None)
        _schedule([instance.batch_id, old], f"{label} {'created' if created else 'edited'}")

    def on_delete(sender, instance, **kw):
        _schedule([instance.batch_id], f"{label} deleted")
    return on_pre_save, on_save, on_delete


def connect():
    from broiler.models import BirdSale, DailyEntry, LiftingChallan
    for model, label in ((DailyEntry, "Daily Entry"), (BirdSale, "Bird Sale"),
                         (LiftingChallan, "Lifting challan")):
        pre, s, d = _make(label)
        uid = f"feed_ledger_{model.__name__}"
        pre_save.connect(pre, sender=model, dispatch_uid=uid + "_pre", weak=False)
        post_save.connect(s, sender=model, dispatch_uid=uid + "_save", weak=False)
        post_delete.connect(d, sender=model, dispatch_uid=uid + "_delete", weak=False)
