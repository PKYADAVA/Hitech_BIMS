"""Append-only ledger of feed-requirement adjustments.

Why a new table: the existing audit trail (``alerts.AuditLog``) records who
changed an operational record and why, but holds no calculation snapshot — not
the entitlement figures, not the standard they were read from. This ledger
records exactly that, one row per source transaction, feed and phase, so any
past figure can be reproduced and any change explained.

Rows are never updated or deleted. A correction appends a *reversal* of the
row it replaces (negative kg, pointing at it) followed by the new row.
"""
from django.conf import settings
from django.db import models
from django.utils.timezone import now


class LedgerQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValueError("Feed requirement ledger rows are append-only.")

    def delete(self):
        raise ValueError("Feed requirement ledger rows are append-only.")

    def bulk_update(self, *a, **kw):
        raise ValueError("Feed requirement ledger rows are append-only.")


class FeedRequirementLedger(models.Model):
    KIND_ADJUSTMENT = "adjustment"
    KIND_REVERSAL = "reversal"
    KIND_CHOICES = [(KIND_ADJUSTMENT, "Adjustment"), (KIND_REVERSAL, "Reversal")]

    SRC_MORTALITY, SRC_CULL, SRC_SALE, SRC_LIFTING = "mortality", "cull", "sale", "lifting"
    SOURCE_CHOICES = [(SRC_MORTALITY, "Mortality"), (SRC_CULL, "Culling"),
                      (SRC_SALE, "Bird sale"), (SRC_LIFTING, "Lifting")]

    batch = models.ForeignKey("broiler.BroilerBatch", on_delete=models.PROTECT,
                              related_name="feed_ledger")
    farm = models.ForeignKey("broiler.BroilerFarm", on_delete=models.PROTECT, related_name="+")
    feed_item = models.ForeignKey("inventory.Item", on_delete=models.PROTECT, related_name="+")

    # The transaction that removed the birds. (type, id) names the row that
    # caused it; mortality and culls share one Daily Entry, so the type is part
    # of the key.
    source_type = models.CharField(max_length=10, choices=SOURCE_CHOICES)
    source_id = models.PositiveIntegerField()
    source_date = models.DateField()
    source_age = models.PositiveIntegerField(help_text="Days since placement on the day the birds left")

    phase_from_age = models.PositiveIntegerField()
    phase_to_age = models.PositiveIntegerField(null=True, blank=True)

    birds = models.PositiveIntegerField()
    # Per bird, kg. original = the phase cap; historical = what the bird keeps
    # (through the day it left); future = what it gives back. original =
    # historical + future.
    original_entitlement_kg = models.DecimalField(max_digits=14, decimal_places=6)
    historical_entitlement_kg = models.DecimalField(max_digits=14, decimal_places=6)
    future_entitlement_kg = models.DecimalField(max_digits=14, decimal_places=6)
    # Signed: negative on a reversal. Full precision; rounded only for display.
    adjustment_kg = models.DecimalField(max_digits=18, decimal_places=6)

    entry_kind = models.CharField(max_length=10, choices=KIND_CHOICES, default=KIND_ADJUSTMENT)
    reverses = models.OneToOneField("self", on_delete=models.PROTECT, null=True, blank=True,
                                    related_name="reversed_by")
    revision = models.PositiveIntegerField(default=1)

    calc_version = models.CharField(max_length=20)
    standard_version = models.CharField(max_length=64,
                                        help_text="Hash of the daily standard and phase lines the figures were read from")
    standard_breed_id = models.PositiveIntegerField(null=True, blank=True)
    fingerprint = models.CharField(max_length=64)

    created_at = models.DateTimeField(default=now, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="+")
    created_by_label = models.CharField(max_length=150, blank=True)
    reason = models.CharField(max_length=255, blank=True)

    objects = LedgerQuerySet.as_manager()

    class Meta:
        verbose_name = "Feed Requirement Ledger entry"
        verbose_name_plural = "Feed Requirement Ledger"
        ordering = ["id"]
        constraints = [
            # One row per (source, feed, phase line, revision, kind): a
            # concurrent writer that slips past the batch lock trips this
            # instead of double-counting.
            models.UniqueConstraint(
                fields=["batch", "source_type", "source_id", "feed_item",
                        "phase_from_age", "revision", "entry_kind"],
                name="feed_ledger_one_row_per_revision"),
        ]
        indexes = [models.Index(fields=["batch", "created_at"])]

    def __str__(self):
        return (f"{self.entry_kind} {self.source_type}#{self.source_id} "
                f"{self.feed_item_id} {self.adjustment_kg}kg r{self.revision}")

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValueError("Feed requirement ledger rows are append-only.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Feed requirement ledger rows are append-only.")
