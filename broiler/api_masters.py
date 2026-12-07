"""Bird Category and Feed Phase Master (with its phases) on the phone API.

The web saves a Feed Phase Master and all its phases in one go, checking the whole set
(``broiler.views._validate_feed_phase``: dates ordered, at least one phase, no overlapping ages, at
most one open-ended phase and it last). The phone adds one phase at a time, so each phase is checked
against its siblings with that same function — the rule is the web's, applied as the set grows.

Registered under ``/api/v1/broiler/…`` by :func:`register_masters` (called from ``broiler.api.register``).
"""
from __future__ import annotations

from django.db.models import Max
from rest_framework import serializers

from api.serializers import serializer_factory
from api.viewsets import ProtectedDeleteMixin, register_model

from .models import BirdCategory, FeedPhaseLine, FeedPhaseMaster


class BirdCategoryRules(ProtectedDeleteMixin):
    """A new category goes after the last one, as the web numbers it; the form has no order box."""

    protected_message = "This bird category is in use and cannot be deleted. Make it inactive instead."

    def perform_create(self, serializer):
        last = BirdCategory.objects.aggregate(top=Max("sort_order"))["top"] or 0
        serializer.save(sort_order=last + 1)


class FeedPhaseMasterSerializer(serializer_factory(FeedPhaseMaster)):
    def validate(self, attrs):
        current = self.instance
        start = attrs.get("effective_from", getattr(current, "effective_from", None))
        end = attrs.get("effective_to", getattr(current, "effective_to", None))
        if start and end and start > end:
            raise serializers.ValidationError(
                {"effective_to": "Effective From must be on or before Effective To."})
        return attrs


class FeedPhaseLineSerializer(serializer_factory(FeedPhaseLine)):
    def validate(self, attrs):
        from .views import _validate_feed_phase

        current = self.instance
        master = attrs.get("master") or getattr(current, "master", None)
        feed_item = attrs.get("feed_item", getattr(current, "feed_item", None))
        if feed_item is None:
            raise serializers.ValidationError({"feed_item": "Choose the feed item for this phase."})

        from_age = attrs.get("from_age", getattr(current, "from_age", 0)) or 0
        # The web reads a blank or zero "To Age" as "& above" and stores it empty.
        to_age = attrs.get("to_age", getattr(current, "to_age", None)) or None
        if "to_age" in attrs:
            attrs["to_age"] = to_age

        siblings = master.lines.exclude(pk=current.pk) if current else master.lines.all()
        rows = [{"feed_item": line.feed_item_id, "from_age": line.from_age, "to_age": line.to_age}
                for line in siblings]
        rows.append({"feed_item": feed_item.pk, "from_age": from_age, "to_age": to_age})
        problem = _validate_feed_phase({"lines": rows})
        if problem:
            raise serializers.ValidationError(problem)

        if current is None:  # numbered after the phases already there, as the web numbers its rows
            count = siblings.count()
            attrs.setdefault("seq_no", count + 1)
            attrs.setdefault("priority", count + 1)
        return attrs


def register_masters(router) -> None:
    register_model(router, "broiler/bird-categories", BirdCategory, mixins=(BirdCategoryRules,),
                   search_fields=["name"], ordering=["sort_order", "name"])
    register_model(router, "broiler/feed-phase-masters", FeedPhaseMaster,
                   serializer=FeedPhaseMasterSerializer, mixins=(ProtectedDeleteMixin,),
                   search_fields=["program", "description"], ordering=["-created_at"])
    register_model(router, "broiler/feed-phase-lines", FeedPhaseLine,
                   serializer=FeedPhaseLineSerializer,
                   search_fields=["phase_code"], ordering=["seq_no", "id"])
