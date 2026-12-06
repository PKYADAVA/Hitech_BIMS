"""Mobile Access decides the phone on its own.

Once a group has been set up on the Mobile Access page its ticks alone say what its members may do
from the phone, in either direction.  A group that has not been set up still follows the web, and a
person on personal permissions stays held to those as well.
"""
from importlib import import_module

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from user.access import user_can
from user.models import (GroupAccessProfile, GroupMobileAccess, GroupMobileTabPermission,
                         GroupTabPermission, UserProfile, UserTabPermission)
from user.services.mobile_access import ALL_KEYS, MOBILE_ACTIONS
from user.services.phone_mode import phone_mode

PERMISSIONS_URL = "/api/v1/auth/permissions"
SALES = "bird_sale_list"
ENTRIES = "daily_entry_list"


class PhoneIndependentTests(TestCase):
    def setUp(self):
        cache.clear()
        self.member = get_user_model().objects.create_user("pi_member", "p@x.com", "Str0ngPass!")
        self.group = Group.objects.create(name="Phone Staff")
        self.member.groups.add(self.group)
        # The web gives Daily Entry (view, add, edit) and says nothing of Bird Sale.
        GroupTabPermission.objects.create(group=self.group, tab_code=ENTRIES,
                                          can_view=True, can_add=True, can_edit=True)
        GroupTabPermission.objects.create(group=self.group, tab_code="items", can_view=True)

    def phone(self, **ticks):
        """Set the group up on the Mobile Access page with these screen rows."""
        for tab, actions in ticks.items():
            GroupMobileTabPermission.objects.update_or_create(
                group=self.group, tab_code=tab,
                defaults={"can_%s" % a: a in actions for a in MOBILE_ACTIONS if a != "upload"})
        cache.clear()

    def me(self):
        return get_user_model().objects.get(pk=self.member.pk)

    def can(self, tab, action):
        with phone_mode():
            return user_can(self.me(), tab, action)

    def payload(self):
        client = APIClient()
        client.force_authenticate(self.me())
        return client.get(PERMISSIONS_URL).json()["data"]

    # ---- the phone decides alone ---------------------------------------------

    def test_a_screen_can_be_given_to_the_phone_without_the_web(self):
        self.phone(**{SALES: ("view", "add")})
        self.assertTrue(self.can(SALES, "view"))
        self.assertTrue(self.can(SALES, "add"))
        self.assertFalse(user_can(self.me(), SALES, "add"))       # the website is as it was

    def test_a_screen_the_web_gives_can_be_kept_off_the_phone(self):
        self.phone(**{ENTRIES: ("view",)})
        self.assertTrue(self.can(ENTRIES, "view"))
        self.assertFalse(self.can(ENTRIES, "add"))
        self.assertFalse(self.can(ENTRIES, "edit"))
        self.assertTrue(user_can(self.me(), ENTRIES, "add"))

    def test_save_and_update_follow_the_phones_add_and_edit(self):
        GroupTabPermission.objects.filter(group=self.group, tab_code=ENTRIES).update(
            can_save=False, can_update=False)
        self.phone(**{ENTRIES: ("view", "add", "edit")})
        self.assertTrue(self.can(ENTRIES, "save"))
        self.assertTrue(self.can(ENTRIES, "update"))

    def test_the_permissions_answer_shows_a_phone_only_screen(self):
        self.phone(**{SALES: ("view", "add"), ENTRIES: ("view",)})
        data = self.payload()
        self.assertIn(SALES, data["tabs"])
        self.assertTrue(data["tab_actions"][SALES]["add"])
        self.assertFalse(data["tab_actions"][SALES]["edit"])
        self.assertFalse(data["tab_actions"][ENTRIES]["add"])
        self.assertIn("broiler", data["nav_groups"])
        self.assertTrue(data["module_actions"]["broiler"]["add"])

    def test_the_module_actions_follow_the_phone_screens_not_the_web(self):
        self.phone(**{ENTRIES: ("view",)})
        data = self.payload()
        self.assertFalse(data["module_actions"]["broiler"]["add"])
        self.assertFalse(data["module_actions"]["broiler"]["edit"])

    def test_a_module_switched_off_closes_its_screens_even_with_the_web(self):
        self.phone(**{ENTRIES: ("view", "add")})
        for index, key in enumerate(ALL_KEYS):
            GroupMobileAccess.objects.create(group=self.group, module_key=key,
                                             enabled=key != "broiler", position=index)
        cache.clear()
        self.assertFalse(self.can(ENTRIES, "view"))
        self.assertNotIn("broiler", self.payload()["nav_groups"])

    # ---- what does not change ------------------------------------------------

    def test_a_group_not_set_up_follows_the_web(self):
        self.assertTrue(self.can(ENTRIES, "add"))
        self.assertFalse(self.can(SALES, "view"))
        data = self.payload()
        self.assertTrue(data["tab_actions"][ENTRIES]["add"])
        self.assertNotIn(SALES, data["tabs"])

    def test_a_screen_added_since_the_last_save_follows_the_web(self):
        self.phone(**{SALES: ("view",)})
        self.assertTrue(self.can(ENTRIES, "add"))        # no row for it, so the web answers

    def test_an_action_the_page_does_not_govern_stays_with_the_web(self):
        GroupTabPermission.objects.filter(group=self.group, tab_code=ENTRIES).update(can_print=True)
        self.phone(**{ENTRIES: ("view",)})
        self.assertTrue(self.can(ENTRIES, "print"))

    def test_a_screen_the_phone_has_no_row_for_stays_with_the_web(self):
        self.phone(**{SALES: ("view",)})
        self.assertEqual(self.can("items", "view"), user_can(self.me(), "items", "view"))

    def test_a_superuser_is_unaffected(self):
        boss = get_user_model().objects.create_superuser("pi_boss", "b@x.com", "Str0ngPass!")
        boss.groups.add(self.group)
        self.phone(**{ENTRIES: ()})
        with phone_mode():
            self.assertTrue(user_can(boss, ENTRIES, "delete"))

    def test_somebody_on_personal_permissions_is_still_held_to_them(self):
        UserProfile.objects.create(user=self.member, individual_permissions=True)
        UserTabPermission.objects.create(user=self.member, tab_code=SALES, can_view=True)
        self.phone(**{SALES: ("view", "add")})
        self.assertTrue(self.can(SALES, "view"))
        self.assertFalse(self.can(SALES, "add"))         # their own list has no Add
        self.assertNotIn(ENTRIES, self.payload()["tabs"])

    # ---- the API ---------------------------------------------------------------

    def test_the_phone_api_follows_mobile_access_and_the_website_follows_the_web(self):
        self.phone(**{SALES: ("view", "add")})
        token = APIClient()
        token.force_authenticate(self.me())
        self.assertEqual(token.get("/api/v1/broiler/bird-sales/").status_code, 200)

        # The same person on a web page (a session cookie, no token) is the website.
        self.client.force_login(self.me())
        self.assertEqual(self.client.get("/api/v1/broiler/bird-sales/").status_code, 403)

    def test_the_phone_api_refuses_what_the_phone_has_not_given(self):
        self.phone(**{ENTRIES: ("view",)})
        token = APIClient()
        token.force_authenticate(self.me())
        self.assertEqual(token.get("/api/v1/broiler/daily-entries/").status_code, 200)
        self.assertEqual(token.post("/api/v1/broiler/daily-entries/", {}, format="json").status_code, 403)


class FreezeTheOldRuleTests(TestCase):
    """The migration writes each group out as what it could already do from the phone."""

    def setUp(self):
        cache.clear()
        self.freeze = import_module("user.migrations.0026_phone_access_independent").freeze

    def run_freeze(self):
        self.freeze(apps, None)
        cache.clear()

    def screens(self, group):
        return {r.tab_code: r for r in GroupMobileTabPermission.objects.filter(group=group)}

    def test_it_writes_what_the_web_and_the_phone_both_gave(self):
        group = Group.objects.create(name="Frozen")
        GroupTabPermission.objects.create(group=group, tab_code=ENTRIES, can_view=True,
                                          can_add=True, can_edit=True)
        GroupMobileTabPermission.objects.create(group=group, tab_code=ENTRIES, can_view=True,
                                                can_add=True, can_edit=False)
        GroupMobileTabPermission.objects.create(group=group, tab_code=SALES, can_view=True,
                                                can_add=True)           # the phone says yes, the web nothing
        self.run_freeze()
        rows = self.screens(group)
        self.assertTrue(rows[ENTRIES].can_add)
        self.assertFalse(rows[ENTRIES].can_edit)                     # the phone said no
        self.assertFalse(rows[SALES].can_view)                       # the web said no: it was never reachable
        self.assertFalse(rows[SALES].can_add)

    def test_a_group_with_web_permissions_and_no_phone_rows_is_written_from_the_web(self):
        group = Group.objects.create(name="WebOnly")
        GroupTabPermission.objects.create(group=group, tab_code=ENTRIES, can_view=True, can_add=True)
        self.run_freeze()
        rows = self.screens(group)
        self.assertTrue(rows[ENTRIES].can_view)
        self.assertTrue(rows[ENTRIES].can_add)
        self.assertFalse(rows[ENTRIES].can_delete)
        self.assertFalse(rows[SALES].can_view)
        modules = {m.module_key: m.enabled for m in GroupMobileAccess.objects.filter(group=group)}
        self.assertTrue(modules["broiler"])
        self.assertFalse(modules["hatchery"])                        # the web gave it nothing there

    def test_a_save_unticked_on_the_web_took_add_from_the_phone_already(self):
        group = Group.objects.create(name="NoSave")
        GroupTabPermission.objects.create(group=group, tab_code=ENTRIES, can_view=True,
                                          can_add=True, can_save=False)
        self.run_freeze()
        self.assertFalse(self.screens(group)[ENTRIES].can_add)

    def test_a_module_switched_off_stays_off_and_keeps_its_place(self):
        group = Group.objects.create(name="Switched")
        GroupTabPermission.objects.create(group=group, tab_code=ENTRIES, can_view=True)
        GroupMobileAccess.objects.create(group=group, module_key="broiler", enabled=False, position=7)
        self.run_freeze()
        row = GroupMobileAccess.objects.get(group=group, module_key="broiler")
        self.assertFalse(row.enabled)
        self.assertEqual(row.position, 7)

    def test_a_group_with_nothing_set_up_is_left_alone(self):
        group = Group.objects.create(name="Untouched")
        self.run_freeze()
        self.assertFalse(GroupMobileAccess.objects.filter(group=group).exists())
        self.assertFalse(GroupMobileTabPermission.objects.filter(group=group).exists())

    def test_an_admin_role_is_left_alone(self):
        group = Group.objects.create(name="Admins")
        GroupAccessProfile.objects.create(group=group, access_type="admin")
        self.run_freeze()
        self.assertFalse(GroupMobileTabPermission.objects.filter(group=group).exists())

    def test_nobody_gains_or_loses_a_thing_on_the_day(self):
        """Every member, every screen, every action: the same answer before and after."""
        from user.services.mobile_access import governed_tabs, mobile_can

        group = Group.objects.create(name="Compare")
        member = get_user_model().objects.create_user("pi_cmp", "c@x.com", "Str0ngPass!")
        member.groups.add(group)
        GroupTabPermission.objects.create(group=group, tab_code=ENTRIES, can_view=True,
                                          can_add=True, can_edit=True, can_delete=True)
        GroupTabPermission.objects.create(group=group, tab_code=SALES, can_view=True, can_add=True)
        GroupMobileTabPermission.objects.create(group=group, tab_code=ENTRIES, can_view=True,
                                                can_add=True, can_delete=True)
        GroupMobileTabPermission.objects.create(group=group, tab_code="egg_purchase_list",
                                                can_view=True, can_add=True)

        def answers():
            user = get_user_model().objects.get(pk=member.pk)
            out = {}
            for tab in sorted(governed_tabs()):
                for action in MOBILE_ACTIONS:
                    # The old rule, spelled out: the web right and then the phone's own.
                    out[(tab, action)] = bool(user_can(user, tab, action) and mobile_can(user, tab, action))
            return out

        before = answers()
        self.run_freeze()
        with phone_mode():
            user = get_user_model().objects.get(pk=member.pk)
            after = {(tab, action): bool(user_can(user, tab, action))
                     for tab in sorted(governed_tabs()) for action in MOBILE_ACTIONS}
        differ = {k: (before[k], after[k]) for k in before if before[k] != after[k]}
        self.assertEqual(differ, {})
