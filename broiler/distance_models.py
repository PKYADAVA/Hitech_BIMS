"""Pickup points saved on the Farm Distance Finder.

The only thing the finder stores. Farm positions stay on the Farm Master, and a
round worth keeping is saved by the Route Planner as a ``FarmRoute``.
"""
from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _


class FarmPickupPoint(models.Model):
    """A place somebody measures from often, kept under their own login.

    Private to its owner: a pickup point is as likely to be a house as a
    hatchery.
    """

    name = models.CharField(max_length=100)
    latitude = models.FloatField(
        validators=[MinValueValidator(-90), MaxValueValidator(90)])
    longitude = models.FloatField(
        validators=[MinValueValidator(-180), MaxValueValidator(180)])
    address = models.CharField(max_length=300, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                                   related_name="farm_pickup_points")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Saved Pickup Point")
        verbose_name_plural = _("Saved Pickup Points")
        ordering = ["name", "id"]
        constraints = [
            models.UniqueConstraint(fields=["created_by", "name"],
                                    name="uniq_pickup_point_name_per_user"),
        ]

    def __str__(self):
        return self.name


class RoutingUsage(models.Model):
    """What one provider has been asked for on one day, against the day's limit.

    ``units`` are cost units, not requests: a table counts one for each
    origin-destination pair, because that is what a provider bills. The row is
    shared by every web worker, so the limit holds across all of them.
    """

    day = models.DateField()
    provider = models.CharField(max_length=40)
    units = models.PositiveIntegerField(default=0)
    #: Provider calls that were actually started (retries are not counted again).
    calls = models.PositiveIntegerField(default=0)
    #: Units handed back because the provider never answered.
    refunded_units = models.PositiveIntegerField(default=0)
    #: Asks turned away by a limit (the day's, or somebody's own).
    denied = models.PositiveIntegerField(default=0)
    #: The highest warning already raised today: 0, 80 or 100 (percent of the limit).
    warned_percent = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["day", "provider"],
                                               name="unique_routing_usage_day")]

    def __str__(self):
        return f"{self.provider} {self.day}: {self.units}"


class RoutingUserUsage(models.Model):
    """What one login has used in a minute or a day, so nobody can take it all.

    ``window`` is ``minute`` or ``day``; ``start`` is the beginning of that
    window (local midnight for a day). A new window is a new row, so the count
    resets by itself and old rows can be deleted at any time.
    """

    MINUTE = "minute"
    DAY = "day"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name="routing_usage")
    window = models.CharField(max_length=6)
    start = models.DateTimeField()
    units = models.PositiveIntegerField(default=0)
    #: Requests to a routing endpoint, whether or not they reached a provider.
    requests = models.PositiveIntegerField(default=0)
    denied = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "window", "start"],
                                               name="unique_routing_user_window")]
        indexes = [models.Index(fields=["window", "start"], name="routing_user_window_idx")]

    def __str__(self):
        return f"{self.user_id} {self.window} {self.start:%Y-%m-%d %H:%M}: {self.units}"


class RoutingCacheEntry(models.Model):
    """An answer kept for every web worker, and the few flags they share.

    Road answers only: a straight-line estimate is never stored here. The key
    names the provider, so changing provider cannot return the old one's answer,
    and holds no user, so one login cannot be served another's question.
    """

    key = models.CharField(max_length=120, unique=True)
    payload = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)

    def __str__(self):
        return self.key
