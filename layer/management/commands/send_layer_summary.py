"""Send the Layer daily WhatsApp summary.

    python manage.py send_layer_summary              # if it is on, due and not yet sent today
    python manage.py send_layer_summary --force      # now, even if switched off or already sent
    python manage.py send_layer_summary --date 2026-11-24 --force
    python manage.py send_layer_summary --print      # show the text, send nothing

The alert-scan trigger already calls the "if due" form every few minutes, so this is for sending by
hand, for a past date, or from a different scheduler.
"""
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from databackup.pause import skipped
from layer.services import summary


class Command(BaseCommand):
    help = "Send the Layer daily WhatsApp summary."

    def add_arguments(self, parser):
        parser.add_argument("--date", help="The day to summarise (YYYY-MM-DD); default today.")
        parser.add_argument("--force", action="store_true", help="Send even if off or already sent.")
        parser.add_argument("--print", dest="show", action="store_true", help="Print the text and send nothing.")

    def handle(self, *args, **opts):
        try:
            day = date.fromisoformat(opts["date"]) if opts["date"] else timezone.localdate()
        except ValueError:
            raise CommandError("--date must look like 2026-11-24.")
        if opts["show"]:
            self.stdout.write(summary.build(day)["text"])
            return
        if skipped(self):
            return
        result = summary.send(day, force=True) if opts["force"] else summary.send_due()
        if result is None:
            self.stdout.write("Nothing to send: it is off, not due yet, or already sent today.")
        elif result["skipped"]:
            self.stdout.write(result["skipped"])
        else:
            self.stdout.write(self.style.SUCCESS(f"Sent {result['sent']}, failed {result['failed']}."))
