"""The security boundary: who can see which notification.

These are the tests that matter most in this module. A bug in a detector shows
up as a missing or noisy alert; a bug here shows one branch's data to another
branch, which is the thing the specification is most explicit about.
"""
from __future__ import annotations

from django.contrib.auth.models import Group, User
from django.test import TestCase

from alerthub.constants import Operator, Priority
from alerthub.engine import raise_alert, unread_count
from alerthub.models import AlertRule, Notification, NotificationRecipient
from alerthub.scoping import audience_for, rule_applies_to, visible_notifications
from broiler.models import Branch, BroilerFarm, BroilerLine, Farmer, Region, Supervisor
from user.models import GroupAccessProfile


def make_farm(name, branch):
    """A minimal BroilerFarm.

    The farm master requires a supervisor and a farmer, so the fixture builds
    the whole chain. None of it matters to scoping beyond the branch link —
    it exists only to satisfy the not-null constraints.
    """
    supervisor = Supervisor.objects.create(branch=branch, name=f"{name} sup")
    farmer = Farmer.objects.create(farmer_name=f"{name} farmer")
    return BroilerFarm.objects.create(
        branch=branch, supervisor=supervisor, farmer=farmer,
        region=branch.region.description, line="L1",
        farm_name=name, farm_capacity=1000,
    )


class ScopeTestCase(TestCase):
    """Two branches, each with a farm and a user scoped to it."""

    @classmethod
    def setUpTestData(cls):
        region = Region.objects.create(description="East")
        cls.branch_a = Branch.objects.create(
            branch_name="Akbarpur", region=region, prefix="AKB"
        )
        cls.branch_b = Branch.objects.create(
            branch_name="Basti", region=region, prefix="BST"
        )
        cls.farm_a = make_farm("Akbarpur Farm", cls.branch_a)
        cls.farm_b = make_farm("Basti Farm", cls.branch_b)

        cls.group_a = Group.objects.create(name="Branch A team")
        cls.group_b = Group.objects.create(name="Branch B team")
        cls.group_all = Group.objects.create(name="Head office")

        # Scoped to branch A only.
        profile_a = GroupAccessProfile.objects.create(
            group=cls.group_a, all_branches=False, all_farms=False,
        )
        profile_a.branches.set([cls.branch_a])
        profile_a.farms.set([cls.farm_a])

        profile_b = GroupAccessProfile.objects.create(
            group=cls.group_b, all_branches=False, all_farms=False,
        )
        profile_b.branches.set([cls.branch_b])
        profile_b.farms.set([cls.farm_b])

        # Explicitly unrestricted on every dimension.
        GroupAccessProfile.objects.create(group=cls.group_all)

        cls.user_a = User.objects.create_user("ann", password="x")
        cls.user_a.groups.add(cls.group_a)
        cls.user_b = User.objects.create_user("bob", password="x")
        cls.user_b.groups.add(cls.group_b)
        cls.user_all = User.objects.create_user("hq", password="x")
        cls.user_all.groups.add(cls.group_all)

    def make_rule(self, **kwargs):
        defaults = dict(
            name="High mortality", rule_key="production.high_mortality",
            module="production", priority=Priority.CRITICAL, threshold=1,
            cooldown_hours=0,
        )
        defaults.update(kwargs)
        return AlertRule.objects.create(**defaults)


class VisibilityTests(ScopeTestCase):
    def test_branch_scoped_user_never_sees_another_branch(self):
        rule = self.make_rule()
        raise_alert(rule, title="A", dedupe_key="a", branch=self.branch_a,
                    farm=self.farm_a)
        raise_alert(rule, title="B", dedupe_key="b", branch=self.branch_b,
                    farm=self.farm_b)

        titles_a = set(
            visible_notifications(Notification.objects.all(), self.user_a)
            .values_list("title", flat=True)
        )
        self.assertEqual(titles_a, {"A"})

        titles_b = set(
            visible_notifications(Notification.objects.all(), self.user_b)
            .values_list("title", flat=True)
        )
        self.assertEqual(titles_b, {"B"})

    def test_unrestricted_user_sees_both_branches(self):
        rule = self.make_rule()
        raise_alert(rule, title="A", dedupe_key="a", branch=self.branch_a,
                    farm=self.farm_a)
        raise_alert(rule, title="B", dedupe_key="b", branch=self.branch_b,
                    farm=self.farm_b)

        titles = set(
            visible_notifications(Notification.objects.all(), self.user_all)
            .values_list("title", flat=True)
        )
        self.assertEqual(titles, {"A", "B"})

    def test_losing_access_hides_already_delivered_alerts(self):
        """Scope is re-checked on read, not frozen at delivery.

        This is the whole reason visibility has two gates. The recipient row
        stays; the alert stops being readable the moment the branch is taken
        away.
        """
        rule = self.make_rule()
        raise_alert(rule, title="A", dedupe_key="a", branch=self.branch_a,
                    farm=self.farm_a)
        self.assertEqual(
            visible_notifications(Notification.objects.all(), self.user_a).count(), 1
        )

        profile = self.group_a.access_profile
        profile.branches.set([self.branch_b])
        profile.farms.set([self.farm_b])

        self.assertEqual(
            visible_notifications(Notification.objects.all(), self.user_a).count(), 0
        )
        # The delivery record itself is untouched — it is history.
        self.assertEqual(
            NotificationRecipient.objects.filter(user=self.user_a).count(), 1
        )

    def test_anonymous_and_none_see_nothing(self):
        from django.contrib.auth.models import AnonymousUser

        rule = self.make_rule()
        raise_alert(rule, title="A", dedupe_key="a", branch=self.branch_a,
                    farm=self.farm_a)

        self.assertEqual(
            visible_notifications(Notification.objects.all(), AnonymousUser()).count(), 0
        )
        self.assertEqual(
            visible_notifications(Notification.objects.all(), None).count(), 0
        )

    def test_unscoped_columns_are_visible_to_scoped_users(self):
        """A system alert has no branch. That is not another branch's data."""
        rule = self.make_rule(rule_key="system.storage_low", module="system")
        raise_alert(rule, title="Disk", dedupe_key="disk")

        self.assertEqual(
            visible_notifications(Notification.objects.all(), self.user_a).count(), 1
        )

    def test_untargeted_user_sees_nothing_even_inside_their_scope(self):
        """Being in scope is not being told.

        The alert is about Branch A and user_a is scoped to Branch A, but the
        rule only notifies Branch B's group, so it never reaches them.
        """
        rule = self.make_rule()
        rule.notify_groups.set([self.group_b])
        raise_alert(rule, title="A", dedupe_key="a", branch=self.branch_a,
                    farm=self.farm_a)

        self.assertEqual(
            visible_notifications(Notification.objects.all(), self.user_a).count(), 0
        )


class AudienceTests(ScopeTestCase):
    def test_group_targeting_limits_recipients(self):
        rule = self.make_rule()
        rule.notify_groups.set([self.group_a])
        notification = raise_alert(rule, title="A", dedupe_key="a",
                                   branch=self.branch_a, farm=self.farm_a)

        recipients = set(
            notification.recipients.values_list("user__username", flat=True)
        )
        self.assertEqual(recipients, {"ann"})

    def test_out_of_scope_group_members_are_not_recipients(self):
        """Naming a group does not override that group's data scope.

        Group B is told about a Branch A alert. Nobody in it can see Branch A,
        so the alert has no audience and is not written at all — a notification
        nobody could open would only inflate the counts.
        """
        rule = self.make_rule()
        rule.notify_groups.set([self.group_b])
        notification = raise_alert(rule, title="A", dedupe_key="a",
                                   branch=self.branch_a, farm=self.farm_a)

        self.assertIsNone(notification)
        self.assertEqual(Notification.objects.count(), 0)

    def test_preference_opt_out_removes_a_recipient(self):
        from alerthub.models import NotificationPreference

        pref = NotificationPreference.for_user(self.user_a)
        pref.receive_in_app = False
        pref.save()

        rule = self.make_rule()
        rule.notify_groups.set([self.group_a])
        self.assertIsNone(
            raise_alert(rule, title="A", dedupe_key="a", branch=self.branch_a,
                        farm=self.farm_a)
        )

    def test_min_priority_filters_by_urgency_not_alphabetically(self):
        """A user wanting only High and above must not receive Medium.

        Guards the ranking: sorting the priority *strings* puts "low" before
        "medium", which would let Low through a High filter.
        """
        from alerthub.models import NotificationPreference

        pref = NotificationPreference.for_user(self.user_a)
        pref.min_priority = Priority.HIGH
        pref.save()

        rule = self.make_rule(priority=Priority.MEDIUM)
        rule.notify_groups.set([self.group_a])
        self.assertIsNone(
            raise_alert(rule, title="medium", dedupe_key="m",
                        branch=self.branch_a, farm=self.farm_a)
        )

        rule.priority = Priority.CRITICAL
        rule.save()
        self.assertIsNotNone(
            raise_alert(rule, title="critical", dedupe_key="c",
                        branch=self.branch_a, farm=self.farm_a)
        )

    def test_inactive_users_are_never_recipients(self):
        self.user_a.is_active = False
        self.user_a.save()

        rule = self.make_rule()
        rule.notify_groups.set([self.group_a])
        self.assertIsNone(
            raise_alert(rule, title="A", dedupe_key="a", branch=self.branch_a,
                        farm=self.farm_a)
        )


class FanOutMatchesReadTests(ScopeTestCase):
    """Nobody is sent (or pushed) an alert the list would then hide from them."""

    def role_user(self, name, **limits):
        lines = limits.pop("lines", None)
        branches = limits.pop("branches", None)
        group = Group.objects.create(name=name)
        profile = GroupAccessProfile.objects.create(group=group, **limits)
        if lines is not None:
            profile.lines.set(lines)
        if branches is not None:
            profile.branches.set(branches)
        user = User.objects.create_user(name, password="x")
        user.groups.add(group)
        return user

    def told(self, **place):
        notification = raise_alert(self.make_rule(), title="A", dedupe_key="a", **place)
        return set(notification.recipients.values_list("user__username", flat=True))

    def test_branch_limited_role_is_not_told_of_another_branchs_farm(self):
        self.role_user("cal", all_branches=False, branches=[self.branch_a])
        # Some alerts name the farm and no branch (stock and purchase ones).
        self.assertEqual(self.told(farm=self.farm_b), {"bob", "hq"})

    def test_branch_limited_role_is_still_told_of_its_own_farm(self):
        self.role_user("cal", all_branches=False, branches=[self.branch_a])
        self.assertEqual(self.told(farm=self.farm_a), {"ann", "cal", "hq"})

    def test_line_limited_role_is_told_only_of_farms_on_its_lines(self):
        region = self.branch_a.region
        on_it = BroilerLine.objects.create(
            description="L1", region=region, branch=self.branch_a)
        off_it = BroilerLine.objects.create(
            description="L2", region=region, branch=self.branch_a)
        self.role_user("cal", all_lines=False, lines=[on_it])
        self.role_user("dee", all_lines=False, lines=[off_it])
        self.assertEqual(self.told(branch=self.branch_a, farm=self.farm_a),
                         {"ann", "cal", "hq"})


class OfficeBranchTests(ScopeTestCase):
    """An alert that names only an office belongs to that office's branch."""

    def setUp(self):
        from inventory.models import Mapping, Warehouse

        self.office_a = Warehouse.objects.create(name="Akbarpur store")
        self.office_b = Warehouse.objects.create(name="Basti store")
        self.unmapped = Warehouse.objects.create(name="Head office store")
        for office, branch in ((self.office_a, self.branch_a), (self.office_b, self.branch_b)):
            Mapping.objects.create(
                type=Mapping.TYPE_SECTOR_BRANCH, from_id=office.pk, to_id=branch.pk)
        self.rule = self.make_rule()

    def raise_for(self, office):
        return raise_alert(self.rule, title=office.name, dedupe_key=office.name,
                           warehouse=office)

    def seen(self, user):
        return set(Notification.objects.for_user(user).values_list("title", flat=True))

    def test_another_branchs_office_is_neither_sent_nor_shown(self):
        notification = self.raise_for(self.office_b)
        self.assertEqual(
            set(notification.recipients.values_list("user__username", flat=True)),
            {"bob", "hq"})
        self.assertEqual(self.seen(self.user_a), set())
        self.assertEqual(unread_count(self.user_a), 0)

    def test_own_office_and_one_with_no_branch_are_shown(self):
        self.raise_for(self.office_a)
        self.raise_for(self.unmapped)
        self.assertEqual(self.seen(self.user_a), {"Akbarpur store", "Head office store"})

    def test_one_already_sent_is_hidden_too(self):
        notification = self.raise_for(self.office_b)
        NotificationRecipient.objects.create(notification=notification, user=self.user_a)
        self.assertEqual(self.seen(self.user_a), set())
        self.assertEqual(unread_count(self.user_a), 0)

    def test_a_warehouse_somebody_named_is_theirs(self):
        profile = GroupAccessProfile.objects.get(group=self.group_a)
        profile.all_sectors = False
        profile.save()
        profile.sectors.set([self.office_b])
        self.raise_for(self.office_b)
        self.assertEqual(self.seen(self.user_a), {"Basti store"})


    def test_a_rule_for_one_branch_leaves_the_other_branchs_offices_alone(self):
        self.rule.notify_branches.set([self.branch_a])
        self.assertTrue(rule_applies_to(self.rule, warehouse=self.office_a))
        self.assertTrue(rule_applies_to(self.rule, warehouse=self.unmapped))
        self.assertFalse(rule_applies_to(self.rule, warehouse=self.office_b))
        # A purchase line can name the farm and no branch.
        self.assertTrue(rule_applies_to(self.rule, farm=self.farm_a, warehouse=None))
        self.assertFalse(rule_applies_to(self.rule, farm=self.farm_b, warehouse=None))

    def test_a_rule_for_every_branch_takes_every_office(self):
        self.assertTrue(rule_applies_to(self.rule, warehouse=self.office_b))
        self.assertTrue(rule_applies_to(self.rule, farm=self.farm_b))

    def test_a_leave_request_goes_to_the_branch_of_the_employees_office(self):
        from alerthub import detectors
        from alerthub.services import scan
        from hr.models import Employee, EmployeeLeave

        employee = Employee.objects.create(full_name="Rahul Singh", warehouse=self.office_b)
        EmployeeLeave.objects.create(employee=employee, status="Pending",
                                     leave_type="Full Day")
        detectors.autodiscover()
        rule = self.make_rule(rule_key="hr.leave_approval_pending", name="leave",
                              threshold=0, operator=Operator.GTE)
        scan(rule_id=rule.pk)

        self.assertEqual(len(self.seen(self.user_b)), 1)
        self.assertEqual(self.seen(self.user_a), set())


class UnreadCountTests(ScopeTestCase):
    def test_badge_matches_what_the_list_shows(self):
        rule = self.make_rule()
        raise_alert(rule, title="A", dedupe_key="a", branch=self.branch_a,
                    farm=self.farm_a)
        raise_alert(rule, title="B", dedupe_key="b", branch=self.branch_b,
                    farm=self.farm_b)

        self.assertEqual(unread_count(self.user_a), 1)
        self.assertEqual(unread_count(self.user_b), 1)
        self.assertEqual(unread_count(self.user_all), 2)

    def test_mark_read_only_touches_the_calling_user(self):
        from alerthub.engine import mark_read

        rule = self.make_rule()
        notification = raise_alert(rule, title="A", dedupe_key="a",
                                   branch=self.branch_a, farm=self.farm_a)

        mark_read(self.user_a, [notification.pk])

        self.assertEqual(unread_count(self.user_a), 0)
        # The head-office user was also a recipient and is still unread.
        self.assertEqual(unread_count(self.user_all), 1)
