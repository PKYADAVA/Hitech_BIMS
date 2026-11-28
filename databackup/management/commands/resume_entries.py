from django.core.management.base import BaseCommand

from databackup import services


class Command(BaseCommand):
    help = ("Let entries resume, cancelling any backup under way. For when the ERP's own page cannot be "
            "used.")

    def handle(self, *args, **options):
        if services.resume(note="From the server (resume_entries command)"):
            self.stdout.write("Entries have resumed.")
        else:
            self.stdout.write("Entries were not paused.")
