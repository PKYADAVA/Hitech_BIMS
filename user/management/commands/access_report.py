"""Write down every user's access, or compare two such reports. Reads only.

    python manage.py access_report --save before.json
    (make the change)
    python manage.py access_report --save after.json
    python manage.py access_report --compare before.json after.json

The files name users and what they may do. Keep them private and out of git.
"""
import json
import os

from django.core.management.base import BaseCommand, CommandError

from user.services.access_report import differences, snapshot


class Command(BaseCommand):
    help = "Save each user's current access, or compare two saved reports."

    def add_arguments(self, parser):
        parser.add_argument("--save", metavar="FILE")
        parser.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"))
        parser.add_argument("--user", action="append", dest="users", metavar="NAME")

    def handle(self, *args, **options):
        if bool(options["save"]) == bool(options["compare"]):
            raise CommandError("Give either --save FILE or --compare BEFORE AFTER.")
        if options["compare"]:
            self.compare(*options["compare"])
        else:
            self.save(options["save"], options["users"])

    def save(self, path, users):
        if os.path.exists(path):
            raise CommandError("%s exists already; a report is not written over." % path)
        report = snapshot(users)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=1, sort_keys=True)
        full = sum(1 for r in report.values() if r["full access"])
        personal = sum(1 for r in report.values() if r["records"]["personal limits"])
        limited = sum(1 for r in report.values() if any(
            isinstance(v, list) for v in r["records"].values()))
        self.stdout.write("Users written down: %d" % len(report))
        self.stdout.write("  with full access: %d" % full)
        self.stdout.write("  with personal limits: %d" % personal)
        self.stdout.write("  with some record limit: %d" % limited)
        self.stdout.write("Saved to %s" % path)

    def compare(self, before, after):
        reports = []
        for path in (before, after):
            with open(path, encoding="utf-8") as handle:
                reports.append(json.load(handle))
        changed = differences(*reports)
        if not changed:
            self.stdout.write("No difference in access for any user.")
            return
        self.stdout.write("Access differs for %d user(s):" % len(changed))
        for name, lines in changed.items():
            self.stdout.write("\n%s" % name)
            for line in lines:
                self.stdout.write("   " + line)
