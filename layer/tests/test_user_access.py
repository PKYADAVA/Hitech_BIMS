"""A person's own Layer settings: screen ticks, approval rights and farm limits.

The rules that must hold: each part is switched on by itself and then replaces what the groups give for that
part; nothing outside Layer moves; settings saved with nothing ticked give nothing rather than falling back;
and someone on personal permissions for the whole ERP is still answered by that one list.
"""
from datetime import date

from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from layer import workflow
from layer.models import (DAILY_RECORD, LayerDailyRecord, LayerFarmAccess, LayerShedAccess, LayerUserAccess,
                          LayerUserScreenPermission, LayerUserWorkflowPermission, LayerWorkflowPermission)
from layer.scoping import access_for, scope
from layer.services import user_access
from layer.tests.factories import housed_world, make_world, plain_user, superuser
from user import access
from user.models import GroupTabPermission, UserProfile, UserTabPermission

DAILY, FEED = "layer_daily_record_list", "layer_feed_consumption_list"
OTHER = "branch"                                    # a screen of another module


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.group = Group.objects.create(name="Shed staff")
        self.tick(DAILY, "view", "add")
        self.tick(OTHER, "view", "edit")
        self.user = plain_user("ravi", [self.group])

    def tick(self, tab, *actions, group=None):
        GroupTabPermission.objects.update_or_create(
            group=group or self.group, tab_code=tab, defaults={f"can_{a}": True for a in actions})

    def own(self, user=None, **parts):
        row, _ = LayerUserAccess.objects.get_or_create(user=user or self.user)
        for name, value in parts.items():
            setattr(row, name, value)
        row.save()
        return row

    def own_tick(self, tab, *actions, user=None):
        LayerUserScreenPermission.objects.update_or_create(
            user=user or self.user, tab_code=tab, defaults={f"can_{a}": True for a in actions})

    def may(self, tab, action="view"):
        return access.user_can(self.user, tab, action)


class ScreenTickTests(Base):
    def test_without_settings_of_their_own_the_groups_answer(self):
        self.own_tick(FEED, "view")                    # ticks saved but not switched on count for nothing
        self.assertTrue(self.may(DAILY, "add"))
        self.assertFalse(self.may(FEED))

    def test_their_own_ticks_replace_the_groups_for_layer(self):
        self.own(own_screens=True)
        self.own_tick(FEED, "view", "add")
        self.assertEqual((self.may(DAILY), self.may(DAILY, "add"), self.may(FEED), self.may(FEED, "add"),
                          self.may(FEED, "delete")), (False, False, True, True, False))

    def test_nothing_outside_layer_moves(self):
        before = access.allowed_view_tabs(self.user) - user_access.layer_codes()
        self.own(own_screens=True)
        self.own_tick(FEED, "view")
        self.assertEqual(access.allowed_view_tabs(self.user) - user_access.layer_codes(), before)
        self.assertTrue(self.may(OTHER, "edit"))
        self.assertFalse(self.may(OTHER, "delete"))

    def test_nothing_ticked_means_no_layer_screen(self):
        self.own(own_screens=True)
        self.assertEqual(access.allowed_view_tabs(self.user) & user_access.layer_codes(), set())
        for action in access.ACTIONS:
            self.assertFalse(self.may(DAILY, action), action)

    def test_someone_who_could_open_everything_is_limited_in_layer_alone(self):
        loose = Group.objects.create(name="Never configured")
        self.user = plain_user("open", [loose])
        self.assertTrue(self.may(DAILY, "delete"))
        self.own(own_screens=True)
        self.own_tick(FEED, "view")
        self.assertFalse(self.may(DAILY))
        self.assertTrue(self.may(FEED))
        self.assertTrue(self.may(OTHER, "delete"))
        self.assertIn("items", access.allowed_view_tabs(self.user))        # a screen of another module

    def test_a_tick_carries_what_goes_with_it(self):
        self.own(own_screens=True)
        self.own_tick(DAILY, "add")
        held = {a for a in access.ACTIONS if self.may(DAILY, a)}
        self.assertEqual(held, {"view", "add", "save", "upload"} & set(access.ACTIONS))
        self.own_tick(FEED, "edit")
        held = {a for a in access.ACTIONS if self.may(FEED, a)}
        self.assertEqual(held, {"view", "edit", "update", "upload"} & set(access.ACTIONS))

    def test_every_matrix_column_has_an_answer_for_a_layer_screen(self):
        """A column added to the ERP's matrix later must be thought about here, not silently refused."""
        carried = {name for names in user_access.CARRIES.values() for name in names}
        unused = {"favorite", "whatsapp", "sms"}       # no Layer screen offers these
        self.assertEqual(set(access.ACTIONS) - set(LayerUserScreenPermission.COLUMNS) - carried - unused, set())
        for column in getattr(access, "SEND_COLUMNS", {}).values():
            self.assertEqual(set(column["screens"]) & user_access.layer_codes(), set())

    def test_personal_permissions_for_the_whole_erp_still_answer(self):
        self.own(own_screens=True)
        self.own_tick(DAILY, "view", "add", "delete")
        UserProfile.objects.update_or_create(user=self.user, defaults={"individual_permissions": True})
        UserTabPermission.objects.create(user=self.user, tab_code=FEED, can_view=True)
        self.assertEqual((self.may(DAILY), self.may(FEED), self.may(OTHER)), (False, True, False))
        self.assertEqual(access.allowed_view_tabs(self.user), {FEED})

    def test_an_administrator_is_never_limited(self):
        boss = superuser("owner")
        self.own(user=boss, own_screens=True)
        self.assertTrue(access.user_can(boss, DAILY, "delete"))
        self.assertIn(DAILY, access.allowed_view_tabs(boss))


class ScreenTickAtTheDoorTests(Base):
    """The same ticks, as the website and the phone meet them."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def opens(self, name):
        reply = self.client.get(reverse(name))
        return reply.status_code == 200

    def test_pages_follow_their_own_ticks(self):
        self.assertTrue(self.opens(DAILY))
        self.assertFalse(self.opens(FEED))
        self.own(own_screens=True)
        self.own_tick(FEED, "view")
        cache.clear()
        self.assertFalse(self.opens(DAILY))
        self.assertTrue(self.opens(FEED))
        self.assertFalse(self.opens("layer_feed_consumption_add"))

    def test_the_phone_api_follows_them_too(self):
        url = lambda key: f"/api/v1/layer/docs/{key}/"
        self.assertEqual(self.client.get(url("daily_record")).status_code, 200)
        self.assertEqual(self.client.get(url("feed_consumption")).status_code, 403)
        self.own(own_screens=True)
        self.own_tick(FEED, "view")
        cache.clear()
        self.assertEqual(self.client.get(url("daily_record")).status_code, 403)
        self.assertEqual(self.client.get(url("feed_consumption")).status_code, 200)

    def test_the_phones_module_buttons_follow_them(self):
        flags = lambda: self.client.get("/api/v1/auth/permissions").json()["data"]["module_actions"]["layer"]
        self.assertEqual((flags()["add"], flags()["delete"]), (True, False))
        self.own(own_screens=True)
        self.own_tick(FEED, "view", "delete")
        cache.clear()
        self.assertEqual((flags()["add"], flags()["delete"]), (False, True))


class ApprovalTests(Base):
    def grant(self, model, who, **rights):
        model.objects.create(doc_type=DAILY_RECORD, **who, **{f"can_{a}": True for a in rights.get("actions", ())})

    def held(self):
        return {a for a in LayerWorkflowPermission.ACTIONS if workflow.can(self.user, DAILY_RECORD, a)}

    def test_their_own_approval_rights_replace_the_groups(self):
        self.grant(LayerWorkflowPermission, {"group": self.group}, actions=("submit", "post", "edit"))
        self.grant(LayerUserWorkflowPermission, {"user": self.user}, actions=("submit", "verify"))
        self.assertEqual(self.held(), {"submit", "post", "edit"})       # not switched on yet
        self.own(own_approvals=True)
        self.assertEqual(self.held(), {"submit", "verify"})

    def test_none_ticked_means_none(self):
        self.grant(LayerWorkflowPermission, {"group": self.group}, actions=("submit", "post"))
        self.own(own_approvals=True)
        self.assertEqual(self.held(), set())

    def test_each_part_is_switched_by_itself(self):
        self.grant(LayerWorkflowPermission, {"group": self.group}, actions=("post",))
        self.own(own_screens=True, own_places=True)
        self.assertEqual(self.held(), {"post"})
        self.assertTrue(self.may(OTHER, "edit"))


class PlaceTests(Base):
    def setUp(self):
        super().setUp()
        self.w = housed_world()
        self.other = make_world()
        LayerFarmAccess.objects.create(group=self.group).farms.set([self.w["farm"]])
        LayerDailyRecord.objects.create(date=date(2026, 3, 10), flock=self.w["flock"], shed=self.w["shed_a"])

    def reach(self):
        found = access_for(self.user)
        return None if found is None else (found.farms, found.sheds)

    def test_their_own_lists_replace_the_groups(self):
        self.assertEqual(self.reach()[0], {self.w["farm"].pk})
        row = self.own(own_places=True, limit_farms=True)
        row.farms.set([self.other["farm"]])
        self.assertEqual(self.reach(), ({self.other["farm"].pk},
                                        {self.other["shed_a"].pk, self.other["shed_b"].pk}))
        self.assertFalse(scope(self.user, LayerDailyRecord.objects.all()).exists())

    def test_their_own_sheds_narrow_further(self):
        row = self.own(own_places=True, limit_sheds=True)
        row.sheds.set([self.w["shed_b"]])
        self.assertEqual(self.reach(), ({self.w["farm"].pk}, {self.w["shed_b"].pk}))

    def test_lists_narrow_one_another_as_a_groups_do(self):
        row = self.own(own_places=True, limit_units=True, limit_farms=True)
        row.units.set([self.w["branch"]])
        row.farms.set([self.other["farm"]])             # outside the unit: gives nothing
        self.assertEqual(self.reach(), (set(), set()))

    def test_a_limited_level_with_nothing_listed_permits_nothing(self):
        self.own(own_places=True, limit_farms=True)
        self.assertEqual(self.reach(), (set(), set()))

    def test_own_settings_that_limit_nothing_lift_the_groups_limit(self):
        self.own(own_places=True)
        self.assertIsNone(self.reach())

    def test_switched_off_the_groups_limit_again(self):
        row = self.own(own_places=True, limit_farms=True)
        row.farms.set([self.other["farm"]])
        self.own(own_places=False)
        self.assertEqual(self.reach()[0], {self.w["farm"].pk})

    def test_a_group_shed_list_does_not_survive_into_their_own(self):
        LayerShedAccess.objects.create(group=self.group).sheds.set([self.w["shed_a"]])
        row = self.own(own_places=True, limit_farms=True)
        row.farms.set([self.w["farm"]])
        self.assertEqual(self.reach()[1], {self.w["shed_a"].pk, self.w["shed_b"].pk})
