"""Drop phone error reports older than a retention window.

Reports are for diagnosing a fault while it is current. They hold device
details and short error text, and there is no reason to keep them for ever.

    python manage.py purge_mobile_events
    python manage.py purge_mobile_events --days 14 --dry-run
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from api.models import MobileEvent
from databackup.pause import skipped


class Command(BaseCommand):
    help = "Delete mobile error reports older than the given number of days."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=30,
                            help="Keep reports newer than this (default 30).")
        parser.add_argument("--dry-run", action="store_true",
                            help="Report what would go and delete nothing.")

    def handle(self, *args, **options):
        days = options["days"]
        old = MobileEvent.objects.filter(received_at__lt=timezone.now() - timedelta(days=days))
        if options["dry_run"]:
            self.stdout.write(f"{old.count()} of {MobileEvent.objects.count()} "
                              f"reports are older than {days} days.")
            self.stdout.write(self.style.WARNING("--dry-run: nothing deleted."))
            return
        if skipped(self):
            return
        deleted, _ = old.delete()
        self.stdout.write(self.style.SUCCESS(
            f"Deleted {deleted} mobile report(s) older than {days} days."))
