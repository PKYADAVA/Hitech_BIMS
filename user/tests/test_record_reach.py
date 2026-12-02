"""A record opened by its number is held to the same limits as the lists.

The rule: it can be read when any limited place on it is yours, and changed or
deleted only when every limited place on it is yours. Only kinds of limit you
actually have count, and a record tied to no place is nobody's to refuse.
"""
from datetime import date, timedelta

from django.apps import apps
from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import NoReverseMatch, reverse

from account.models import ChartOfAccount
from broiler.models import (Branch, BroilerBatch, BroilerFarm, Farmer, Region,
                            Supervisor)
from hr.models import Employee
from inventory.models import (Item, ItemCategory, StockIssue, StockIssueItem,
                              StockTransfer, Warehouse)
from user.access import ALL_TAB_CODES
from user.models import (EmployeeAccessProfile, GroupAccessProfile,
                         GroupTabPermission)
from user.services.record_reach import RECORDS, places_of, reach


class ReachTestCase(TestCase):
    def setUp(self):
        self.today = date.today()
        region = Region.objects.create(description="East")
        self.site = {}
        for side in "AB":
            branch = Branch.objects.create(branch_name="Branch %s" % side,
                                           region=region, prefix="BR%s" % side)
            supervisor = Supervisor.objects.create(branch=branch, name="Sup %s" % side)
            farm = BroilerFarm.objects.create(
                branch=branch, supervisor=supervisor, region=region, line="L%s" % side,
                farmer=Farmer.objects.create(farmer_name="Farmer %s" % side),
                farm_name="Farm %s" % side, farm_capacity=100)
            self.site[side] = dict(
                branch=branch, farm=farm,
                batch=BroilerBatch.objects.create(
                    broiler_farm=farm, batch_name="B-%s" % side,
                    start_date=self.today - timedelta(days=5)),
                store=Warehouse.objects.create(name="Store %s" % side))
        self.item = Item.objects.create(
            description="Feed", category=ItemCategory.objects.create(name="Feed"),
            valuation_method="Weighted Average", standard_cost_per_unit=40,
            usage="Consumed", source="Purchased", type="Raw Material",
            item_account="Expense")
        self.role = Group.objects.create(name="Branch Manager")
        GroupTabPermission.objects.bulk_create([
            GroupTabPermission(group=self.role, tab_code=tab, can_view=True, can_add=True,
                               can_edit=True, can_delete=True, can_print=True)
            for tab in ALL_TAB_CODES])
        self.user = User.objects.create_user("manager", password="pw")
        self.user.groups.add(self.role)
        self.client.force_login(self.user)

    def limit(self, kind, side="A"):
        """Limit the role to one side's branch, farm or warehouse."""
        GroupAccessProfile.objects.filter(group=self.role).delete()
        flag, field, key = {
            "branch": ("all_branches", "branches", "branch"),
            "farm": ("all_farms", "farms", "farm"),
            "warehouse": ("all_sectors", "sectors", "store")}[kind]
        profile = GroupAccessProfile.objects.create(group=self.role, **{flag: False})
        getattr(profile, field).set([self.site[side][key]])

    def transfer(self, from_side, to_side, number):
        StockTransfer.objects.bulk_create([StockTransfer(
            date=self.today, item=self.item, quantity=1, trnum=number,
            from_warehouse=self.site[from_side]["store"], to_location_type="farm",
            to_farm=self.site[to_side]["farm"], to_batch=self.site[to_side]["batch"])])
        return StockTransfer.objects.get(trnum=number)

    def url(self, transfer):
        return reverse("stock_transfer_api", args=[transfer.id])

    def issue(self):
        """A stock issue with no lines yet."""
        account = ChartOfAccount.objects.get_or_create(
            code="5001", defaults={"description": "Issued", "type": "Expense"})[0]
        return StockIssue.objects.create(date=self.today, chart_of_account=account)


class RuleTests(ReachTestCase):
    def verdict(self, record):
        return reach(self.user, record)

    def test_places_come_from_the_record_and_its_lines(self):
        both = self.transfer("A", "B", "T1")
        self.assertEqual(places_of(both), {
            ("warehouse", self.site["A"]["store"].id), ("farm", self.site["B"]["farm"].id)})
        issue = self.issue()
        for side in "AB":
            StockIssueItem.objects.create(
                issue=issue, item=self.item, quantity=1, location_type="farm",
                farm=self.site[side]["farm"], batch=self.site[side]["batch"])
        self.assertEqual(places_of(issue), {
            ("farm", self.site["A"]["farm"].id), ("farm", self.site["B"]["farm"].id)})

    def test_a_place_is_its_own_place(self):
        self.assertEqual(places_of(self.site["A"]["batch"]),
                         {("farm", self.site["A"]["farm"].id)})
        self.assertEqual(places_of(self.site["A"]["branch"]),
                         {("branch", self.site["A"]["branch"].id)})

    def test_view_one_change_all(self):
        for kind in ("branch", "farm"):
            self.limit(kind)
            with self.subTest(limit=kind):
                self.assertEqual(self.verdict(self.transfer("A", "A", kind + "1")),
                                 (True, True))
                self.assertEqual(self.verdict(self.transfer("A", "B", kind + "2")),
                                 (False, False))
        # A warehouse limit: the same transfer now has one limited place, B's store.
        self.limit("warehouse")
        self.assertEqual(self.verdict(self.transfer("A", "B", "W1")), (True, True))
        self.assertEqual(self.verdict(self.transfer("B", "A", "W2")), (False, False))

    def test_two_limited_places_one_theirs_reads_but_does_not_change(self):
        self.limit("farm")
        issue = self.issue()
        for side in "AB":
            StockIssueItem.objects.create(
                issue=issue, item=self.item, quantity=1, location_type="farm",
                farm=self.site[side]["farm"], batch=self.site[side]["batch"])
        self.assertEqual(self.verdict(issue), (True, False))

    def test_no_place_and_no_limit_refuse_nothing(self):
        self.assertEqual(self.verdict(self.transfer("B", "B", "T9")), (True, True))
        self.limit("farm")
        self.assertEqual(self.verdict(self.issue()), (True, True))

    def test_personal_limits_are_used_when_a_person_has_them(self):
        employee = Employee.objects.create(full_name="Probe", user=self.user)
        profile = EmployeeAccessProfile.objects.create(employee=employee, all_branches=False)
        profile.branches.set([self.site["A"]["branch"]])
        self.assertEqual(self.verdict(self.site["A"]["farm"]), (True, True))
        self.assertEqual(self.verdict(self.site["B"]["farm"]), (False, False))


class AddressTests(ReachTestCase):
    def test_another_branchs_transfer_is_not_found(self):
        for kind in ("branch", "farm"):
            self.limit(kind)
            theirs = self.transfer("B", "B", kind + "B")
            with self.subTest(limit=kind):
                self.assertEqual(self.client.get(self.url(theirs)).status_code, 404)
                self.assertEqual(self.client.delete(self.url(theirs)).status_code, 404)
                self.assertTrue(StockTransfer.objects.filter(id=theirs.id).exists())

    def test_ones_own_still_opens_and_deletes(self):
        self.limit("branch")
        mine = self.transfer("A", "A", "MINE")
        self.assertEqual(self.client.get(self.url(mine)).status_code, 200)
        self.assertEqual(self.client.delete(self.url(mine)).status_code, 200)

    def test_a_shared_record_opens_but_will_not_change(self):
        self.limit("farm")
        issue = self.issue()
        for side in "AB":
            StockIssueItem.objects.create(
                issue=issue, item=self.item, quantity=1, location_type="farm",
                farm=self.site[side]["farm"], batch=self.site[side]["batch"])
        url = reverse("stock_issue_api", args=[issue.id])
        self.assertEqual(self.client.get(url).status_code, 200)
        response = self.client.delete(url)
        self.assertEqual(response.status_code, 403)
        self.assertIn("outside", response.json()["error"])
        self.assertTrue(StockIssue.objects.filter(id=issue.id).exists())

    def test_the_other_ways_in_to_a_transfer_are_held_too(self):
        self.limit("branch")
        theirs = self.transfer("B", "B", "WAYS")
        for name in ("stock_transfer_attachments", "stock_transfer_transaction_history"):
            with self.subTest(address=name):
                self.assertEqual(
                    self.client.get(reverse(name, args=[theirs.id])).status_code, 404)

    def test_place_records_of_another_branch(self):
        self.limit("branch")
        farm = self.site["B"]["farm"]
        self.assertEqual(self.client.get(
            reverse("broiler_farm_detail", args=[farm.id])).status_code, 404)
        self.assertEqual(self.client.get(
            reverse("farm_open_batches", args=[farm.id])).status_code, 404)

    def test_a_record_that_does_not_exist_is_left_to_the_screen(self):
        self.limit("branch")
        self.assertEqual(self.client.get(
            reverse("stock_transfer_api", args=[999999])).status_code, 404)

    def test_someone_without_limits_is_unaffected(self):
        theirs = self.transfer("B", "B", "FREE")
        self.assertEqual(self.client.get(self.url(theirs)).status_code, 200)
        self.client.force_login(User.objects.create_superuser("boss", "b@x.com", "pw"))
        self.limit("branch")
        self.assertEqual(self.client.get(self.url(theirs)).status_code, 200)


class RegistryTests(TestCase):
    """The list of protected addresses cannot quietly go stale."""

    def test_every_entry_names_a_real_model_address_and_number(self):
        from django.urls import get_resolver

        patterns = {}

        def walk(items):
            for p in items:
                if hasattr(p, "url_patterns"):
                    walk(p.url_patterns)
                elif p.name:
                    patterns.setdefault(p.name, set()).update(p.pattern.converters)

        walk(get_resolver().url_patterns)
        for label, entry in RECORDS.items():
            model = apps.get_model(label)
            for accessor in entry.get("lines", ()):
                self.assertTrue(hasattr(model, accessor), (label, accessor))
            for url_name, kwarg in entry["urls"]:
                with self.subTest(address=url_name):
                    self.assertIn(url_name, patterns)
                    self.assertIn(kwarg, patterns[url_name])

    def test_no_address_is_listed_twice(self):
        names = [name for entry in RECORDS.values() for name, _kwarg in entry["urls"]]
        self.assertEqual(sorted(names), sorted(set(names)))

    def test_every_record_with_a_listed_address_has_places_to_judge(self):
        place_labels = {"broiler.BroilerFarm", "broiler.BroilerBatch", "broiler.Branch",
                        "inventory.Warehouse"}
        for label, entry in RECORDS.items():
            model = apps.get_model(label)
            models = [model] + [getattr(model, a).rel.related_model
                                for a in entry.get("lines", ())]
            tied = model._meta.label in place_labels or any(
                f.is_relation and f.related_model._meta.label in place_labels
                for m in models for f in m._meta.fields)
            with self.subTest(record=label):
                self.assertTrue(tied)
