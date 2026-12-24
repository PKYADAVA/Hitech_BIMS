"""Who has used how much road routing: ``python manage.py routing_usage [--days N] [--purge]``.

Prints each provider's units, calls, refunds and refusals per day against its
limit, and the logins that used the most. Read-only unless ``--purge`` is given,
which deletes expired cache entries and counters older than the report needs.
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db.models import Sum
from django.utils import timezone

from broiler.models import RoutingCacheEntry, RoutingUsage, RoutingUserUsage
from broiler.services import routing_control as control


class Command(BaseCommand):
    help = "Report road-routing usage against its limits."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=7, help="how many days back (default 7)")
        parser.add_argument("--purge", action="store_true",
                            help="delete expired cache entries and old counters")

    def handle(self, *args, **options):
        days = max(1, options["days"])
        since = timezone.localdate() - timedelta(days=days - 1)
        self.stdout.write(f"Routing usage since {since}\n")
        self.stdout.write("Day         Provider          Units  Calls  Refunded  Refused  Limit  Used")
        for row in RoutingUsage.objects.filter(day__gte=since).order_by("-day", "provider"):
            limit = control.daily_limit(row.provider)
            used = f"{row.units * 100 // limit}%" if limit else "-"
            self.stdout.write(
                f"{row.day}  {row.provider:<16} {row.units:>6} {row.calls:>6} "
                f"{row.refunded_units:>9} {row.denied:>8} {limit or 'none':>6}  {used}")
        top = (RoutingUserUsage.objects
               .filter(window=RoutingUserUsage.DAY, start__gte=control.day_start()
                       - timedelta(days=days - 1))
               .values("user__username").annotate(units=Sum("units"), refused=Sum("denied"))
               .order_by("-units")[:10])
        self.stdout.write("\nLogins using the most:")
        for row in top:
            self.stdout.write(f"  {row['user__username']:<24} {row['units']:>7} units, "
                              f"{row['refused']} refused")
        if options["purge"]:
            now = timezone.now()
            gone = RoutingCacheEntry.objects.filter(expires_at__lt=now).delete()[0]
            old = RoutingUserUsage.objects.filter(
                start__lt=now - timedelta(days=62)).delete()[0]
            self.stdout.write(f"\nPurged {gone} expired cache entries and {old} old counters.")
