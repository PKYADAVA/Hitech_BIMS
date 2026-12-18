"""Close Punch Ins that were never punched out, if Tracking Settings allows it."""
from django.core.management.base import BaseCommand

from tracking.services import auto_punch_out


class Command(BaseCommand):
    help = "Close forgotten Punch Ins per Tracking Settings > Auto Punch Out (off by default)."

    def handle(self, *args, **options):
        self.stdout.write(f"closed: {auto_punch_out.close_forgotten()}")
