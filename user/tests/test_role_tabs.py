"""The four access pages as tabs: each saves only its own settings.

The danger in splitting one form is that a box the form no longer sends reads as
"off".  And a role that has never been set up has full access, which creating
its access record would silently end.
"""
from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from broiler.models import Branch, Region
from user.access import user_can
from user.models import (GroupAccessProfile, GroupDashboardWidget,
                         GroupMobileAccess, GroupMobileTabPermission,
                         GroupTabPermission)


class TabTestCase(TestCase):
    def setUp(self):
        region = Region.objects.create(description="East")
        self.north = Branch.objects.create(branch_name="North", region=region,
                                           prefix="NTH")
        self.south = Branch.objects.create(branch_name="South", region=region,
                                           prefix="STH")
        self.role = Group.objects.create(name="Branch Manager")
        self.boss = User.objects.create_superuser("boss", "b@x.com", "Str0ngPass!")
        self.client.force_login(self.boss)

    def set_up_role(self, role=None, **fields):
        """A role with Web access saved and a data scope narrowed to North."""
        role = role or self.role
        GroupTabPermission.objects.create(group=role, tab_code="items", can_view=True)
        profile = GroupAccessProfile.objects.create(
            group=role, all_branches=False, **fields)
        profile.branches.set([self.north])
        return profile

    def stored(self):
        profile = GroupAccessProfile.objects.get(group=self.role)
        return {"access_type": profile.access_type, "dashboard": profile.dashboard,
                "all_branches": profile.all_branches,
                "branches": [b.branch_name for b in profile.branches.all()],
                "login_type": profile.login_type,
                "sale_multiple_edit": profile.sale_multiple_edit}

    def post_web(self, **extra):
        return self.client.post(reverse("user_groups"), dict(
            {"group": self.role.id, "name": self.role.name,
             "access_type": "sub_admin", "perm_items_view": "on"}, **extra))

    def post_scope(self, role=None, **fields):
        every = {"all_%s" % f: "on" for f in
                 ("lines", "farms", "sectors", "customer_groups", "supplier_groups")}
        return self.client.post(reverse("role_data_scope"), dict(
            every, group=(role or self.role).id, **fields))

    def post_dashboard(self, role=None, **fields):
        return self.client.post(reverse("dashboard_access_form"),
                                dict({"group": (role or self.role).id}, **fields))


class EachTabSavesItsOwnTests(TabTestCase):
    def test_saving_web_leaves_the_data_scope_and_dashboard_alone(self):
        self.set_up_role(dashboard=False, login_type="otp", sale_multiple_edit=True)
        before = self.stored()
        self.assertEqual(self.post_web().status_code, 302)
        self.assertEqual(self.stored(), before)

    def test_saving_web_still_makes_a_new_roles_record_with_nothing_limited(self):
        self.post_web()
        self.assertEqual(self.stored(), {
            "access_type": "sub_admin", "dashboard": True, "all_branches": True,
            "branches": [], "login_type": "password", "sale_multiple_edit": False})

    def test_role_defaults_change_only_the_data_scope(self):
        self.set_up_role(dashboard=False)
        response = self.post_scope(**{"branches[]": [self.south.id]})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.stored()["branches"], ["South"])
        self.assertFalse(self.stored()["dashboard"])
        self.assertEqual(list(GroupTabPermission.objects.filter(group=self.role)
                              .values_list("tab_code", flat=True)), ["items"])

    def test_the_dashboard_tab_changes_only_the_switch(self):
        self.set_up_role()
        before = self.stored()
        self.post_dashboard(show_dashboard="no")
        self.assertEqual(self.stored(), dict(before, dashboard=False))
        self.post_dashboard(show_dashboard="yes")
        self.assertEqual(self.stored(), before)

    def test_a_dashboard_save_without_the_switch_leaves_it_alone(self):
        self.set_up_role(dashboard=False)
        self.post_dashboard()
        self.assertFalse(self.stored()["dashboard"])

    def test_the_pages_show_what_is_saved(self):
        self.set_up_role(dashboard=False)
        page = self.client.get(reverse("dashboard_access_form"),
                               {"group": self.role.id})
        self.assertFalse(page.context["show_dashboard"])
        page = self.client.get(reverse("role_data_scope"), {"group": self.role.id})
        self.assertContains(page, '<option value="%d" selected>' % self.north.id)


class NeverSetUpRoleTests(TabTestCase):
    """Nothing but the Web tab may make a role's first access record."""

    def setUp(self):
        super().setUp()
        self.member = User.objects.create_user("member", password="pw")
        self.member.groups.add(self.role)

    def assert_still_untouched(self):
        self.assertFalse(GroupAccessProfile.objects.filter(group=self.role).exists())
        self.assertTrue(user_can(self.member, "items", "delete"))

    def test_opening_every_tab_creates_nothing(self):
        for name in ("user_groups", "role_data_scope", "mobile_access_form",
                     "dashboard_access_form"):
            with self.subTest(tab=name):
                response = self.client.get(reverse(name), {"group": self.role.id})
                self.assertEqual(response.status_code, 200)
        self.assert_still_untouched()
        self.assertFalse(GroupMobileAccess.objects.exists())
        self.assertFalse(GroupMobileTabPermission.objects.exists())

    def test_role_defaults_are_refused(self):
        self.post_scope(**{"branches[]": [self.north.id]})
        self.assert_still_untouched()

    def test_switching_the_dashboard_off_is_refused_but_the_cards_save(self):
        self.post_dashboard(show_dashboard="no")
        self.assert_still_untouched()
        self.assertTrue(GroupDashboardWidget.objects.filter(group=self.role).exists())

    def test_leaving_the_dashboard_on_writes_no_record(self):
        self.post_dashboard(show_dashboard="yes")
        self.assert_still_untouched()

    def test_the_page_says_to_set_up_web_access_first(self):
        page = self.client.get(reverse("role_data_scope"), {"group": self.role.id})
        self.assertContains(page, "Save this role on the Web tab first")
        self.assertContains(page, "<fieldset disabled>")


class WhoMayChangeTests(TabTestCase):
    def delegate(self, role_name="Delegates", **tabs):
        delegates = Group.objects.create(name=role_name)
        for tab, actions in tabs.items():
            GroupTabPermission.objects.create(
                group=delegates, tab_code=tab,
                **{"can_%s" % action: True for action in actions})
        GroupAccessProfile.objects.create(group=delegates)
        user = User.objects.create_user("delegate", password="pw")
        user.groups.add(delegates)
        self.client.force_login(user)
        return delegates

    def test_view_of_user_groups_is_not_enough_to_save_role_defaults(self):
        self.set_up_role()
        self.delegate(user_groups=["view"])
        response = self.post_scope(**{"branches[]": [self.south.id]})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.stored()["branches"], ["North"])

    def test_edit_and_update_of_user_groups_save_role_defaults(self):
        self.set_up_role()
        self.delegate(user_groups=["view", "edit", "update"])
        self.post_scope(**{"branches[]": [self.south.id]})
        self.assertEqual(self.stored()["branches"], ["South"])

    def test_nobody_widens_their_own_role(self):
        mine = self.delegate(user_groups=["view", "edit", "update"],
                             dashboard_access=["view", "edit", "update"])
        GroupAccessProfile.objects.filter(group=mine).update(
            all_branches=False, dashboard=False)
        self.post_scope(role=mine, all_branches="on")
        self.post_dashboard(role=mine, show_dashboard="yes")
        profile = GroupAccessProfile.objects.get(group=mine)
        self.assertEqual((profile.all_branches, profile.dashboard), (False, False))

    def test_only_a_superuser_changes_an_admin_role(self):
        self.set_up_role(access_type="admin")
        self.delegate(user_groups=["view", "edit", "update"],
                      dashboard_access=["view", "edit", "update"])
        before = self.stored()
        self.post_scope(**{"branches[]": [self.south.id]})
        self.post_dashboard(show_dashboard="no")
        self.assertEqual(self.stored(), before)

    def test_only_the_tabs_they_may_open_are_shown(self):
        self.delegate(dashboard_access=["view"])
        html = self.client.get(reverse("dashboard_access")).content.decode()
        self.assertIn('data-role-tab="dashboard"', html)
        for hidden in ("web", "mobile", "organisation"):
            with self.subTest(tab=hidden):
                self.assertNotIn('data-role-tab="%s"' % hidden, html)


class TabBarTests(TabTestCase):
    def test_the_chosen_role_travels_from_tab_to_tab(self):
        html = self.client.get(reverse("user_groups"),
                               {"group": self.role.id}).content.decode()
        for name in ("mobile_access_form", "dashboard_access_form", "role_data_scope"):
            with self.subTest(tab=name):
                self.assertIn('href="%s?group=%d"' % (reverse(name), self.role.id), html)

    def test_personal_limits_keeps_the_role_for_the_way_back(self):
        html = self.client.get(reverse("employee_access"),
                               {"group": self.role.id}).content.decode()
        self.assertIn('href="%s?group=%d"' % (reverse("role_data_scope"), self.role.id),
                      html)

    def test_the_old_addresses_still_open_their_tab(self):
        for name, tab in (("user_groups", "web"), ("mobile_access", "mobile"),
                          ("dashboard_access", "dashboard"),
                          ("employee_access", "personal")):
            with self.subTest(page=name):
                html = self.client.get(reverse(name)).content.decode()
                self.assertIn('data-role-tab="%s" class="on"' % tab, html)


class MobileClearTests(TabTestCase):
    def test_clear_removes_the_screen_ticks_as_well_as_the_modules(self):
        other = Group.objects.create(name="Other")
        for role in (self.role, other):
            GroupMobileAccess.objects.create(group=role, module_key="broiler",
                                             enabled=False, position=0)
            GroupMobileTabPermission.objects.create(group=role, tab_code="items")
        self.client.post(reverse("mobile_access_delete", args=[self.role.id]))
        self.assertFalse(GroupMobileAccess.objects.filter(group=self.role).exists())
        self.assertFalse(
            GroupMobileTabPermission.objects.filter(group=self.role).exists())
        self.assertTrue(GroupMobileTabPermission.objects.filter(group=other).exists())
