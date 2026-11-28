from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from databackup import services


class Command(BaseCommand):
    help = "Carry out a backup that has been announced. The ERP starts this itself."

    def add_arguments(self, parser):
        parser.add_argument("run_id", type=int)

    def handle(self, *args, **options):
        run = services.execute(options["run_id"])
        if run is None:
            raise CommandError("There is no backup with that number.")
        self.stdout.write(f"{timezone.localtime():%d-%b-%Y %H:%M:%S} Backup {run.pk}: "
                          f"{run.get_status_display()}. {run.error}".strip())
