"""List saved Daily Entries that the entry rules would now refuse.

Read only: it changes nothing. The rules stop new bad records; this finds the
ones already saved, so that they can be corrected on screen.

    python manage.py check_daily_entries
    python manage.py check_daily_entries --limit 0     # list every one
"""
from django.core.management.base import BaseCommand
from django.db.models import Count, F, Q, Sum
from django.utils import timezone

from broiler.models import BroilerBatch, DailyEntry


class Command(BaseCommand):
    help = "List saved Daily Entries with duplicate days or impossible figures (read only)."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=20,
                            help="Lines to list under each heading (0 for all).")

    def handle(self, *args, **options):
        limit = options["limit"]
        self.found = 0
        self.stdout.write("Checking %d daily entries. Nothing is changed.\n"
                          % DailyEntry.objects.count())

        self.report("More than one entry for a batch on one day", self.duplicates(), limit)
        rows = DailyEntry.objects.select_related("farm", "batch")
        self.report("Negative figures", [
            self.line(e) for e in rows.filter(
                Q(feed_1_qty__lt=0) | Q(feed_2_qty__lt=0) | Q(avg_weight_gms__lt=0))], limit)
        self.report("Feed Kgs with no feed item", [
            self.line(e) for e in rows.filter(
                Q(feed_1__isnull=True, feed_1_qty__gt=0)
                | Q(feed_2__isnull=True, feed_2_qty__gt=0))], limit)
        self.report("Dated in the future", [
            self.line(e) for e in rows.filter(date__gt=timezone.localdate())], limit)

        early, over, sold_out = self.by_batch()
        self.report("Dated before the batch was placed", early, limit)
        self.report("Batches whose deaths and culls exceed the birds placed", over, limit)
        self.report("Stored feed stock below zero", [
            "%s  stock %s / %s" % (self.line(e), e.feed_1_stock, e.feed_2_stock)
            for e in rows.filter(Q(feed_1_stock__lt=0) | Q(feed_2_stock__lt=0))], limit)
        self.report("Entries with no batch", [
            self.line(e) for e in rows.filter(batch__isnull=True)], limit)
        self.report("For information: batches where deaths, culls and birds sold "
                    "come to more than were placed", sold_out, limit, counted=False)

        self.stdout.write("")
        if self.found:
            self.stdout.write(self.style.WARNING("%d item(s) to look at." % self.found))
        else:
            self.stdout.write(self.style.SUCCESS("Nothing to correct."))

    @staticmethod
    def line(entry):
        return "%s  %s  %s  %s" % (
            entry.entry_no, entry.date.strftime("%d-%m-%Y"), entry.farm.farm_name,
            entry.batch.batch_name if entry.batch else "(no batch)")

    def report(self, heading, lines, limit, counted=True):
        self.stdout.write("\n%s: %d" % (heading, len(lines)))
        if counted:
            self.found += len(lines)
        for text in lines[:limit or None]:
            self.stdout.write("  " + text)
        if limit and len(lines) > limit:
            self.stdout.write("  ... and %d more (--limit 0 lists all)" % (len(lines) - limit))

    def duplicates(self):
        groups = (DailyEntry.objects.values("farm_id", "batch_id", "date")
                  .annotate(n=Count("id")).filter(n__gt=1).order_by("date"))
        lines = []
        for group in groups:
            group.pop("n")
            same = DailyEntry.objects.filter(**group).select_related("farm", "batch").order_by("id")
            lines.append("%s  also %s" % (
                self.line(same[0]), ", ".join(e.entry_no for e in same[1:])))
        return lines

    def by_batch(self):
        from broiler.views import _flock_counts, _placement_date

        early, over, sold_out = [], [], []
        batches = (BroilerBatch.objects.filter(daily_entries__isnull=False)
                   .select_related("broiler_farm").distinct().order_by("id"))
        for batch in batches:
            placed_on = _placement_date(batch)
            if placed_on:
                early += [self.line(e) for e in DailyEntry.objects
                          .filter(batch=batch, date__lt=placed_on)
                          .select_related("farm", "batch")]
            counts = _flock_counts(batch)
            if not counts["placed"]:
                continue
            totals = DailyEntry.objects.filter(batch=batch).aggregate(
                lost=Sum(F("mortality") + F("culls")))
            lost = totals["lost"] or 0
            name = "%s  %s" % (batch.broiler_farm.farm_name, batch.batch_name)
            if lost > counts["placed"]:
                over.append("%s  placed %d, deaths and culls %d" % (name, counts["placed"], lost))
            elif lost + counts["sold"] > counts["placed"]:
                sold_out.append("%s  placed %d, deaths and culls %d, sold %d"
                                % (name, counts["placed"], lost, counts["sold"]))
        return early, over, sold_out
