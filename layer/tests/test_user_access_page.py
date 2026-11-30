"""Layer's User Permissions tab: what it shows, what saving writes, and who may save what."""
from django.contrib.auth.models import Group
from django.contrib.messages import get_messages
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from layer import workflow
from layer.models import (DAILY_RECORD, LayerBranchAccess, LayerFarmAccess, LayerShedAccess, LayerUserAccess,
                          LayerUserScreenPermission, LayerUserWorkflowPermission, LayerWorkflowPermission)
from layer.scoping import access_for
from layer.tests.factories import make_branch, make_world, plain_user, superuser
from user import access
from user.models import GroupAccessProfile, GroupTabPermission, UserProfile, UserTabPermission

PAGE, SAVE = "layer_workflow_settings", "layer_user_access_update"
DAILY, FEED = "layer_daily_record_list", "layer_feed_consumption_list"
OTHER = "items"                                     # a screen of another module


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.w = make_world()
        self.admin = superuser("owner")
        self.client.force_login(self.admin)
        self.group = Group.objects.create(name="Shed staff")
        self.tick(DAILY, "view", "add")
        self.tick(OTHER, "view", "edit")
        self.user = plain_user("ravi", [self.group])

    def tick(self, tab, *actions, group=None):
        GroupTabPermission.objects.update_or_create(
            group=group or self.group, tab_code=tab, defaults={f"can_{a}": True for a in actions})

    def page(self, user=None, query=None):
        query = query if query is not None else f"?tab=users&user={(user or self.user).pk}"
        reply = self.client.get(reverse(PAGE) + query)
        self.assertEqual(reply.status_code, 200)
        return reply

    def save(self, user=None, **fields):
        reply = self.client.post(reverse(SAVE), {"user": (user or self.user).pk, **fields}, follow=True)
        cache.clear()
        return reply

    @staticmethod
    def said(reply):
        return " | ".join(str(m) for m in get_messages(reply.wsgi_request))

    @staticmethod
    def screens(**ticks):
        body = {"screens_mode": "own", "screens_ticks": "1"}
        for tab, actions in ticks.items():
            body.update({f"tab_{tab}_{a}": "on" for a in actions})
        return body

    def editor(self, name="manager", groups_right=True, edit=True, **extra):
        group = Group.objects.create(name=f"{name} role")
        GroupTabPermission.objects.create(group=group, tab_code=PAGE, can_view=True, can_edit=edit)
        if groups_right:
            GroupTabPermission.objects.create(group=group, tab_code="user_groups", can_view=True, can_edit=True)
        made = plain_user(name, [group])
        self.client.force_login(made)
        cache.clear()
        return made

    def row_of(self, reply, tab):
        return next(r for s in reply.context["sections"] for r in s["rows"] if r["code"] == tab)

    def shown(self, reply, tab):
        return {c["action"] for c in self.row_of(reply, tab)["cells"] if c["on"]}


class ShownTests(Base):
    def test_the_user_tab_opens_first_and_an_address_naming_a_group_still_shows_the_group(self):
        self.assertEqual(self.page(query="").context["current"], "users")
        self.assertEqual(self.page(query=f"?group={self.group.pk}").context["current"], "access")
        self.assertEqual(self.page(query="?tab=access").context["current"], "access")

    def test_before_anything_is_saved_every_part_shows_what_the_groups_give(self):
        reply = self.page()
        self.assertEqual(reply.context["modes"], {"screens": "groups", "approvals": "groups", "places": "groups"})
        self.assertEqual((self.shown(reply, DAILY), self.shown(reply, FEED)), ({"view", "add"}, set()))
        self.assertTrue(reply.context["screens_off"] and reply.context["wf_off"] and reply.context["org_off"])
        self.assertContains(reply, f'action="{reverse(SAVE)}"')

    def test_someone_whose_groups_have_nothing_saved_is_shown_as_able_to_open_everything(self):
        loose = plain_user("open", [Group.objects.create(name="Never configured")])
        reply = self.page(loose)
        self.assertTrue(reply.context["groups_open"])
        self.assertEqual(self.shown(reply, DAILY), {"view", "add", "edit", "delete", "print"})

    def test_the_group_tab_says_who_has_their_own_settings(self):
        self.save(**self.screens(**{FEED: ["view"]}))
        reply = self.page(query=f"?tab=access&group={self.group.pk}")
        self.assertContains(reply, "1 member of this group has their own Layer settings")


class SaveTests(Base):
    def test_their_own_screen_ticks_are_saved_and_take_effect_in_layer_alone(self):
        before = list(GroupTabPermission.objects.values_list("tab_code", "can_view", "can_add").order_by("tab_code"))
        reply = self.save(**self.screens(**{FEED: ["add"]}))
        self.assertIn("their own screen permissions for ravi", self.said(reply))
        row = LayerUserScreenPermission.objects.get(user=self.user)
        self.assertEqual((row.tab_code, row.can_view, row.can_add, row.can_delete), (FEED, True, True, False))
        self.assertTrue(access.user_can(self.user, FEED, "add"))
        self.assertFalse(access.user_can(self.user, DAILY, "view"))
        self.assertTrue(access.user_can(self.user, OTHER, "edit"))
        self.assertEqual(before, list(GroupTabPermission.objects.values_list(
            "tab_code", "can_view", "can_add").order_by("tab_code")))
        self.assertFalse(UserTabPermission.objects.exists())
        self.assertEqual(self.shown(self.page(), FEED), {"view", "add"})

    def test_switching_back_to_the_groups_removes_the_settings(self):
        self.save(**self.screens(**{FEED: ["view"]}))
        reply = self.save(screens_mode="groups")
        self.assertIn("back to their groups", self.said(reply))
        self.assertFalse(LayerUserAccess.objects.exists())
        self.assertFalse(LayerUserScreenPermission.objects.exists())
        self.assertTrue(access.user_can(self.user, DAILY, "add"))

    def test_ticks_are_not_believed_unless_the_page_could_change_them(self):
        """A page whose script did not run sends the switch and no boxes. That must not take everything away."""
        reply = self.save(screens_mode="own", approvals_mode="own", places_mode="own")
        self.assertIn("did not arrive complete", self.said(reply))
        self.assertFalse(LayerUserAccess.objects.exists())
        self.assertTrue(access.user_can(self.user, DAILY, "add"))

    def test_their_own_approval_rights(self):
        LayerWorkflowPermission.objects.create(group=self.group, doc_type=DAILY_RECORD, can_submit=True,
                                               can_post=True)
        self.save(approvals_mode="own", approvals_ticks="1", **{f"wf_{DAILY_RECORD}_verify": "on"})
        self.assertEqual({a for a in LayerWorkflowPermission.ACTIONS if workflow.can(self.user, DAILY_RECORD, a)},
                         {"verify"})
        self.assertEqual(LayerWorkflowPermission.objects.get().can_post, True)       # the group is as it was
        self.save(approvals_mode="groups")
        self.assertTrue(workflow.can(self.user, DAILY_RECORD, "post"))
        self.assertFalse(LayerUserWorkflowPermission.objects.exists())

    def test_one_part_saved_leaves_the_others_as_they_were(self):
        self.save(approvals_mode="own", approvals_ticks="1")
        self.save(**self.screens(**{FEED: ["view"]}))
        row = LayerUserAccess.objects.get()
        self.assertEqual((row.own_screens, row.own_approvals, row.own_places, row.updated_by),
                         (True, True, False, self.admin))


class StartingPlacesTests(Base):
    """Switching a person to their own lists, unchanged, must reach exactly what their groups reached."""

    def setUp(self):
        super().setUp()
        self.other = make_world(branch=make_branch())

    def as_shown(self):
        """The body the page would send for the lists it shows, switched to the person's own."""
        body = {"places_mode": "own", "places_ticks": "1"}
        for level in self.page().context["organisation"]["levels"]:
            body[f"{level['key']}_mode"] = "some" if level["base_limited"] else "all"
            body[level["key"]] = [i["pk"] for i in level["items"] if i["base"]]
        return body

    def reach(self):
        found = access_for(self.user)
        return None if found is None else (found.units, found.farms, found.sheds, found.shed_limited,
                                           found.open_units, found.open_farms)

    def assertUnchangedBySwitching(self):
        before = self.reach()
        self.save(**self.as_shown())
        self.assertTrue(LayerUserAccess.objects.get().own_places)
        self.assertEqual(self.reach(), before)

    def test_no_limit(self):
        self.assertUnchangedBySwitching()
        self.assertIsNone(self.reach())

    def test_a_unit_list(self):
        LayerBranchAccess.objects.create(group=self.group).branches.set([self.w["branch"]])
        self.assertUnchangedBySwitching()

    def test_a_farm_list(self):
        LayerFarmAccess.objects.create(group=self.group).farms.set([self.w["farm"]])
        self.assertEqual(self.reach()[1], {self.w["farm"].pk})
        self.assertUnchangedBySwitching()

    def test_a_shed_list(self):
        LayerShedAccess.objects.create(group=self.group).sheds.set([self.w["shed_b"]])
        self.assertUnchangedBySwitching()

    def test_a_list_that_reaches_nothing(self):
        LayerFarmAccess.objects.create(group=self.group)
        self.assertUnchangedBySwitching()
        self.assertEqual(self.reach()[1], set())

    def test_two_groups_one_with_a_farm_list_and_one_with_a_shed_list(self):
        second = Group.objects.create(name="Night shift")
        self.user.groups.add(second)
        LayerFarmAccess.objects.create(group=self.group).farms.set([self.w["farm"]])
        LayerShedAccess.objects.create(group=second).sheds.set([self.other["shed_a"]])
        before = access_for(self.user)
        self.save(**self.as_shown())
        after = access_for(self.user)
        self.assertEqual((after.farms, after.sheds), (before.farms, before.sheds))


class WhoMaySaveTests(Base):
    def nothing_saved(self):
        self.assertFalse(LayerUserAccess.objects.exists())

    def test_someone_with_view_and_edit_on_the_page_can_save(self):
        self.editor()
        self.save(**self.screens(**{FEED: ["view"]}))
        self.assertTrue(LayerUserAccess.objects.get().own_screens)

    def test_nobody_changes_their_own(self):
        me = self.editor()
        reply = self.save(me, **self.screens(**{FEED: ["view", "delete"]}), approvals_mode="own",
                          approvals_ticks="1", **{f"wf_{DAILY_RECORD}_post": "on"})
        self.assertIn("You cannot change your own access", self.said(reply))
        self.nothing_saved()
        self.assertFalse(self.page(me).context["editable"])
        self.assertNotContains(self.page(me), '<div class="ac-bar">')

    def test_an_administrator_cannot_be_limited(self):
        boss = plain_user("admin2", [Group.objects.create(name="Admins")])
        GroupAccessProfile.objects.create(group=boss.groups.get(), access_type="admin")
        for target in (superuser("second"), boss):                  # not the one signed in
            reply = self.save(target, **self.screens(**{FEED: ["view"]}))
            self.assertIn("administrator", self.said(reply))
        self.nothing_saved()

    def test_screen_ticks_also_need_the_right_to_edit_user_groups(self):
        self.editor(groups_right=False)
        reply = self.save(**self.screens(**{FEED: ["view"]}), approvals_mode="own", approvals_ticks="1")
        self.assertIn("also needs the right to edit User Access Groups", self.said(reply))
        row = LayerUserAccess.objects.get()
        self.assertEqual((row.own_screens, row.own_approvals), (False, True))
        self.assertFalse(self.page().context["can"]["screens"])

    def test_someone_whose_own_access_is_limited_cannot_change_places(self):
        me = self.editor()
        LayerFarmAccess.objects.create(group=me.groups.get()).farms.set([self.w["farm"]])
        reply = self.save(places_mode="own", places_ticks="1", units_mode="all", farms_mode="all", sheds_mode="all")
        self.assertIn("your own Layer access is limited", self.said(reply))
        self.nothing_saved()

    def test_someone_who_may_only_view_the_page_cannot_save(self):
        self.editor(edit=False)
        self.client.post(reverse(SAVE), {"user": self.user.pk, **self.screens(**{FEED: ["view"]})})
        self.nothing_saved()
        self.assertNotContains(self.page(), '<div class="ac-bar">')

    def test_a_signed_in_user_with_no_right_to_the_page_cannot_save(self):
        self.client.force_login(self.user)
        self.client.post(reverse(SAVE), {"user": plain_user("meena", [self.group]).pk,
                                         **self.screens(**{FEED: ["view", "delete"]})})
        self.nothing_saved()

    def test_even_someone_whose_groups_open_everything_cannot_change_their_own(self):
        loose = plain_user("open", [Group.objects.create(name="Never configured")])
        self.client.force_login(loose)
        reply = self.save(loose, approvals_mode="own", approvals_ticks="1", **{f"wf_{DAILY_RECORD}_delete": "on"})
        self.assertIn("You cannot change your own access", self.said(reply))
        self.nothing_saved()


class PersonalErpListTests(Base):
    def setUp(self):
        super().setUp()
        UserProfile.objects.update_or_create(user=self.user, defaults={"individual_permissions": True})
        UserTabPermission.objects.create(user=self.user, tab_code=OTHER, can_view=True, can_delete=True)
        UserTabPermission.objects.create(user=self.user, tab_code=DAILY, can_view=True)

    def test_the_page_shows_and_changes_only_the_layer_rows_of_that_list(self):
        reply = self.page()
        self.assertEqual((reply.context["modes"]["screens"], self.shown(reply, DAILY)), ("personal", {"view"}))
        self.save(screens_mode="personal", screens_ticks="1", **{f"tab_{FEED}_add": "on"})
        held = {r.tab_code: (r.can_view, r.can_add, r.can_delete) for r in UserTabPermission.objects.all()}
        self.assertEqual(held, {OTHER: (True, False, True), FEED: (True, True, False)})
        self.assertFalse(LayerUserScreenPermission.objects.exists())
        self.assertTrue(access.user_can(self.user, FEED, "add"))
        self.assertTrue(access.user_can(self.user, OTHER, "delete"))
        self.assertFalse(access.user_can(self.user, DAILY, "view"))

    def test_a_list_switched_on_or_off_meanwhile_is_not_written_over(self):
        reply = self.save(**self.screens(**{FEED: ["view"]}))           # the page was opened before the switch
        self.assertIn("switched on or off since the page was opened", self.said(reply))
        self.assertEqual(set(UserTabPermission.objects.values_list("tab_code", flat=True)), {OTHER, DAILY})
        self.assertFalse(LayerUserAccess.objects.exists())
