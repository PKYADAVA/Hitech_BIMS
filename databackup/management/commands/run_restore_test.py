from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from databackup import restoretest


class Command(BaseCommand):
    help = "Carry out a restore test that has been announced. The ERP starts this itself."

    def add_arguments(self, parser):
        parser.add_argument("test_id", type=int)

    def handle(self, *args, **options):
        test = restoretest.execute(options["test_id"])
        if test is None:
            raise CommandError("There is no restore test with that number.")
        self.stdout.write(f"{timezone.localtime():%d-%b-%Y %H:%M:%S} Restore test {test.pk} of backup "
                          f"{test.run_id}: {test.get_status_display()}. {test.error}".strip())
