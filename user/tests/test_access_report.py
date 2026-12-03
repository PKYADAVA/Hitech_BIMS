"""The access report: it says what the ERP says, and it only reads."""
import json
import os
import tempfile
from io import StringIO

from django.contrib.auth.models import Group, User
from django.core.management import CommandError, call_command
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from broiler.models import Branch, Region
from user.models import GroupAccessProfile, GroupTabPermission
from user.services.access_report import differences, snapshot


class AccessReportTestCase(TestCase):
    def setUp(self):
        region = Region.objects.create(description="East")
        self.alpha = Branch.objects.create(branch_name="Alpha", region=region, prefix="ALP")
        self.bravo = Branch.objects.create(branch_name="Bravo", region=region, prefix="BRV")
        self.role = Group.objects.create(name="Branch Manager")
        self.row = GroupTabPermission.objects.create(
            group=self.role, tab_code="bird_sale_list", can_view=True, can_add=True)
        self.profile = GroupAccessProfile.objects.create(
            group=self.role, all_branches=False)
        self.profile.branches.add(self.alpha)
        self.user = User.objects.create_user("manager", password="pw")
        self.user.groups.add(self.role)
        User.objects.create_user("gone", password="pw", is_active=False)


class SnapshotTests(AccessReportTestCase):
    def test_it_records_screens_and_record_limits(self):
        report = snapshot()
        self.assertNotIn("gone", report)
        mine = report["manager"]
        self.assertEqual(mine["roles"], ["Branch Manager"])
        self.assertIn("add", mine["web"]["bird_sale_list"])
        # Unset Save follows Add, and the report says what applies.
        self.assertIn("save", mine["web"]["bird_sale_list"])
        self.assertNotIn("delete", mine["web"]["bird_sale_list"])
        self.assertEqual(mine["records"]["branch"], [self.alpha.id])
        self.assertEqual(mine["records"]["customer group"], "all")
        self.assertFalse(mine["records"]["personal limits"])

    def test_it_can_be_asked_for_named_users(self):
        self.assertEqual(list(snapshot(["gone"])), ["gone"])

    def test_it_only_reads(self):
        with CaptureQueriesContext(connection) as queries:
            snapshot()
        writes = [q["sql"] for q in queries.captured_queries
                  if q["sql"].lstrip().split(" ", 1)[0].upper()
                  in ("INSERT", "UPDATE", "DELETE")]
        self.assertEqual(writes, [])


class DifferenceTests(AccessReportTestCase):
    def test_nothing_changed_is_said_plainly(self):
        self.assertEqual(differences(snapshot(), snapshot()), {})

    def test_it_names_what_was_gained_and_lost(self):
        before = snapshot()
        self.row.can_add = False
        self.row.can_edit = True
        self.row.save()
        self.profile.branches.set([self.bravo])
        lines = "\n".join(differences(before, snapshot())["manager"])
        self.assertIn("web lost on bird_sale_list", lines)
        self.assertIn("add", lines)
        self.assertIn("web gained on bird_sale_list", lines)
        self.assertIn("branch records: loses 1, gains 1", lines)

    def test_a_limit_being_lifted_stands_out(self):
        before = snapshot()
        self.profile.all_branches = True
        self.profile.save()
        lines = "\n".join(differences(before, snapshot())["manager"])
        self.assertIn("now ALL", lines)


class CommandTests(AccessReportTestCase):
    def run_command(self, *args):
        out = StringIO()
        call_command("access_report", *args, stdout=out)
        return out.getvalue()

    def test_saves_compares_and_will_not_write_over(self):
        with tempfile.TemporaryDirectory() as folder:
            before = os.path.join(folder, "before.json")
            after = os.path.join(folder, "after.json")
            self.assertIn("Users written down: 1", self.run_command("--save", before))
            with self.assertRaises(CommandError):
                self.run_command("--save", before)
            self.run_command("--save", after)
            self.assertIn("No difference", self.run_command("--compare", before, after))
            with open(before, encoding="utf-8") as handle:
                self.assertIn("manager", json.load(handle))

    def test_it_needs_one_job(self):
        with self.assertRaises(CommandError):
            self.run_command()
