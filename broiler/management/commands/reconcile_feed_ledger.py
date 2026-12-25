"""Check the feed requirement ledger against the operational records.

Run on a schedule (daily is plenty). It re-attempts failed syncs (--retry),
re-syncs drifted batches (--fix) and always raises or clears the issues shown
in the admin under "Feed Ledger issues". Exit status 1 if any batch still
differs, so a scheduler can alert on it.
"""
from django.core.management.base import BaseCommand

from broiler.services.feed_ledger_reconcile import reconcile_all


class Command(BaseCommand):
    help = "Reconcile the append-only feed requirement ledger with the records."

    def add_arguments(self, parser):
        parser.add_argument("--fix", action="store_true", help="Re-sync batches that differ")
        parser.add_argument("--retry", action="store_true", help="Retry batches whose last sync failed")
        parser.add_argument("--all", action="store_true", help="Include closed batches without ledger rows")

    def handle(self, *a, fix=False, retry=False, all=False, **kw):
        r = reconcile_all(fix=fix, retry=retry, only_open=not all)
        for x in r["results"]:
            if not x["ok"]:
                self.stderr.write(f"batch {x['batch']}: differs {x['differences']} stale={x['stale_rows']}")
        self.stdout.write(f"checked {r['checked']}, differing {r['mismatched']}, "
                          f"fixed {r['fixed']}, retried {r['retried']}")
        if r["failed"]:
            self.stderr.write(f"could not check batches {r['failed_batches']}")
        if r["mismatched"] or r["failed"]:
            raise SystemExit(1)
