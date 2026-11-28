import datetime
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone

from databackup.models import BackupRun, BackupSettings, PauseState

PASSPHRASE = "a long test passphrase"


class BackupSetup:
    """A private backup folder, a passphrase and no real backup process, for each test."""

    def setUp(self):
        super().setUp()
        self.folder = tempfile.mkdtemp(prefix="htb-test-")
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        changed = override_settings(BACKUP_DIR=self.folder, BACKUP_PASSPHRASE=PASSPHRASE,
                                    BACKUP_RUNNER="none", USE_SPACES=False)
        changed.enable()
        self.addCleanup(changed.disable)
        cache.clear()
        self.config = BackupSettings.load()

    def superuser(self, name="owner"):
        return get_user_model().objects.create_superuser(name, f"{name}@example.com", "Secret-pass-1")

    def user(self, name="clerk", **extra):
        return get_user_model().objects.create_user(name, f"{name}@example.com", "Secret-pass-1", **extra)

    def set_pause(self, starts=-1, ends=14, kept=False, run=None):
        """A pause starting and ending that many minutes from now; ``ends=None`` has no end."""
        now = timezone.now()
        PauseState.objects.update_or_create(pk=1, defaults={
            "run": run, "kept": kept,
            "starts_at": None if starts is None else now + datetime.timedelta(minutes=starts),
            "ends_at": None if ends is None else now + datetime.timedelta(minutes=ends)})

    def make_run(self, status=BackupRun.SUCCESS, age_days=0, **extra):
        when = timezone.now() - datetime.timedelta(days=age_days)
        values = {"status": status, "starts_at": when,
                  "finished_at": None if status in BackupRun.UNFINISHED else when}
        values.update(extra)
        return BackupRun.objects.create(**values)
