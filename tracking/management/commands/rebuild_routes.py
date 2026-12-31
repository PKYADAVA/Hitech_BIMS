"""Recompute stored route days from their saved points.

A day's route (its distance, stops and Travelled rows) is worked out when points
arrive, so a day already stored keeps the figures of the rules it was built by.
This runs the current rules again over the points already saved. Nothing is
fetched from a phone or a provider and no point is added or removed.

It only lists what it would change unless --apply is given.
"""
from datetime import date

from django.core.management.base import BaseCommand, CommandError

from tracking.models import EmployeeRoute
from tracking.services.route_service import RouteBuilder


def _day(text):
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise CommandError(f"{text!r} is not a date; use YYYY-MM-DD.") from exc


class Command(BaseCommand):
    help = "Rebuild stored route days from their saved points (lists only, unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument("--from", dest="start", required=True, help="First day, YYYY-MM-DD.")
        parser.add_argument("--to", dest="end", help="Last day, YYYY-MM-DD (default: the same as --from).")
        parser.add_argument("--employee", type=int, help="Only this employee's id.")
        parser.add_argument("--include-vendor", action="store_true",
                            help="Also rebuild days a tracking provider recorded (default: phone-app days only).")
        parser.add_argument("--apply", action="store_true", help="Actually rebuild; without it nothing changes.")

    def handle(self, *args, **options):
        start = _day(options["start"])
        end = _day(options["end"]) if options["end"] else start
        if end < start:
            raise CommandError("--to is before --from.")

        routes = EmployeeRoute.objects.filter(date__gte=start, date__lte=end).select_related("employee")
        if not options["include_vendor"]:
            routes = routes.filter(provider__isnull=True)
        if options["employee"]:
            routes = routes.filter(employee_id=options["employee"])
        routes = routes.order_by("date", "employee_id")

        builder = RouteBuilder()
        done = failed = 0
        for route in routes:
            label = f"{route.date} {route.employee.full_name or route.employee_id}"
            before = route.total_distance_km
            if not options["apply"]:
                self.stdout.write(f"would rebuild: {label} (distance now {before} km)")
                done += 1
                continue
            try:
                after = builder.rebuild(route.employee, route.date).total_distance_km
            except Exception as exc:  # one bad day must not stop the rest
                failed += 1
                self.stderr.write(f"failed: {label}: {exc}")
                continue
            done += 1
            self.stdout.write(f"rebuilt: {label}: {before} km -> {after} km")

        verb = "rebuilt" if options["apply"] else "would rebuild"
        self.stdout.write(f"{verb}: {done}" + (f", failed: {failed}" if failed else ""))
        if not options["apply"] and done:
            self.stdout.write("Nothing was changed. Add --apply to rebuild.")
