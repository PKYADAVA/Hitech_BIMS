"""Ready Bird Lifting — the challan a farm supervisor raises while birds are
weighed onto a truck, and the individual weighments behind it.

A lifting used to exist only as a Bird Sale: one row of totals typed after the
fact. The challan is the document *before* that — raised at the farm, filled one
weighment at a time, verified, then posted. Posting is what takes the birds off
the flock; the Bird Sale invoice is raised from the posted challan and carries
the same birds, so the flock is reduced once (see ``broiler.services.lifting``).

Imported at the bottom of ``broiler.models`` so Django registers these with the
rest of the app.
"""
from __future__ import annotations

import re
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models
from django.utils.timezone import now
from django.utils.translation import gettext_lazy as _

from Hitech_BIMS.minting import mint_with_retry

from .models import BirdSale, BroilerBatch, BroilerFarm, BroilerFarmShed, Farmer

Q3 = Decimal("0.001")


class LiftingChallan(models.Model):
    STATUS_DRAFT = "draft"
    STATUS_IN_PROGRESS = "in_progress"
    STATUS_PENDING = "pending_confirmation"
    STATUS_POSTED = "posted"
    STATUS_CANCELLED = "cancelled"
    STATUS_CHOICES = [
        (STATUS_DRAFT, _("Draft")),
        (STATUS_IN_PROGRESS, _("In Progress")),
        (STATUS_PENDING, _("Pending Confirmation")),
        (STATUS_POSTED, _("Posted")),
        (STATUS_CANCELLED, _("Cancelled")),
    ]
    #: Statuses in which the challan and its weighments may still change.
    OPEN_STATUSES = (STATUS_DRAFT, STATUS_IN_PROGRESS, STATUS_PENDING)

    SALE_TYPE_CHOICES = BirdSale.SALE_TYPE_CHOICES

    #: What the confirmation screen asks the supervisor to tick. Posting needs all of them.
    CHECKLIST_KEYS = (
        "farm_batch", "buyer", "vehicle", "weighment",
        "total_birds", "total_weight", "signatures",
    )

    challan_no = models.CharField(max_length=30, unique=True, editable=False, blank=True,
                                  help_text="Auto-generated, e.g. BL-2026-000001")
    #: Minted by the phone when the lifting is started, so a retry after a dropped
    #: connection finds the challan it already made instead of making a second.
    client_uuid = models.UUIDField(null=True, blank=True, unique=True, default=None)
    date = models.DateField(default=now)
    status = models.CharField(max_length=24, choices=STATUS_CHOICES, default=STATUS_DRAFT, db_index=True)

    farm = models.ForeignKey(BroilerFarm, on_delete=models.PROTECT, related_name="lifting_challans")
    batch = models.ForeignKey(BroilerBatch, on_delete=models.PROTECT, null=True, blank=True,
                              related_name="lifting_challans")
    shed = models.ForeignKey(BroilerFarmShed, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name="lifting_challans")

    sale_type = models.CharField(max_length=10, choices=SALE_TYPE_CHOICES, default="customer")
    customer = models.ForeignKey("sales.Customer", on_delete=models.PROTECT, null=True, blank=True,
                                 related_name="lifting_challans")
    farmer = models.ForeignKey(Farmer, on_delete=models.PROTECT, null=True, blank=True,
                               related_name="lifting_challans")

    vehicle = models.CharField(max_length=50, blank=True)
    driver = models.CharField(max_length=100, blank=True)
    lifting_supervisor = models.ForeignKey("hr.Employee", on_delete=models.SET_NULL, null=True, blank=True,
                                           related_name="lifting_challans")
    lifting_supervisor_other = models.CharField(max_length=100, blank=True)

    # Cached from the weighments and recomputed server-side on every change, so
    # the figure a phone shows and the figure that is posted cannot drift apart.
    total_birds = models.PositiveIntegerField(default=0, editable=False)
    total_weight = models.DecimalField(max_digits=12, decimal_places=3, default=0, editable=False)
    avg_weight = models.DecimalField(max_digits=8, decimal_places=3, default=0, editable=False)

    lift_start = models.DateTimeField(null=True, blank=True)
    lift_end = models.DateTimeField(null=True, blank=True)
    vehicle_out = models.DateTimeField(null=True, blank=True)

    lift_latitude = models.FloatField(null=True, blank=True)
    lift_longitude = models.FloatField(null=True, blank=True)
    lift_place = models.CharField(max_length=200, blank=True)

    checklist = models.JSONField(default=dict, blank=True,
                                 help_text="Confirmation ticks, keyed by CHECKLIST_KEYS")
    #: Strokes drawn on the phone: [[[x, y], ...], ...] in a 0..1 box. Plain data on purpose — it needs no native
    #: library on the phone, and the server draws it onto the printed challan.
    supervisor_signature = models.JSONField(null=True, blank=True)
    buyer_signature = models.JSONField(null=True, blank=True)
    farmer_signature = models.JSONField(null=True, blank=True)
    #: Who signed the paper challan instead: any of "farmer", "buyer", "supervisor".
    paper_signatures = models.JSONField(default=list, blank=True)
    remarks = models.CharField(max_length=255, blank=True)

    # What the flock looked like when this was posted — the stock impact the
    # confirmation screen shows, kept so a later look still says what was true then.
    birds_before = models.PositiveIntegerField(null=True, blank=True, editable=False)
    birds_after = models.IntegerField(null=True, blank=True, editable=False)
    posted_at = models.DateTimeField(null=True, blank=True, editable=False)
    posted_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, blank=True,
                                  editable=False, related_name="posted_lifting_challans")

    #: The invoice raised from this challan. Until it is set the challan's birds
    #: are counted off the flock directly; once set, the Bird Sale carries them.
    bird_sale = models.OneToOneField(BirdSale, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name="lifting_challan", editable=False)

    entry_by = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name="lifting_challans")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Lifting Challan")
        verbose_name_plural = _("Lifting Challans")
        ordering = ["-date", "-id"]
        indexes = [models.Index(fields=["farm", "batch", "status"])]

    def __str__(self):
        return self.challan_no or f"Challan #{self.pk}"

    @property
    def is_open(self):
        return self.status in self.OPEN_STATUSES

    def clean(self):
        if self.sale_type == "customer" and not self.customer_id:
            raise ValidationError("Buyer is required for a Customer Sale.")

    def save(self, *args, **kwargs):
        is_new = self._state.adding
        super().save(*args, **kwargs)
        if is_new and not self.challan_no:
            self.challan_no = self._next_no(self.date)
            mint_with_retry(
                lambda: super(LiftingChallan, self).save(update_fields=["challan_no"]),
                lambda: setattr(self, "challan_no", self._next_no(self.date)),
                label="challan number")

    @classmethod
    def _next_no(cls, on_date=None):
        year = (on_date or now().date()).year
        prefix = f"BL-{year}-"
        top = 0
        for existing in cls.objects.filter(challan_no__startswith=prefix).values_list("challan_no", flat=True):
            m = re.match(rf"^{re.escape(prefix)}(\d+)$", existing or "")
            if m:
                top = max(top, int(m.group(1)))
        return f"{prefix}{top + 1:06d}"

    @classmethod
    def unbilled_birds_by_batch(cls, batch_ids, up_to=None):
        """{batch_id: birds} on posted challans no Bird Sale has taken over yet.

        These birds have left the farm but no invoice carries them, so the flock
        count takes them off here. Once a Bird Sale is raised from the challan it
        counts them instead and the challan drops out of this sum — which is what
        keeps a lifting from coming off the flock twice.
        """
        qs = cls.objects.filter(batch_id__in=batch_ids, status=cls.STATUS_POSTED, bird_sale__isnull=True)
        if up_to:
            qs = qs.filter(date__lte=up_to)
        return {r["batch_id"]: int(r["b"] or 0)
                for r in qs.values("batch_id").annotate(b=models.Sum("total_birds"))}

    def recompute_totals(self, save=True):
        """Totals from the weighment rows. The rows are the truth."""
        agg = self.weighments.aggregate(b=models.Sum("birds"), w=models.Sum("weight"))
        self.total_birds = int(agg["b"] or 0)
        self.total_weight = Decimal(agg["w"] or 0).quantize(Q3)
        self.avg_weight = (self.total_weight / self.total_birds).quantize(Q3) if self.total_birds else Decimal(0)
        if save:
            LiftingChallan.objects.filter(pk=self.pk).update(
                total_birds=self.total_birds, total_weight=self.total_weight, avg_weight=self.avg_weight)
            # queryset.update() sends no signal, so a posted challan whose
            # birds changed here would leave the feed ledger stale.
            if self.status == self.STATUS_POSTED and self.batch_id:
                from broiler.feed_ledger_signals import _schedule
                _schedule([self.batch_id], "Lifting challan totals recalculated")


class LiftingWeighment(models.Model):
    SOURCE_MANUAL = "manual"
    SOURCE_SCALE = "scale"
    SOURCE_CHOICES = [(SOURCE_MANUAL, _("Manual")), (SOURCE_SCALE, _("Scale"))]

    challan = models.ForeignKey(LiftingChallan, on_delete=models.CASCADE, related_name="weighments")
    serial = models.PositiveIntegerField()
    birds = models.PositiveIntegerField()
    weight = models.DecimalField(max_digits=10, decimal_places=3)
    source = models.CharField(max_length=10, choices=SOURCE_CHOICES, default=SOURCE_MANUAL)
    device_id = models.CharField(max_length=60, blank=True)
    #: When the weighment was taken on the phone — kept as it was typed, not when it synced.
    captured_at = models.DateTimeField(default=now)
    client_uuid = models.UUIDField(null=True, blank=True, unique=True, default=None)

    class Meta:
        ordering = ["challan_id", "serial"]
        constraints = [models.UniqueConstraint(fields=["challan", "serial"], name="uniq_lifting_serial")]

    def __str__(self):
        return f"{self.challan_id}/{self.serial}"

    def _guard(self):
        if not self.challan.is_open:
            raise ValidationError("This challan is %s; its weighments can no longer be changed."
                                  % self.challan.get_status_display().lower())

    def clean(self):
        if self.birds is not None and self.birds <= 0:
            raise ValidationError({"birds": "Birds must be more than zero."})
        if self.weight is not None and self.weight <= 0:
            raise ValidationError({"weight": "Weight must be more than zero."})

    def save(self, *args, **kwargs):
        self._guard()
        self.weight = Decimal(self.weight).quantize(Q3)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self._guard()
        return super().delete(*args, **kwargs)


class LiftingPhoto(models.Model):
    KIND_VEHICLE = "vehicle"
    KIND_DISPATCH = "dispatch"
    KIND_OTHER = "other"
    KIND_CHOICES = [(KIND_VEHICLE, _("Vehicle")), (KIND_DISPATCH, _("Dispatch")), (KIND_OTHER, _("Other"))]
    MAX_PER_KIND = 5

    challan = models.ForeignKey(LiftingChallan, on_delete=models.CASCADE, related_name="photos")
    kind = models.CharField(max_length=20, choices=KIND_CHOICES, default=KIND_OTHER)
    image = models.ImageField(upload_to="lifting/photos/%Y/%m/")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["kind", "id"]

    def delete(self, *args, **kwargs):
        image = self.image
        super().delete(*args, **kwargs)
        if image:
            image.storage.delete(image.name)


class LiftingLog(models.Model):
    """Who did what to a challan, and when. Append-only."""

    challan = models.ForeignKey(LiftingChallan, on_delete=models.CASCADE, related_name="logs")
    action = models.CharField(max_length=30)
    detail = models.CharField(max_length=255, blank=True)
    user = models.ForeignKey("auth.User", on_delete=models.SET_NULL, null=True, blank=True)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
