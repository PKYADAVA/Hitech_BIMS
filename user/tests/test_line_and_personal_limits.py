"""The Line limit, and what a personal profile leaves to the role.

A farm names its line in text, so it is on a line when the name and the branch
both match.
"""
import json

from django.core.cache import cache
from django.urls import reverse

from broiler.models import BroilerFarm, BroilerLine
from hr.models import Employee
from sales.models import Customer, CustomerGroup
from user.models import EmployeeAccessProfile, GroupAccessProfile
from user.services.record_reach import reach, records_in_reach
from user.services.scoping import (allowed_ids, customers_for, farm_ids_for,
                                   farms_for, is_unscoped, lines_for)
from user.tests.test_record_reach import ReachTestCase


class LineTestCase(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.lines = {}
        for side in "AB":
            self.lines[side] = BroilerLine.objects.create(
                description="L%s" % side, branch=self.site[side]["branch"],
                region=self.site[side]["farm"].region)

    def limit_lines(self, *lines, **others):
        GroupAccessProfile.objects.filter(group=self.role).delete()
        profile = GroupAccessProfile.objects.create(group=self.role, all_lines=False,
                                                    **others)
        profile.lines.set(lines)
        return profile

    def farm_names(self):
        return sorted(farms_for(self.user).values_list("farm_name", flat=True))


class LineLimitTests(LineTestCase):
    def test_only_the_farms_on_the_line(self):
        self.limit_lines(self.lines["A"])
        self.assertEqual(self.farm_names(), ["Farm A"])
        self.assertEqual(farm_ids_for(self.user), {self.site["A"]["farm"].id})

    def test_the_farm_list_page_and_batches_follow(self):
        self.limit_lines(self.lines["A"])
        farms = self.client.get(reverse("broiler_farm_list")).json()
        self.assertEqual([f["farm_name"] for f in farms], ["Farm A"])
        batches = self.client.get(reverse("broiler_batch_list")).json()
        self.assertEqual({b["broiler_farm_id"] for b in batches},
                         {self.site["A"]["farm"].id})

    def test_records_follow_both_when_listed_and_when_opened(self):
        mine, others = self.transfer("A", "A", "MINE"), self.transfer("B", "B", "OTHER")
        self.limit_lines(self.lines["A"])
        self.assertEqual(reach(self.user, mine), (True, True))
        self.assertEqual(reach(self.user, others), (False, False))
        listed = records_in_reach(self.user, type(mine).objects.all())
        self.assertEqual([t.trnum for t in listed], ["MINE"])
        self.assertEqual(self.client.get(self.url(others)).status_code, 404)

    def test_the_same_name_in_another_branch_is_another_line(self):
        BroilerFarm.objects.filter(pk=self.site["B"]["farm"].pk).update(line="LA")
        self.limit_lines(self.lines["A"])
        self.assertEqual(self.farm_names(), ["Farm A"])

    def test_the_name_is_matched_whatever_its_case(self):
        BroilerFarm.objects.filter(pk=self.site["A"]["farm"].pk).update(line="la")
        self.limit_lines(self.lines["A"])
        self.assertEqual(self.farm_names(), ["Farm A"])

    def test_a_farm_on_no_known_line_is_outside_every_line(self):
        BroilerFarm.objects.filter(pk=self.site["A"]["farm"].pk).update(line="")
        self.limit_lines(self.lines["A"])
        self.assertEqual(self.farm_names(), [])

    def test_not_all_lines_with_none_chosen_limits_nothing(self):
        self.limit_lines()
        self.assertIsNone(allowed_ids(self.user, "lines"))
        self.assertIsNone(farm_ids_for(self.user))
        self.assertEqual(self.farm_names(), ["Farm A", "Farm B"])

    def test_the_line_pickers_and_list_offer_only_theirs(self):
        self.limit_lines(self.lines["A"])
        self.assertEqual([l.description for l in lines_for(self.user)], ["LA"])
        listed = self.client.get(reverse("broiler_line_list")).json()
        self.assertEqual([l["description"] for l in listed], ["LA"])
        picked = self.client.get(reverse("get_lines_by_branch"),
                                 {"branch_id": self.site["B"]["branch"].id})
        self.assertEqual(picked.json()["lines"], [])

    def test_another_line_cannot_be_opened_by_number(self):
        self.limit_lines(self.lines["A"])
        self.assertEqual(reach(self.user, self.lines["A"]), (True, True))
        self.assertEqual(reach(self.user, self.lines["B"]), (False, False))


class RenameTests(LineTestCase):
    def rename(self, line, name):
        return self.client.put(
            reverse("broiler_line_edit", args=[line.id]),
            data=json.dumps({"region": line.region_id, "branch": line.branch_id,
                             "description": name}),
            content_type="application/json")

    def line_of(self, side):
        return BroilerFarm.objects.get(pk=self.site[side]["farm"].pk).line

    def test_farms_move_with_the_new_name(self):
        self.assertEqual(self.rename(self.lines["A"], "North").status_code, 200)
        self.assertEqual((self.line_of("A"), self.line_of("B")), ("North", "LB"))
        self.limit_lines(self.lines["A"])
        self.assertEqual(self.farm_names(), ["Farm A"])

    def test_farms_stay_put_while_another_line_keeps_the_name(self):
        BroilerLine.objects.create(description="LA", branch=self.site["A"]["branch"],
                                   region=self.site["A"]["farm"].region)
        self.assertEqual(self.rename(self.lines["A"], "North").status_code, 200)
        self.assertEqual(self.line_of("A"), "LA")


class PersonalLimitTests(LineTestCase):
    def personal(self, **flags):
        employee = Employee.objects.create(full_name="Manager", user=self.user)
        return EmployeeAccessProfile.objects.create(employee=employee, **flags)

    def test_the_roles_line_limit_still_applies(self):
        self.limit_lines(self.lines["A"])
        self.personal()                      # everything its own boxes cover
        self.assertEqual(self.farm_names(), ["Farm A"])

    def test_the_roles_customer_group_limit_still_applies(self):
        groups = {side: CustomerGroup.objects.create(description="Group %s" % side)
                  for side in "AB"}
        for side in "AB":
            Customer.objects.create(name="Customer %s" % side, customer_group=groups[side],
                                    mobile="90000000%02d" % ord(side))
        profile = GroupAccessProfile.objects.create(group=self.role,
                                                    all_customer_groups=False)
        profile.customer_groups.set([groups["A"]])
        self.personal()
        self.assertEqual([c.name for c in customers_for(self.user)], ["Customer A"])

    def test_branches_still_come_from_the_personal_profile(self):
        self.limit("branch", "A")
        profile = self.personal(all_branches=False)
        profile.branches.set([self.site["B"]["branch"]])
        self.assertEqual(self.farm_names(), ["Farm B"])

    def test_a_personal_profile_with_no_role_profile_limits_no_group_or_line(self):
        self.personal()
        self.assertFalse(is_unscoped(self.user))
        for scope in ("lines", "customer_groups", "supplier_groups"):
            with self.subTest(scope=scope):
                self.assertIsNone(allowed_ids(self.user, scope))
        self.assertEqual(self.farm_names(), ["Farm A", "Farm B"])
