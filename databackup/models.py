"""Backups of the whole ERP database, and the pause on entries that goes with one."""
import datetime

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone


class BackupSettings(models.Model):
    """One row: the nightly schedule and the limits."""

    nightly_enabled = models.BooleanField("Back up every night", default=True)
    nightly_time = models.TimeField(
        "Nightly backup time", default=datetime.time(2, 0), help_text="Entries pause at this time.")
    warning_minutes = models.PositiveSmallIntegerField(
        "Warning before the pause (minutes)", default=5, validators=[MaxValueValidator(60)])
    max_minutes = models.PositiveSmallIntegerField(
        "Stop a backup after (minutes)", default=15,
        validators=[MinValueValidator(2), MaxValueValidator(120)])
    retention_days = models.PositiveSmallIntegerField(
        "Keep backups for (days)", default=30, validators=[MinValueValidator(1), MaxValueValidator(365)])
    #: From when a nightly backup could be expected: what "none has run" is measured from.
    nightly_since = models.DateTimeField(default=timezone.now, editable=False)
    #: The last time the scheduler looked. The page says so when nothing is looking.
    scheduler_seen_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        verbose_name_plural = "backup settings"

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class BackupRun(models.Model):
    WAITING = "waiting"
    RUNNING = "running"
    SUCCESS = "success"
    FAILED = "failed"
    CANCELLED = "cancelled"
    STATUSES = [(WAITING, "Waiting to start"), (RUNNING, "Running"), (SUCCESS, "Successful"),
                (FAILED, "Failed"), (CANCELLED, "Cancelled")]
    UNFINISHED = (WAITING, RUNNING)

    MANUAL = "manual"
    NIGHTLY = "nightly"
    KINDS = [(MANUAL, "Started by a person"), (NIGHTLY, "Nightly")]

    kind = models.CharField(max_length=10, choices=KINDS, default=MANUAL)
    status = models.CharField(max_length=10, choices=STATUSES, default=WAITING, db_index=True)
    #: Entries stay paused after a successful backup, for an update, until someone resumes them.
    keep_paused = models.BooleanField(default=False)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name="+")
    #: The night a nightly backup belongs to: there is never a second one for the same night.
    scheduled_for = models.DateField(null=True, blank=True, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    starts_at = models.DateTimeField()
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(default=timezone.now)
    file_name = models.CharField(max_length=200, blank=True)
    size = models.BigIntegerField(null=True, blank=True)
    sha256 = models.CharField(max_length=64, blank=True)
    #: Records in each table at exactly the moment the file holds, for a restore test to compare with.
    #: Empty for backups made before restore tests, or if they could not be counted.
    table_counts = models.JSONField(null=True, blank=True, editable=False)
    error = models.TextField(blank=True)
    #: When the file was removed because it was older than the retention period.
    removed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"Backup {self.pk} ({self.get_status_display()})"

    @property
    def downloadable(self):
        return self.status == self.SUCCESS and bool(self.file_name) and self.removed_at is None

    @property
    def started_by_name(self):
        if self.kind == self.NIGHTLY:
            return "Nightly schedule"
        if not self.requested_by:
            return "-"
        return self.requested_by.get_full_name() or self.requested_by.get_username()


class RestoreTest(models.Model):
    """One check that a backup file really does restore: into a temporary database made for the check and
    removed after it, never into the one the ERP uses."""

    WAITING = "waiting"
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    STATUSES = [(WAITING, "Waiting to start"), (RUNNING, "Running"), (PASSED, "Passed"),
                (FAILED, "Failed"), (CANCELLED, "Cancelled")]
    UNFINISHED = (WAITING, RUNNING)

    run = models.ForeignKey(BackupRun, on_delete=models.CASCADE, related_name="restore_tests")
    status = models.CharField(max_length=10, choices=STATUSES, default=WAITING, db_index=True)
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                     on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    heartbeat_at = models.DateTimeField(default=timezone.now)
    #: What it is doing now, for the page.
    step = models.CharField(max_length=60, blank=True)
    #: The temporary database, and whether it may still exist. Only a name recorded here is ever removed.
    database_name = models.CharField(max_length=63, blank=True)
    database_pending = models.BooleanField(default=False)
    #: Whether the backup had saved record counts to compare with.
    counts_compared = models.BooleanField(default=False)
    tables = models.PositiveIntegerField(null=True, blank=True)
    records = models.BigIntegerField(null=True, blank=True)
    #: Tables that did not match: [{"table", "expected", "found"}], the first few of them.
    differences = models.JSONField(default=list, blank=True)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["-id"]

    def __str__(self):
        return f"Restore test {self.pk} of backup {self.run_id} ({self.get_status_display()})"


class PauseState(models.Model):
    """One row: whether entries are paused. It is read on every request, and its data is left out of every
    backup, so a restored database never starts out paused.

    Entries are paused from ``starts_at`` until ``ends_at``. No end means "until someone resumes them". While
    a backup runs there is always an end, so a backup that dies cannot leave the ERP paused."""

    run = models.ForeignKey(BackupRun, null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                            db_constraint=False)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    kept = models.BooleanField(default=False)


class BackupEvent(models.Model):
    """What people did: started, cancelled, resumed, downloaded, changed the settings."""

    run = models.ForeignKey(BackupRun, null=True, blank=True, on_delete=models.SET_NULL, related_name="events")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="+")
    action = models.CharField(max_length=40)
    note = models.CharField(max_length=255, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
