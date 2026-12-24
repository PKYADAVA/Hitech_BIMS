"""Keep the feed requirement ledger in step with the records that feed it."""
from django.db.models.signals import post_delete, post_save


def _batch_id(instance):
    return getattr(instance, "batch_id", None)


def _make(label):
    def on_save(sender, instance, created=False, **kw):
        if kw.get("raw") or not _batch_id(instance):
            return
        from broiler.services.feed_ledger import sync_batch_safely
        sync_batch_safely(_batch_id(instance), f"{label} {'created' if created else 'edited'}")

    def on_delete(sender, instance, **kw):
        if not _batch_id(instance):
            return
        from broiler.services.feed_ledger import sync_batch_safely
        sync_batch_safely(_batch_id(instance), f"{label} deleted")
    return on_save, on_delete


def connect():
    from broiler.models import BirdSale, DailyEntry, LiftingChallan
    for model, label in ((DailyEntry, "Daily Entry"), (BirdSale, "Bird Sale"),
                         (LiftingChallan, "Lifting challan")):
        s, d = _make(label)
        uid = f"feed_ledger_{model.__name__}"
        post_save.connect(s, sender=model, dispatch_uid=uid + "_save", weak=False)
        post_delete.connect(d, sender=model, dispatch_uid=uid + "_delete", weak=False)
