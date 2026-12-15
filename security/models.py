"""Devices, sessions, sign-in rules and their audit trail (User > Security & Access)."""
from django.conf import settings
from django.db import models
from django.db.models import Q

User = settings.AUTH_USER_MODEL


class Channel(models.TextChoices):
    WEB = "web", "Web"
    ANDROID = "android", "Android"
    IOS = "ios", "iOS"


class Device(models.Model):
    """One phone or browser a user has tried to sign in on."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        BLOCKED = "blocked", "Blocked"
        REVOKED = "revoked", "Revoked"

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="security_devices")
    employee = models.ForeignKey("hr.Employee", on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name="security_devices")
    #: Android's ID for this app on this phone, or the browser's own cookie. Never an IMEI.
    device_uuid = models.CharField(max_length=64)
    device_name = models.CharField(max_length=120, blank=True)
    device_model = models.CharField(max_length=120, blank=True)
    platform = models.CharField(max_length=10, choices=Channel.choices)
    os_version = models.CharField(max_length=40, blank=True)
    app_version = models.CharField(max_length=20, blank=True)
    device_status = models.CharField(max_length=10, choices=Status.choices, default=Status.APPROVED)
    is_trusted = models.BooleanField(default=False)
    registered_at = models.DateTimeField()
    last_seen_at = models.DateTimeField()
    blocked_at = models.DateTimeField(null=True, blank=True)
    #: The phone's Expo push token, so signing it out stops its alerts.
    push_token = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "user_devices"
        ordering = ["-last_seen_at"]
        constraints = [models.UniqueConstraint(fields=["user", "device_uuid"],
                                               name="uniq_user_device")]
        indexes = [models.Index(fields=["user", "device_status"], name="user_devices_user_status"),
                   models.Index(fields=["device_status"], name="user_devices_status")]

    def __str__(self):
        return f"{self.user} on {self.device_name or self.platform}"

    @property
    def is_phone(self):
        return self.platform != Channel.WEB

    @property
    def status_label(self):
        if self.device_status == self.Status.APPROVED and self.is_trusted:
            return "Trusted"
        return self.get_device_status_display()


class Session(models.Model):
    """One sign-in. The server checks it on every request, so ending it here ends it."""

    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        EXPIRED = "expired", "Expired"
        REVOKED = "revoked", "Revoked"
        LOGGED_OUT = "logged_out", "Signed out"

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="security_sessions")
    device = models.ForeignKey(Device, on_delete=models.CASCADE, null=True, blank=True,
                               related_name="sessions")
    #: SHA-256 of the secret the phone's tokens or the browser's session carry. Never the secret.
    session_token_hash = models.CharField(max_length=64, unique=True)
    login_type = models.CharField(max_length=10, choices=Channel.choices)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=512, blank=True)
    app_version = models.CharField(max_length=20, blank=True)
    #: Filled only when a client sends one; nothing is looked up from the IP address.
    location = models.CharField(max_length=120, blank=True)
    login_at = models.DateTimeField()
    last_activity_at = models.DateTimeField()
    expires_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_reason = models.CharField(max_length=60, blank=True)
    session_status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    #: How often the app's tokens have been renewed. The tokens carry the number.
    renewal_seq = models.PositiveIntegerField(default=0)
    #: The renewal token last exchanged, kept until the pair that replaced it is first used.
    replaced_jti = models.CharField(max_length=64, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "user_sessions"
        ordering = ["-last_activity_at"]
        indexes = [
            models.Index(fields=["session_status", "-last_activity_at"], name="user_sessions_active"),
            models.Index(fields=["user", "session_status"], name="user_sessions_user"),
        ]

    def __str__(self):
        return f"{self.user} ({self.login_type}, {self.session_status})"


class SignInRule(models.Model):
    """One user's own limits. No row means only the global policy applies."""

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="security_rule")
    lock_to_one_phone = models.BooleanField(default=False)
    #: Empty while the lock waits for the first phone to sign in.
    locked_device = models.ForeignKey(Device, on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name="+")
    app_only = models.BooleanField(default=False)
    web_only = models.BooleanField(default=False)
    #: Phones allowed. Empty follows the policy's default.
    max_devices = models.PositiveSmallIntegerField(null=True, blank=True)
    require_approval = models.BooleanField(default=False)
    is_enabled = models.BooleanField(default=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "device_signin_rules"
        constraints = [models.CheckConstraint(check=~Q(app_only=True, web_only=True),
                                              name="signin_rule_not_app_and_web_only")]

    def __str__(self):
        return f"Sign-in rule for {self.user}"


class DevicePolicy(models.Model):
    """One saved global setting. A setting with no row has its default (security.policy)."""

    policy_key = models.CharField(max_length=60, unique=True)
    policy_value = models.CharField(max_length=120, blank=True)
    description = models.CharField(max_length=200, blank=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "device_policies"
        ordering = ["policy_key"]

    def __str__(self):
        return f"{self.policy_key} = {self.policy_value}"


class LoginHistory(models.Model):
    """Every sign-in, refusal and sign-out."""

    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name="security_history")
    #: What was typed, kept for failed attempts on names that are nobody's.
    username = models.CharField(max_length=150, blank=True)
    device = models.ForeignKey(Device, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name="history")
    session = models.ForeignKey(Session, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="history")
    login_type = models.CharField(max_length=10, choices=Channel.choices)
    event_type = models.CharField(max_length=20)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    event_time = models.DateTimeField()
    event_details = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "device_login_history"
        ordering = ["-event_time", "-id"]
        indexes = [models.Index(fields=["user", "-event_time"], name="login_history_user"),
                   models.Index(fields=["-event_time"], name="login_history_time")]


class _Frozen(models.QuerySet):
    def update(self, **kwargs):
        raise TypeError("Security audit records cannot be changed.")

    def delete(self):
        raise TypeError("Security audit records cannot be deleted.")


class SecurityLog(models.Model):
    """Who changed what. Written once; the application offers no way to edit it."""

    performed_by = models.ForeignKey(User, on_delete=models.DO_NOTHING, null=True, blank=True,
                                     db_constraint=False, related_name="+")
    affected_user = models.ForeignKey(User, on_delete=models.DO_NOTHING, null=True, blank=True,
                                      db_constraint=False, related_name="+")
    device = models.ForeignKey(Device, on_delete=models.DO_NOTHING, null=True, blank=True,
                               db_constraint=False, related_name="+")
    action = models.CharField(max_length=40)
    old_value = models.CharField(max_length=255, blank=True)
    new_value = models.CharField(max_length=255, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField()

    objects = _Frozen.as_manager()

    class Meta:
        db_table = "device_security_logs"
        ordering = ["-created_at", "-id"]
        default_permissions = ()
        #: The module's permissions, given to roles on the Device Policy tab.
        permissions = [
            ("devices.view", "View devices"),
            ("devices.approve", "Approve or reject devices"),
            ("devices.block", "Block devices"),
            ("devices.trust", "Mark devices trusted"),
            ("devices.revoke", "Revoke devices"),
            ("sessions.view", "View sessions"),
            ("sessions.logout", "Sign out a session"),
            ("sessions.logout_all", "Sign out all sessions"),
            ("rules.manage", "Manage sign-in rules"),
            ("policies.manage", "Manage device policy"),
            ("audit.view", "View login history and audit log"),
        ]

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise TypeError("Security audit records cannot be changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise TypeError("Security audit records cannot be deleted.")


class ApprovalRequest(models.Model):
    """A phone or browser waiting for an administrator to let it in."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="+")
    device = models.ForeignKey(Device, on_delete=models.CASCADE, related_name="approval_requests")
    request_status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    requested_at = models.DateTimeField()
    reviewed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        db_table = "device_approval_requests"
        ordering = ["-requested_at"]
        constraints = [models.UniqueConstraint(
            fields=["device"], condition=Q(request_status="pending"),
            name="uniq_pending_approval_per_device")]
