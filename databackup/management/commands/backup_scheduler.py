"""The clock for nightly backups. Keep it running (a worker process or service), or run it with --once every
few minutes from the server's scheduler."""
import logging
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from databackup import restoretest, services

logger = logging.getLogger(__name__)
EVERY_SECONDS = 30


class Command(BaseCommand):
    help = "Start nightly backups when they are due and clear out old ones."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Look once and exit.")

    def handle(self, *args, **options):
        if options["once"]:
            self._look()
            return
        self.stdout.write("Backup scheduler running. Press Ctrl+C to stop.")
        while True:
            try:
                close_old_connections()
                self._look()
            except Exception:
                logger.exception("databackup: the scheduler could not take a look")
            time.sleep(EVERY_SECONDS)

    def _look(self):
        restoretest.tidy()
        run = services.tick()
        if run:
            self.stdout.write(f"Nightly backup {run.pk}: {run.get_status_display()}.")
