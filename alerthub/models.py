"""Persistence for business alerts.

Six tables, each with one job:

* :class:`AlertRule` — the Alert Configuration master. What to watch, at what
  threshold, at what priority, and who to tell.
* :class:`Notification` — one raised alert. Carries its own scope columns
  (branch / centre / farm / warehouse) so visibility can be decided in SQL
  without walking back to the source row, which may since have been deleted.
* :class:`NotificationRecipient` — the fan-out. One row per user who was told,
  holding *their* read state.
* :class:`NotificationPreference` — per-user delivery choices.
* :class:`OutgoingNotification` — a message a person composed: draft, waiting
  for its hour, or already sent. The composition, as against the delivery.
* :class:`AlertAction` — what somebody did about an alert, append-only. The
  status column below says where an alert stands; this says how it got
  there, and is the only record of a dismissal's stated reason.

**Why recipients are a separate table.** Read state is per person: the same
"High Mortality" alert is unread for the supervisor and read for the manager,
and the history has to show who it went to and when each of them opened it. A
boolean on Notification could only ever describe one of them. It also makes the
unread badge a single indexed count over one user's rows.

The scope columns use ``SET_NULL``: a notification outlives the farm it was
about. Losing the link degrades the row to a less filterable notification rather
than deleting a piece of history — the same reasoning
:mod:`alerts.models` uses for storing targets as labels.
"""
from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import models
from django.utils import timezone

from .catalog import BY_KEY, rule_key_choices
from .constants import (
    KEEP_READ_DAYS, KEEP_UNREAD_DAYS, OPEN_STATUSES, AlertStatus, Category, Channel,
    Module, NotificationType, Operator, Priority, defaults_for_type,
)


class AlertRule(models.Model):
    """Alert Configuration master — one configured watch.

    Several rules may share a ``rule_key``: "High Mortality at 0.5% for the
    broiler team" and "High Mortality at 1.5%, critical, for the directors" are
    two rows, and both fire. That is deliberate — escalation tiers are the main
    thing operators want and a unique constraint on rule_key would forbid them.
    """

    name = models.CharField(
        max_length=150,
        help_text="What this watch is called in the config list, e.g. "
                  "'High mortality — broiler supervisors'.",
    )
    rule_key = models.CharField(
        max_length=64, choices=rule_key_choices(), db_index=True,
        help_text="Which catalogued alert this configures.",
    )
    module = models.CharField(
        max_length=20, choices=Module.choices, db_index=True, blank=True,
        help_text="Derived from the rule key on save; stored so the list can "
                  "filter and group without loading the catalogue.",
    )
    priority = models.CharField(
        max_length=10, choices=Priority.choices, default=Priority.MEDIUM,
        db_index=True,
    )

    # --- trigger condition ------------------------------------------------
    threshold = models.DecimalField(
        max_digits=14, decimal_places=3, null=True, blank=True,
        help_text="The number the measured value is compared against. Leave "
                  "blank for rules that have no threshold (e.g. Negative Stock).",
    )
    operator = models.CharField(
        max_length=4, choices=Operator.choices, default=Operator.GTE,
        help_text="How the measured value is compared with the threshold.",
    )

    # --- who to tell ------------------------------------------------------
    notify_groups = models.ManyToManyField(
        Group, blank=True, related_name="alert_rules",
        help_text="User Access Groups to notify. Empty means every group whose "
                  "data scope overlaps the alert.",
    )
    notify_branches = models.ManyToManyField(
        "broiler.Branch", blank=True, related_name="alert_rules",
        help_text="Restrict this rule to these branches. Empty means all.",
    )
    notify_org_centres = models.ManyToManyField(
        "account.OrganizationCentre", blank=True, related_name="alert_rules",
        help_text="Restrict to these organization / cost centres. Empty = all.",
    )
    notify_farms = models.ManyToManyField(
        "broiler.BroilerFarm", blank=True, related_name="alert_rules",
        help_text="Restrict to these farms. Empty means all.",
    )
    notify_warehouses = models.ManyToManyField(
        "inventory.Warehouse", blank=True, related_name="alert_rules",
        help_text="Restrict to these warehouses / offices. Empty means all.",
    )

    # --- delivery ---------------------------------------------------------
    # Stored per channel rather than as a set so the config form is a row of
    # checkboxes and a query can ask "which rules want email" directly.
    via_in_app = models.BooleanField(default=True, verbose_name="In-App")
    via_push = models.BooleanField(
        default=False, verbose_name="Mobile Push",
        help_text="Send to the recipients' phones through the Hitech BIMS app.",
    )
    via_email = models.BooleanField(default=False, verbose_name="Email")
    via_sms = models.BooleanField(default=False, verbose_name="SMS")
    via_whatsapp = models.BooleanField(default=False, verbose_name="WhatsApp")

    is_active = models.BooleanField(
        default=True, db_index=True,
        help_text="Disabled rules are kept and simply never evaluated.",
    )

    # --- repeat control ---------------------------------------------------
    cooldown_hours = models.PositiveIntegerField(
        default=24,
        help_text="Do not raise the same alert for the same subject again "
                  "within this many hours. 0 raises it on every scan.",
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="alert_rules_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("module", "name")
        verbose_name = "Alert Configuration"
        verbose_name_plural = "Alert Configuration"
        indexes = [models.Index(fields=["is_active", "rule_key"])]

    def __str__(self) -> str:
        return self.name

    @property
    def spec(self):
        """The catalogue entry behind this rule, or None if the key is stale."""
        return BY_KEY.get(self.rule_key)

    @property
    def is_supported(self) -> bool:
        spec = self.spec
        return bool(spec and spec.supported)

    @property
    def channels(self) -> list[str]:
        chosen = [
            (Channel.IN_APP, self.via_in_app),
            (Channel.PUSH, self.via_push),
            (Channel.EMAIL, self.via_email),
            (Channel.SMS, self.via_sms),
            (Channel.WHATSAPP, self.via_whatsapp),
        ]
        return [channel for channel, on in chosen if on]

    def save(self, *args, **kwargs):
        spec = self.spec
        if spec:
            self.module = spec.module
        return super().save(*args, **kwargs)


class NotificationQuerySet(models.QuerySet):
    def unread_for(self, user):
        return self.filter(
            recipients__user=user, recipients__is_read=False,
            recipients__is_dismissed=False,
        )

    def not_dismissed_by(self, user):
        """Everything this user has not cleared off their own list."""
        return self.exclude(recipients__user=user, recipients__is_dismissed=True)

    def for_user(self, user):
        from .scoping import visible_notifications

        return visible_notifications(self, user)

    def current_for(self, user):
        """Without what has aged off this user's bell (see KEEP_READ_DAYS)."""
        now = timezone.now()
        aged = self.model.objects.filter(
            models.Q(recipients__is_read=True,
                     recipients__read_at__lt=now - timedelta(days=KEEP_READ_DAYS))
            | models.Q(recipients__created_at__lt=now - timedelta(days=KEEP_UNREAD_DAYS)),
            recipients__user=user,
        ).exclude(priority__in=(Priority.CRITICAL, Priority.HIGH), status__in=OPEN_STATUSES)
        return self.exclude(pk__in=aged.values("pk"))

    def needing_action(self):
        """Still open, in whatever sense — untouched, acknowledged or in hand.

        Resolved and dismissed are what taking an alert off the Action Required
        list means, so they are the only two this leaves out.
        """
        return self.filter(status__in=OPEN_STATUSES)

    def problem_counts(self, *fields):
        """Count distinct problems, grouped by each of ``fields``.

        ``dedupe_key`` names the subject an alert is about, so rows sharing one
        are the same problem noticed more than once. Counting rows instead
        means a card announcing eighteen critical alerts where there are six
        critical situations — and two cards on one dashboard counting
        differently is two answers to the same question.

        One query returning distinct tuples, bounded by the number of open
        problems rather than by the number of rows, and one pass over them for
        every grouping asked for. A row with no key stands for itself and is
        counted by id.

        Returns one dict per field, in the order given.
        """
        counts = [{} for _ in fields]
        seen = set()
        for row in self.values_list(*fields, "dedupe_key", "id").order_by().distinct():
            key, pk = row[-2], row[-1]
            identity = key or "id:%s" % pk
            if identity in seen:
                continue
            seen.add(identity)
            for index, value in enumerate(row[:-2]):
                counts[index][value] = counts[index].get(value, 0) + 1
        return counts

    def count_problems(self) -> int:
        """How many distinct problems, without grouping."""
        return sum(self.problem_counts("id")[0].values())

    def by_urgency(self):
        """Most urgent first, then most recent.

        Priority is a string in the database, so ordering by the column would
        sort alphabetically — critical, high, low, medium — which puts Low above
        Medium. The explicit case is the only correct ordering.
        """
        from django.db.models import Case, IntegerField, Value, When

        from .constants import PRIORITY_RANK

        ranking = Case(
            *[When(priority=p, then=Value(rank)) for p, rank in PRIORITY_RANK.items()],
            default=Value(99), output_field=IntegerField(),
        )
        return self.annotate(_rank=ranking).order_by("_rank", "-created_at")


class Notification(models.Model):
    """One raised business alert.

    ``dedupe_key`` is what stops a nightly scan re-raising the same thing
    forever. Detectors build it from the rule and the subject (batch, item,
    invoice), so "High Mortality on BR-26031 today" is one alert no matter how
    often the scanner runs.
    """

    rule = models.ForeignKey(
        AlertRule, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="notifications",
        help_text="The configuration that raised this. Null once that rule is "
                  "deleted — the alert itself stays.",
    )
    rule_key = models.CharField(max_length=64, db_index=True)
    module = models.CharField(max_length=20, choices=Module.choices, db_index=True)
    priority = models.CharField(
        max_length=10, choices=Priority.choices, default=Priority.MEDIUM,
        db_index=True,
    )

    category = models.CharField(
        max_length=20, choices=Category.choices, blank=True, db_index=True,
        help_text="What it is about, one level below module. Set on messages "
                  "composed by hand; blank on rule-raised alerts, which are "
                  "already identified by their rule key.",
    )

    title = models.CharField(max_length=200)
    message = models.TextField(blank=True)

    #: Optional file that travels with the message — a delivery note, a lab
    #: report. Lives on the notification rather than only on the outgoing draft
    #: so it is still reachable from the bell years later, after the draft that
    #: composed it has been cleared out.
    attachment = models.FileField(
        upload_to="alerthub/attachments/%Y/%m/", blank=True, null=True,
        help_text="Optional PDF/image/document sent with the message.",
    )

    # --- scope: the security columns -------------------------------------
    branch = models.ForeignKey(
        "broiler.Branch", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="notifications",
    )
    org_centre = models.ForeignKey(
        "account.OrganizationCentre", on_delete=models.SET_NULL, null=True,
        blank=True, related_name="notifications",
    )
    farm = models.ForeignKey(
        "broiler.BroilerFarm", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="notifications",
    )
    warehouse = models.ForeignKey(
        "inventory.Warehouse", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="notifications",
    )

    # --- what it is about -------------------------------------------------
    # Stored as label + id rather than a GenericForeignKey, matching
    # alerts.models: the row must survive its subject being deleted.
    object_label = models.CharField(
        max_length=120, blank=True, db_index=True,
        help_text="app_label.ModelName of the subject, e.g. 'broiler.BroilerBatch'.",
    )
    object_id = models.CharField(max_length=64, blank=True, db_index=True)
    object_display = models.CharField(max_length=255, blank=True)
    voucher_no = models.CharField(max_length=60, blank=True)
    action_url = models.CharField(
        max_length=300, blank=True,
        help_text="Where the View button goes. Blank hides the button.",
    )

    #: measured value vs threshold, kept for the detail page and the history
    #: export so an old alert can still explain itself.
    measured_value = models.DecimalField(
        max_digits=14, decimal_places=3, null=True, blank=True
    )
    threshold_value = models.DecimalField(
        max_digits=14, decimal_places=3, null=True, blank=True
    )
    metadata = models.JSONField(default=dict, blank=True)

    # --- how far along the answer is --------------------------------------
    # Shared, unlike read state: an alert being worked on is being worked on
    # for everybody, and two supervisors each acknowledging their own private
    # copy would leave nobody knowing whether anyone had picked it up. Read
    # state stays on NotificationRecipient, where it belongs, and this stays
    # here, where it is one fact about one problem.
    status = models.CharField(
        max_length=14, choices=AlertStatus.choices, default=AlertStatus.OPEN,
        db_index=True,
    )
    status_changed_at = models.DateTimeField(null=True, blank=True)
    status_changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="alerts_actioned",
    )
    #: Why it was waved off. Required to dismiss and never required otherwise:
    #: dismissing is the one transition that closes an alert without anything
    #: having been done about it, and "someone closed it in March" is not an
    #: answer anybody can audit.
    dismiss_reason = models.TextField(blank=True)

    #: Whose job this is. Deliberately not part of ``status``: who owns a
    #: problem and how far along it is are two questions, and a farm with
    #: eight open alerts all assigned to one supervisor is a fact about
    #: workload that a status column cannot express.
    #:
    #: Null is the ordinary case and means "nobody in particular yet", not
    #: "nobody" — an alert reaches everybody its rule is addressed to whether
    #: or not one of them has been named.
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="alerts_assigned", db_index=True,
    )
    assigned_at = models.DateTimeField(null=True, blank=True)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="alerts_handed_out",
    )

    dedupe_key = models.CharField(max_length=255, db_index=True, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="notifications_raised",
        help_text="Null for scanner-raised alerts, which is most of them.",
    )
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    objects = NotificationQuerySet.as_manager()

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["rule_key", "-created_at"]),
            models.Index(fields=["priority", "-created_at"]),
            models.Index(fields=["dedupe_key", "-created_at"]),
            models.Index(fields=["module", "-created_at"]),
            # The Action Required widget: open alerts, newest first.
            models.Index(fields=["status", "-created_at"]),
        ]
        verbose_name = "Notification"
        verbose_name_plural = "Notifications"

    @property
    def detail_metadata(self) -> dict:
        """``metadata`` as a reader may see it. "push" is the sender's delivery
        record (alerthub/push.py) and names other people."""
        return {k: v for k, v in (self.metadata or {}).items() if k != "push"}

    def __str__(self) -> str:
        return f"[{self.priority}] {self.title}"

    @property
    def spec(self):
        return BY_KEY.get(self.rule_key)

    @property
    def tone(self) -> str:
        from .constants import PRIORITY_TONE

        return PRIORITY_TONE.get(self.priority, "secondary")

    @property
    def icon(self) -> str:
        """The glyph for this alert.

        A hand-written message says what it is about more precisely than its
        module does — "Mortality" beats "Production" on a crowded list — so the
        category wins where one was chosen.
        """
        from .constants import CATEGORY_ICON, MODULE_ICON

        if self.category:
            return CATEGORY_ICON.get(self.category, "fa-solid fa-bell")
        return MODULE_ICON.get(self.module, "fa-solid fa-bell")

    @property
    def attachment_name(self) -> str:
        """Just the file's own name — the stored path carries a date folder."""
        import os

        return os.path.basename(self.attachment.name) if self.attachment else ""

    @property
    def is_open(self) -> bool:
        """Still wants somebody's attention."""
        return self.status in OPEN_STATUSES

    @property
    def status_tone(self) -> str:
        """The CSS suffix for the status chip — never the severity's."""
        return self.status.replace("_", "-")

    @property
    def scope_label(self) -> str:
        """The place this alert is about, for the one-line card subtitle."""
        for value in (self.farm, self.warehouse, self.org_centre, self.branch):
            if value is not None:
                return str(value)
        return ""


class NotificationRecipient(models.Model):
    """One user's copy of a notification, and their read state.

    ``delivered_channels`` records what was actually sent, not what the rule
    asked for. With only in-app live today the two differ constantly, and the
    history has to show the truth.
    """

    notification = models.ForeignKey(
        Notification, on_delete=models.CASCADE, related_name="recipients"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="alert_notifications",
    )
    is_read = models.BooleanField(default=False, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)
    # "Clear" — this person has finished with it and does not want it in their
    # list any more. Per recipient, never a delete: the notification and the
    # fact that they were sent it both survive, so the history still answers
    # who was told what. One person clearing theirs does not touch anyone
    # else's copy.
    is_dismissed = models.BooleanField(default=False, db_index=True)
    dismissed_at = models.DateTimeField(null=True, blank=True)
    delivered_channels = models.JSONField(
        default=list, blank=True,
        help_text="Channels this actually went out on.",
    )
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        unique_together = ("notification", "user")
        ordering = ("-created_at",)
        indexes = [
            # The badge count: one user's unread rows, newest first.
            models.Index(fields=["user", "is_read", "-created_at"]),
        ]
        verbose_name = "Notification recipient"

    def __str__(self) -> str:
        return f"{self.user} · {self.notification_id}"

    def mark_read(self, *, commit: bool = True) -> None:
        if not self.is_read:
            self.is_read = True
            self.read_at = timezone.now()
            if commit:
                self.save(update_fields=["is_read", "read_at"])


class AlertAction(models.Model):
    """Something a person did about an alert. Append-only.

    The status column on the alert says where it stands *now*; this says how it
    got there, which is the question anybody asks afterwards. A row is written
    for every transition and for every supervisor who was told, and none of
    them is ever edited or deleted — an audit log that can be tidied up is not
    one.

    ``to_status`` is blank on a NOTIFIED or ASSIGNED row: telling a supervisor
    about a problem, or putting their name against it, moves nothing along by
    itself, and recording a status change that did not happen would put a lie
    in the one table meant to be trustworthy.
    """

    ACKNOWLEDGED = "acknowledged"
    STARTED = "started"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"
    REOPENED = "reopened"
    NOTIFIED = "notified"
    ASSIGNED = "assigned"
    UNASSIGNED = "unassigned"

    ACTION_CHOICES = [
        (ACKNOWLEDGED, "Acknowledged"),
        (STARTED, "Work started"),
        (RESOLVED, "Resolved"),
        (DISMISSED, "Dismissed"),
        (REOPENED, "Reopened"),
        (NOTIFIED, "Supervisor notified"),
        (ASSIGNED, "Assigned"),
        (UNASSIGNED, "Assignment cleared"),
    ]

    notification = models.ForeignKey(
        Notification, on_delete=models.CASCADE, related_name="actions"
    )
    action = models.CharField(max_length=16, choices=ACTION_CHOICES, db_index=True)
    #: Null once the account is removed. The entry stays — who did it being
    #: unknown is a smaller loss than the fact of it being done disappearing.
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="alert_actions",
    )
    #: The dismissal reason, the note typed into Notify Supervisor, or blank.
    note = models.TextField(blank=True)
    from_status = models.CharField(max_length=14, blank=True)
    to_status = models.CharField(max_length=14, blank=True)
    #: Who was told, on a NOTIFIED row, or who it was handed to on an
    #: ASSIGNED one. Names rather than ids, so the entry still reads correctly
    #: after somebody leaves.
    notified = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        # Newest first, and ties broken by insertion order. Two entries written
        # in one transaction — a hand-off that unassigns and reassigns, a
        # status move that settles several copies of one problem — share a
        # timestamp to the microsecond, and "-created_at" alone then returns
        # them in whatever order the database felt like. An audit trail that
        # can show a hand-off backwards is not one.
        ordering = ("-created_at", "-id")
        indexes = [models.Index(fields=["notification", "-created_at"])]
        verbose_name = "Alert action"
        verbose_name_plural = "Alert actions"

    def __str__(self) -> str:
        return f"{self.get_action_display()} · {self.notification_id}"


class NotificationPreference(models.Model):
    """Per-user delivery and presentation choices.

    Channel toggles here can only ever *narrow* what a rule asked for — a user
    switching email off stops their own email, and no preference can add a
    channel the rule did not enable. In-app has no opt-out on purpose: it is
    the record that the user was told, and the history and audit depend on it
    existing. What the switch below controls is whether it also pops up.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
        related_name="alert_preference",
    )
    receive_in_app = models.BooleanField(
        default=True, verbose_name="Receive In-App",
        help_text="Show alerts in the bell and notification centre.",
    )
    receive_push = models.BooleanField(
        default=True, verbose_name="Receive Mobile Push",
        help_text="Send alerts to this user's phone when the app is closed.",
    )
    receive_email = models.BooleanField(default=False, verbose_name="Receive Email")
    receive_sms = models.BooleanField(default=False, verbose_name="Receive SMS")
    receive_whatsapp = models.BooleanField(
        default=False, verbose_name="Receive WhatsApp"
    )
    # On by default, with in-app and push above. An alert nobody is told about
    # is the same as no alert: these two are what make one announce itself on a
    # screen someone is already looking at, and they were off for everyone who
    # had not been through the settings page — which was everyone but one.
    # Free and local to the browser, unlike the three below.
    sound_notification = models.BooleanField(
        default=True, verbose_name="Sound Notification",
        help_text="Play a short tone when a new alert arrives.",
    )
    desktop_notification = models.BooleanField(
        default=True, verbose_name="Desktop Notification",
        help_text="Use the browser's notification popup. Needs permission.",
    )
    #: When the bell or the alert list was last opened. The bell's number is
    #: what has arrived since, so looking clears it without marking anything
    #: read.
    seen_at = models.DateTimeField(null=True, blank=True, editable=False)
    auto_mark_read = models.BooleanField(
        default=False, verbose_name="Auto Mark Read",
        help_text="Mark alerts read as soon as they are shown in the bell.",
    )
    min_priority = models.CharField(
        max_length=10, choices=Priority.choices, default=Priority.LOW,
        help_text="Hide anything less urgent than this. Low shows everything.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Notification preference"

    def __str__(self) -> str:
        return f"Alert preferences · {self.user}"

    @classmethod
    def for_user(cls, user):
        """Preferences for a user, creating the default row on first read."""
        obj, _ = cls.objects.get_or_create(user=user)
        return obj

    def allows(self, channel: str) -> bool:
        return {
            Channel.IN_APP: self.receive_in_app,
            Channel.EMAIL: self.receive_email,
            Channel.SMS: self.receive_sms,
            Channel.WHATSAPP: self.receive_whatsapp,
        }.get(channel, False)


class OutgoingNotification(models.Model):
    """One message a person composed, in whatever state it has reached.

    The Send Notification page needs four things a bare :class:`Notification`
    cannot give it — a message can be *saved and finished later*, *scheduled for
    an hour that has not arrived*, *carry a file*, and *answer for how many of
    its recipients it actually reached* — and all of them are the same object at
    different points in its life. Splitting them into a drafts table, a schedule
    table and a send log would mean three places to keep in step and three
    answers to "what did we send on Tuesday".

    So this is the **composition**; ``Notification`` is the **delivery**.
    Sending creates the notification and links it here, which is what lets the
    audit row report a real recipient count rather than the count it was
    composed with.

    **This model stores no permissions.** The organisation fields below are
    *filters that chose an audience*, not grants — nothing here decides what
    anyone may see or do. Which people a sender is allowed to aim at comes from
    ``user.services.scoping`` and the Employee Organization Access master, and
    who may open this page at all comes from the Web-Access matrix. Both are
    read; neither is duplicated.

    **Recipients are frozen at composition, not resolved at send.** The
    hierarchy selections are stored so a draft reopens showing what was chosen,
    and so the history can say who a message was aimed at, but ``users`` is the
    list the sender actually saw and approved. Re-running the filters at send
    time would mean a message scheduled for Monday reaching people who joined
    the branch over the weekend and were on nobody's list.
    """

    DRAFT = "draft"
    SCHEDULED = "scheduled"
    SENDING = "sending"
    SENT = "sent"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"
    STATUS_CHOICES = [
        (DRAFT, "Draft"),
        (SCHEDULED, "Scheduled"),
        (SENDING, "Sending"),
        (SENT, "Sent"),
        (PARTIAL, "Partially Sent"),
        (FAILED, "Failed"),
        (CANCELLED, "Cancelled"),
    ]

    #: Statuses that mean the work is over, one way or another. Used to decide
    #: whether a row may still be edited or cancelled.
    TERMINAL = {SENT, PARTIAL, FAILED, CANCELLED}

    # --- the message ------------------------------------------------------
    notification_type = models.CharField(
        max_length=20, choices=NotificationType.choices,
        default=NotificationType.GENERAL,
        help_text="What kind of message this is. Module and category are "
                  "derived from it on save.",
    )
    module = models.CharField(
        max_length=20, choices=Module.choices, default=Module.SYSTEM,
        help_text="Derived from the type; stored so the history can filter "
                  "without re-deriving.",
    )
    category = models.CharField(
        max_length=20, choices=Category.choices, default=Category.GENERAL,
        help_text="Suggested by the type and editable — a production alert may "
                  "legitimately be about weights rather than mortality.",
    )
    priority = models.CharField(
        max_length=10, choices=Priority.choices, default=Priority.MEDIUM,
    )
    title = models.CharField(max_length=100)
    message = models.TextField(max_length=500)
    attachment = models.FileField(
        upload_to="alerthub/attachments/%Y/%m/", blank=True, null=True,
    )

    # --- who it is aimed at ----------------------------------------------
    # The hierarchy that produced the employee list. Every level is optional,
    # and empty means "all": a send that named no branch was aimed at every
    # branch the sender may reach, not at none of them.
    companies = models.ManyToManyField(
        "account.CompanyProfile", blank=True,
        related_name="outgoing_notifications")
    branches = models.ManyToManyField(
        "broiler.Branch", blank=True, related_name="outgoing_notifications")
    farms = models.ManyToManyField(
        "broiler.BroilerFarm", blank=True, related_name="outgoing_notifications")
    warehouses = models.ManyToManyField(
        "inventory.Warehouse", blank=True, related_name="outgoing_notifications")
    departments = models.ManyToManyField(
        "hr.Department", blank=True, related_name="outgoing_notifications")
    #: Role, as the ERP already records it — the HR designation. Kept distinct
    #: from ``groups`` because they answer different questions: a role is what
    #: someone *is*, a group is a list somebody maintains.
    designations = models.ManyToManyField(
        "hr.Designation", blank=True, related_name="outgoing_notifications")

    #: Whole groups named as recipients — "the Bahraich supervisors" — expanded
    #: to their members at send time.
    groups = models.ManyToManyField(
        Group, blank=True, related_name="outgoing_notifications")
    #: The people the sender picked and saw counted. The authoritative list.
    users = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True,
        related_name="outgoing_notifications")

    # --- state ------------------------------------------------------------
    status = models.CharField(
        max_length=10, choices=STATUS_CHOICES, default=DRAFT, db_index=True)
    send_at = models.DateTimeField(
        null=True, blank=True, db_index=True,
        help_text="When a scheduled message is due. Null means send now.",
    )
    sent_at = models.DateTimeField(null=True, blank=True)
    notification = models.OneToOneField(
        Notification, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="outgoing",
        help_text="What this became once it went out.",
    )

    # Counted at send and stored, not derived on read: recipient rows can be
    # cleared by their owners, and an audit trail that quietly shrinks when
    # someone tidies their bell is not an audit trail.
    recipient_count = models.PositiveIntegerField(default=0)
    success_count = models.PositiveIntegerField(default=0)
    failed_count = models.PositiveIntegerField(default=0)

    #: Why a send failed or fell short, so the list can say so instead of
    #: sitting at 'scheduled' forever with no explanation.
    error = models.CharField(max_length=300, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True,
        blank=True, related_name="outgoing_notifications_created")
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(fields=["status", "send_at"]),
            models.Index(fields=["created_by", "-created_at"]),
        ]
        verbose_name = "Outgoing notification"
        verbose_name_plural = "Outgoing notifications"

    def __str__(self) -> str:
        return f"[{self.get_status_display()}] {self.title}"

    def save(self, *args, **kwargs):
        # Module follows the type always; category only when nothing has been
        # chosen, because the sender is allowed to overrule the suggestion.
        module, category = defaults_for_type(self.notification_type)
        self.module = module
        if not self.category:
            self.category = category
        return super().save(*args, **kwargs)

    # --- state questions the page asks ------------------------------------

    @property
    def is_editable(self) -> bool:
        """A sent message is a record, not a document. Only the unsent open."""
        return self.status in (self.DRAFT, self.SCHEDULED)

    @property
    def is_due(self) -> bool:
        return (
            self.status == self.SCHEDULED
            and self.send_at is not None
            and self.send_at <= timezone.now()
        )

    @property
    def status_tone(self) -> str:
        return {
            self.DRAFT: "secondary",
            self.SCHEDULED: "info",
            self.SENDING: "info",
            self.SENT: "success",
            self.PARTIAL: "warning",
            self.FAILED: "danger",
            self.CANCELLED: "secondary",
        }.get(self.status, "secondary")

    @property
    def attachment_name(self) -> str:
        """Just the file's own name — the stored path carries a date folder."""
        import os

        return os.path.basename(self.attachment.name) if self.attachment else ""

    @property
    def attachment_size_display(self) -> str:
        if not self.attachment:
            return ""
        try:
            size = self.attachment.size
        except (OSError, ValueError):
            # The file is gone from storage; the row still describes a send
            # that happened, so this must not raise on a history page.
            return ""
        if size < 1024 * 1024:
            return f"{size / 1024:.0f} KB"
        return f"{size / 1024 / 1024:.1f} MB"

    def resolve_recipients(self):
        """The active users this will actually reach, de-duplicated.

        Named users and group members are unioned, so someone picked directly
        *and* covered by a chosen group is sent to once — the arithmetic the
        preview panel promises. Inactive accounts drop out here rather than at
        the point of delivery, so the count the sender confirmed is the count
        that goes out.
        """
        User = get_user_model()
        return list(
            User.objects.filter(is_active=True)
            .filter(models.Q(outgoing_notifications=self)
                    | models.Q(groups__outgoing_notifications=self))
            .distinct()
        )
