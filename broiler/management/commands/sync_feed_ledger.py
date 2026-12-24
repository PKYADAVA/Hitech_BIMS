"""Bring the feed requirement ledger up to date (backfill, or after bulk edits
that bypass model signals). Safe to repeat: it writes only what differs."""
from django.core.management.base import BaseCommand

from broiler.models import BroilerBatch
from broiler.services.feed_ledger import sync_batch


class Command(BaseCommand):
    help = "Sync the append-only feed requirement ledger for one batch or all."

    def add_arguments(self, parser):
        parser.add_argument("--batch", type=int)
        parser.add_argument("--reason", default="Ledger backfill")

    def handle(self, *a, batch=None, reason="", **kw):
        ids = [batch] if batch else list(BroilerBatch.objects.values_list("id", flat=True))
        tot = {"adjustments": 0, "reversals": 0}
        for i in ids:
            r = sync_batch(i, reason)
            for k in tot:
                tot[k] += r[k]
        self.stdout.write(f"{len(ids)} batches: {tot['adjustments']} adjustments, {tot['reversals']} reversals written")
