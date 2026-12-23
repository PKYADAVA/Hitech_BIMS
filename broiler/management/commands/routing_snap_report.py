"""Which farms the routing map cannot place on a road: ``python manage.py routing_snap_report``.

Asks the configured OSRM, one farm at a time, where the nearest road to each farm's
recorded position is. A farm whose position is far from any road is either recorded
in the wrong place or missing its access road in OpenStreetMap, and needs a person to
look at it. Nothing is changed: the farm master is only read, and no coordinate is
ever corrected automatically.

    python manage.py routing_snap_report                   # every farm with a position
    python manage.py routing_snap_report --branch 3 --csv farms_to_check.csv
    python manage.py routing_snap_report --only-problems

Each farm costs one routing unit and counts against the day's limits like any call,
so a self-hosted OSRM is the intended provider.
"""
import csv

from django.core.management.base import BaseCommand, CommandError

from broiler.models import BroilerFarm
from broiler.services import routing_control as control
from broiler.services.route_planner import farm_point
from broiler.services.routing import (OSRMProvider, RoutingError, get_provider, snap_note)


class Command(BaseCommand):
    help = "Report how far each farm's recorded position is from the nearest road OSRM knows."

    def add_arguments(self, parser):
        parser.add_argument("--branch", type=int, help="only this branch's farms (branch id)")
        parser.add_argument("--csv", help="also write the report to this file")
        parser.add_argument("--only-problems", action="store_true",
                            help="list only farms that need a position check")

    def handle(self, *args, **options):
        try:
            provider = get_provider()
        except RoutingError as exc:
            raise CommandError(str(exc))
        if not isinstance(provider, OSRMProvider):
            raise CommandError("This report needs ROUTING_PROVIDER=osrm.")
        farms = BroilerFarm.objects.select_related("branch").order_by("branch__branch_name",
                                                                     "farm_name")
        if options["branch"]:
            farms = farms.filter(branch_id=options["branch"])
        rows, skipped = [], 0
        with control.acting_as(None):
            for farm in farms:
                point = farm_point(farm)
                if point is None:
                    skipped += 1
                    continue
                try:
                    found = provider.nearest(point)
                except RoutingError as exc:
                    found = {"snap_m": None, "status": "error", "snapped": None,
                             "name": str(exc)}
                rows.append((farm, point, found))
        self.stdout.write(f"{len(rows)} farms checked, {skipped} without a usable position "
                          f"(not asked about).\n")
        header = ["branch", "farm", "latitude", "longitude", "metres_to_road", "status", "road"]
        shown = []
        for farm, point, found in rows:
            check = found["status"] in ("review", "rejected", "error", "unknown")
            if options["only_problems"] and not check:
                continue
            shown.append([farm.branch.branch_name if farm.branch_id else "", farm.farm_name,
                          point[0], point[1], found["snap_m"], found["status"], found["name"]])
            flag = "CHECK" if check else ("note " if found["status"] == "warning" else "ok   ")
            self.stdout.write(f"{flag}  {shown[-1][0]:<14} {farm.farm_name:<28} "
                              f"{'-' if found['snap_m'] is None else found['snap_m']:>8} m  "
                              f"{snap_note(found, farm.farm_name) or ''}")
        counts = {}
        for _farm, _point, found in rows:
            counts[found["status"]] = counts.get(found["status"], 0) + 1
        self.stdout.write("\nSummary: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
        self.stdout.write("Limits: ok up to the warning distance; 'review' and 'rejected' farms "
                          "need their position or their road checked.")
        if options["csv"]:
            with open(options["csv"], "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(header)
                writer.writerows(shown)
            self.stdout.write(f"Written to {options['csv']}")
