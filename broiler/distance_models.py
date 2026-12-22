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
    """Calls made to a routing provider on one day, for the daily limit."""

    day = models.DateField()
    provider = models.CharField(max_length=40)
    units = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["day", "provider"],
                                               name="unique_routing_usage_day")]

    def __str__(self):
        return f"{self.provider} {self.day}: {self.units}"
