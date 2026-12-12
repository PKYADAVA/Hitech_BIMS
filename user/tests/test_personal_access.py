"""Per-person Phone app and Dashboard access: own setup replaces the groups'
while its switch is on, and never touches anyone else."""
from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from user.models import (GroupDashboardWidget, GroupMobileAccess, GroupMobileTabPermission,
                         UserDashboardWidget, UserMobileAccess, UserMobileTabPermission,
                         UserProfile)
from user.services import mobile_access
from user.services.dashboard_widgets import all_panels, widget_preferences


def first_screen():
    for key, _title, screens in mobile_access.screens_by_module():
        for screen in screens:
            if "add" in screen["actions"]:
                return key, screen
    raise AssertionError("no phone screen with Add")


class PhoneAccessTests(TestCase):
    def setUp(self):
        self.boss = User.objects.create_superuser("boss", password="pw")
        self.client.force_login(self.boss)
        self.module, self.screen = first_screen()
        self.tab = self.screen["tab"]
        self.group = Group.objects.create(name="Supervisor")
        self.person = User.objects.create_user("person", password="pw")
        self.person.groups.add(self.group)
        self.mate = User.objects.create_user("mate", password="pw")
        self.mate.groups.add(self.group)
        self.url = lambda u: reverse("user_phone_permissions", args=[u.pk])

    def form(self, **extra):
        data = {"individual_mobile": "on", f"on_{self.module}": "on", f"pos_{self.module}": "0",
                f"p_{self.tab}_view": "on", f"p_{self.tab}_add": "on"}
        data.update(extra)
        return data

    def test_page_opens_and_lists_every_phone_screen(self):
        response = self.client.get(self.url(self.person))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'name="p_{self.tab}_view"')
        self.assertEqual(response.context["individual"], False)

    def test_save_writes_a_row_for_every_screen_and_every_module(self):
        self.client.post(self.url(self.person), self.form())
        total = sum(len(s) for _k, _t, s in mobile_access.screens_by_module())
        self.assertEqual(UserMobileTabPermission.objects.filter(user=self.person).count(), total)
        self.assertEqual(UserMobileAccess.objects.filter(user=self.person).count(),
                         len(mobile_access.all_modules()))
        row = UserMobileTabPermission.objects.get(user=self.person, tab_code=self.tab)
        self.assertTrue(row.can_view and row.can_add and not row.can_edit)
        self.assertTrue(UserProfile.objects.get(user=self.person).individual_mobile)

    def test_own_setup_replaces_the_groups_while_switched_on(self):
        GroupMobileTabPermission.objects.create(
            group=self.group, tab_code=self.tab, can_view=True, can_add=True,
            can_edit=True, can_delete=True)
        GroupMobileAccess.objects.create(group=self.group, module_key=self.module,
                                         enabled=True, position=0)
        self.assertTrue(mobile_access.screen_perms(self.person)[self.tab]["edit"])
        # Their own setup: view only.
        self.client.post(self.url(self.person), self.form(**{f"p_{self.tab}_add": ""}))
        perms = mobile_access.screen_perms(self.person)[self.tab]
        self.assertTrue(perms["view"])
        self.assertFalse(perms["edit"])
        # The group-mate is unchanged.
        self.assertTrue(mobile_access.screen_perms(self.mate)[self.tab]["edit"])

    def test_switch_off_hands_the_phone_back_to_the_groups(self):
        GroupMobileTabPermission.objects.create(
            group=self.group, tab_code=self.tab, can_view=True, can_edit=True)
        data = self.form()
        data.pop("individual_mobile")
        self.client.post(self.url(self.person), data)
        self.assertTrue(UserMobileTabPermission.objects.filter(user=self.person).exists())
        self.assertFalse(mobile_access.own_phone_setup(self.person))
        self.assertTrue(mobile_access.screen_perms(self.person)[self.tab]["edit"])

    def test_nothing_ticked_is_a_real_answer_not_never_set_up(self):
        self.client.post(self.url(self.person), {"individual_mobile": "on"})
        self.assertTrue(mobile_access.own_phone_setup(self.person))
        perms = mobile_access.screen_perms(self.person)
        self.assertTrue(perms)
        self.assertFalse(any(any(v.values()) for v in perms.values()))

    def test_also_apply_gives_the_same_setup_to_others(self):
        self.client.post(self.url(self.person), self.form(also=[self.mate.pk]))
        for who in (self.person, self.mate):
            self.assertTrue(mobile_access.own_phone_setup(who), who.username)
            self.assertTrue(UserMobileTabPermission.objects.get(user=who, tab_code=self.tab).can_add)

    def test_start_from_a_group_fills_without_saving(self):
        GroupMobileTabPermission.objects.create(
            group=self.group, tab_code=self.tab, can_view=True, can_delete=True)
        response = self.client.get(self.url(self.person), {"copy_from": "group:%d" % self.group.pk})
        self.assertEqual(response.context["copied_from"], "group Supervisor")
        self.assertFalse(UserMobileTabPermission.objects.filter(user=self.person).exists())
        self.assertContains(response, f'name="p_{self.tab}_delete"')

    def test_start_from_a_person_uses_what_they_have(self):
        UserProfile.objects.update_or_create(user=self.mate, defaults={"individual_mobile": True})
        self.client.post(self.url(self.mate), self.form(**{f"p_{self.tab}_add": ""}))
        response = self.client.get(self.url(self.person), {"copy_from": "user:%d" % self.mate.pk})
        self.assertEqual(response.context["copied_from"], "mate")
        self.assertFalse(UserMobileTabPermission.objects.filter(user=self.person).exists())

    def test_bad_sources_are_ignored(self):
        for spec in ("user:999999", "group:abc", "junk", "user:%d" % self.person.pk):
            response = self.client.get(self.url(self.person), {"copy_from": spec})
            self.assertEqual(response.status_code, 200)
            self.assertIsNone(response.context["copied_from"])

    def test_needs_the_right_to_edit_user_groups(self):
        plain = User.objects.create_user("plain", password="pw")
        self.client.force_login(plain)
        self.assertEqual(self.client.get(self.url(self.person)).status_code, 403)
        self.assertEqual(self.client.post(self.url(self.person), self.form()).status_code, 403)
        self.assertFalse(UserMobileTabPermission.objects.exists())

    def test_group_form_still_saves_through_the_shared_reader(self):
        self.client.post(reverse("mobile_access_form"), {
            "group": self.group.pk, f"on_{self.module}": "on", f"pos_{self.module}": "2",
            f"p_{self.tab}_view": "on"})
        row = GroupMobileTabPermission.objects.get(group=self.group, tab_code=self.tab)
        self.assertTrue(row.can_view)
        self.assertFalse(row.can_add)
        self.assertEqual(GroupMobileAccess.objects.get(group=self.group, module_key=self.module).position, 2)


class DashboardAccessTests(TestCase):
    def setUp(self):
        self.boss = User.objects.create_superuser("boss", password="pw")
        self.client.force_login(self.boss)
        self.panels = list(all_panels())
        self.key = self.panels[0][0]
        self.other_key = self.panels[1][0]
        self.group = Group.objects.create(name="Supervisor")
        self.person = User.objects.create_user("person", password="pw")
        self.person.groups.add(self.group)
        self.mate = User.objects.create_user("mate", password="pw")
        self.mate.groups.add(self.group)
        GroupDashboardWidget.objects.bulk_create([
            GroupDashboardWidget(group=self.group, widget_key=k, enabled=True, position=i)
            for i, (k, *_r) in enumerate(self.panels)])
        self.url = lambda u: reverse("user_dashboard_permissions", args=[u.pk])

    def test_page_opens(self):
        response = self.client.get(self.url(self.person))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'name="on_{self.key}"')

    def test_own_cards_replace_the_groups_while_on(self):
        self.client.post(self.url(self.person), {
            "individual_dashboard": "on", f"on_{self.key}": "on", f"pos_{self.key}": "0"})
        self.assertEqual(widget_preferences(self.person), {self.key: 0})
        self.assertEqual(len(widget_preferences(self.mate)), len(self.panels))

    def test_off_hands_the_dashboard_back_to_the_groups(self):
        self.client.post(self.url(self.person), {f"on_{self.key}": "on"})
        self.assertTrue(UserDashboardWidget.objects.filter(user=self.person).exists())
        self.assertEqual(len(widget_preferences(self.person)), len(self.panels))

    def test_starting_point_is_what_they_see_today(self):
        response = self.client.get(self.url(self.person))
        self.assertTrue(all(w["enabled"] for w in response.context["widgets"]))

    def test_also_apply_and_copy(self):
        self.client.post(self.url(self.person), {
            "individual_dashboard": "on", f"on_{self.other_key}": "on",
            f"pos_{self.other_key}": "3", "also": [self.mate.pk]})
        self.assertEqual(widget_preferences(self.mate), {self.other_key: 3})
        response = self.client.get(self.url(self.boss), {"copy_from": "user:%d" % self.mate.pk})
        shown = {w["key"] for w in response.context["widgets"] if w["enabled"]}
        self.assertEqual(shown, {self.other_key})
        self.assertEqual(response.context["copied_from"], "mate")
        self.assertFalse(UserDashboardWidget.objects.filter(user=self.boss).exists())

    def test_copy_from_a_group(self):
        response = self.client.get(self.url(self.person), {"copy_from": "group:%d" % self.group.pk})
        self.assertEqual(response.context["copied_from"], "group Supervisor")

    def test_guard(self):
        plain = User.objects.create_user("plain", password="pw")
        self.client.force_login(plain)
        self.assertEqual(self.client.post(self.url(self.person), {}).status_code, 403)
        self.assertFalse(UserDashboardWidget.objects.exists())

    def test_signed_out_is_sent_to_login(self):
        self.client.logout()
        for name in ("user_phone_permissions", "user_dashboard_permissions"):
            response = self.client.get(reverse(name, args=[self.person.pk]))
            self.assertEqual(response.status_code, 302, name)
            self.assertIn("/login/", response.url)
