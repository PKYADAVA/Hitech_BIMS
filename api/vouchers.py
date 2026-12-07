"""Payment vouchers for the phone: a header plus the lines that carry the money.

An Employee Payment or a Farmer GC Payment is a date and a narration on the header; every rupee sits on a
line. A register of headers alone would show no amount at all, so the header is sent with the total and the
number of lines, worked out from lines fetched together with the page (one extra query for the whole page,
not one per row).
"""
from __future__ import annotations

from decimal import Decimal

from rest_framework import serializers

from .serializers import serializer_factory


def voucher_serializer(model):
    """The model's serializer plus ``total_amount`` and ``line_count`` read off its ``lines``."""
    base = serializer_factory(model)

    class VoucherSerializer(base):
        total_amount = serializers.SerializerMethodField()
        line_count = serializers.SerializerMethodField()

        def get_total_amount(self, obj):
            return str(sum((line.amount for line in obj.lines.all()), Decimal("0")))

        def get_line_count(self, obj):
            return len(obj.lines.all())

    VoucherSerializer.__name__ = f"{model.__name__}VoucherSerializer"
    return VoucherSerializer


class PrefetchLines:
    """Mixin for the viewset: bring the lines in with the page so the totals cost one query."""

    def get_queryset(self):
        return super().get_queryset().prefetch_related("lines")
