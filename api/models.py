from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


def _hours_ago(hours):
    return timezone.now() - timedelta(hours=hours)


class IdempotencyRecord(models.Model):
    """One record per write the phone asked to be performed exactly once.

    A supervisor saves a day's entry on a farm with no signal. The phone holds
    it and sends it when the connection returns — but "the connection returned"
    is not the same as "the first attempt failed". A request that reached the
    server and was answered on a link that died before the answer arrived looks
    identical, from the phone, to one that never landed. Replaying it blind
    files the day twice, and a duplicated mortality figure moves stock.

    So the phone stamps each queued write with a key it generates once, and
    keeps that key across every retry. The first request to arrive with a key
    does the work and its response is stored here; anything later carrying the
    same key is answered from this row without touching the database again.

    Scoped to the user, not global: two phones must never be able to collide on
    a guessed key, and one user's stored response must never be served to
    another. ``response`` is null while the first attempt is still running,
    which is how a second request arriving mid-flight is told to wait.
    """

    key = models.CharField(max_length=100, help_text=_("Client-generated, unique per write"))
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name="idempotency_records")
    method = models.CharField(max_length=10)
    path = models.CharField(max_length=500)

    # --- what the phone was doing when it filed this ---------------------
    # Kept so the office can answer "when was this actually taken?" without
    # the sync time standing in for it. A round walked out of range at 09:12
    # and sent at 11:47 is two different facts, and only one of them is about
    # where somebody was.
    offline_no = models.CharField(
        max_length=32, blank=True,
        help_text=_("The phone's own number, e.g. OFF-20260808-000124"))
    device_id = models.CharField(max_length=120, blank=True)
    device_created_at = models.DateTimeField(
        null=True, blank=True,
        help_text=_("When the user filed it on the device"))
    server_received_at = models.DateTimeField(
        null=True, blank=True,
        help_text=_("When it reached the ERP"))
    status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    response = models.TextField(null=True, blank=True)
    # Where a redirect pointed. The ERP's own forms answer a successful save
    # with "see the list", and a replay that returned the status without the
    # destination would send the browser nowhere. The phone's writes answer in
    # JSON and leave this empty.
    location = models.CharField(max_length=500, blank=True, default="")
    # Tamper-evidence for the photos that came with this write: one entry per
    # photo, {field, name, sha256, size, captured_at}, as the phone reported them
    # at capture. Null when the phone sent none (an older build, or a write with
    # no photos). This is what the PHONE claims; the server has not yet hashed
    # the received file to compare, so a match is not proven here.
    evidence = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("Idempotency Record")
        verbose_name_plural = _("Idempotency Records")
        constraints = [
            models.UniqueConstraint(fields=["user", "key"], name="uniq_idempotency_user_key"),
        ]
        indexes = [
            models.Index(fields=["created_at"]),
            models.Index(fields=["device_id"]),
            models.Index(fields=["offline_no"]),
        ]

    def __str__(self):
        return f"{self.method} {self.path} [{self.key}]"


class DeviceSyncState(models.Model):
    """What one handset last told us about the entries it is still holding.

    The ERP cannot see a phone's queue — that is the point of a queue — so the
    monitor would have nothing to show unless the phone says. Each device
    reports its own counts when it syncs, and this is the latest word from it.

    Deliberately a snapshot, not a log. The office needs one question answered
    at a glance: whose phone is sitting on unsent work, and since when. A
    history of every heartbeat would bury that, and the entries themselves are
    already recorded on the device and, once sent, in the ERP.

    A stale ``last_seen_at`` is itself the signal worth acting on: a supervisor
    whose phone has not spoken since Tuesday either has no coverage or has
    stopped using the app, and both want a phone call.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name="device_sync_states")
    device_id = models.CharField(max_length=120)

    pending = models.PositiveIntegerField(default=0)
    failed = models.PositiveIntegerField(default=0)
    conflicts = models.PositiveIntegerField(default=0)
    synced = models.PositiveIntegerField(
        default=0, help_text=_("Entries this device has confirmed, as it counts them"))

    oldest_pending_at = models.DateTimeField(
        null=True, blank=True,
        help_text=_("When the longest-waiting entry was filed on the device"))
    last_sync_at = models.DateTimeField(null=True, blank=True)
    last_seen_at = models.DateTimeField(auto_now=True)

    app_version = models.CharField(max_length=40, blank=True)
    platform = models.CharField(max_length=20, blank=True)

    class Meta:
        verbose_name = _("Device Sync State")
        verbose_name_plural = _("Device Sync States")
        constraints = [
            models.UniqueConstraint(fields=["user", "device_id"],
                                    name="uniq_device_sync_user_device"),
        ]
        ordering = ["-last_seen_at"]

    def __str__(self):
        return f"{self.user} / {self.device_id}"

    #: A round left unsent this long is no longer "still walking back".
    STUCK_AFTER_HOURS = 12
    #: A phone that has not spoken in this long is worth a call either way.
    SILENT_AFTER_HOURS = 24

    @property
    def needs_attention(self):
        """Worth someone's time: work stuck on the device, or a silent phone."""
        return bool(self.failed or self.conflicts or self.is_stuck or self.is_silent)

    @property
    def is_stuck(self):
        """Pending work that has been pending too long to be in transit."""
        if not (self.pending and self.oldest_pending_at):
            return False
        return self.oldest_pending_at < _hours_ago(self.STUCK_AFTER_HOURS)

    @property
    def is_silent(self):
        """The phone itself has stopped reporting — no coverage, or not in use."""
        return bool(self.last_seen_at and self.last_seen_at < _hours_ago(self.SILENT_AFTER_HOURS))


class MobileEvent(models.Model):
    """One thing that went wrong, or was slow, on a phone.

    Crashes and failures on a handset in a shed are invisible to the office
    unless the handset says so. The app records errors, failed or slow requests,
    sync and upload failures and its start-up time, scrubs them on the device
    (no passwords, tokens or money), and sends them in small batches. This is
    where they land, for an administrator to read.

    A report, not a record of business: nothing here is used by any transaction,
    and it is safe to purge (see ``purge_mobile_events``). The phone is trusted
    for nothing — ``detail`` is scrubbed again on arrival, and every text field
    is clipped.
    """

    EVENT_TYPES = [
        ("js_error", "App error"),
        ("api_error", "Server request failed"),
        ("slow_request", "Slow request"),
        ("sync_failure", "Sync failure"),
        ("upload_failure", "Upload failure"),
        ("startup", "App start-up"),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                             on_delete=models.SET_NULL, related_name="mobile_events")
    device_id = models.CharField(max_length=120, blank=True)
    event_type = models.CharField(max_length=20, choices=EVENT_TYPES)
    message = models.CharField(max_length=500, blank=True)
    detail = models.JSONField(null=True, blank=True)
    count = models.PositiveIntegerField(
        default=1, help_text=_("How many identical events this one stands for"))

    # What was true of the build and the handset.
    app_version = models.CharField(max_length=40, blank=True)
    ota_update_id = models.CharField(max_length=80, blank=True)
    runtime_version = models.CharField(max_length=40, blank=True)
    os = models.CharField(max_length=20, blank=True)
    os_version = models.CharField(max_length=40, blank=True)
    device_model = models.CharField(max_length=120, blank=True)

    occurred_at = models.DateTimeField(null=True, blank=True,
                                       help_text=_("When it happened on the device"))
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _("Mobile Event")
        verbose_name_plural = _("Mobile Events")
        ordering = ["-received_at"]
        indexes = [
            models.Index(fields=["received_at"]),
            models.Index(fields=["event_type", "received_at"]),
            models.Index(fields=["device_id"]),
        ]

    def __str__(self):
        return f"{self.event_type}: {self.message[:60]}"
