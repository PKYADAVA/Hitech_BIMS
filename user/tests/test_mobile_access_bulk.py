"""Copying a Mobile Access configuration, and applying one save to many groups.

84 rows configured one group at a time is the practical bottleneck of this
feature. Both shortcuts have the same hard requirement as the editor itself:
neither may grant a group access its web matrix withholds.
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from user.models import (GroupMobileAccess, GroupMobileTabPermission,
                         GroupTabPermission)
from user.services.mobile_access import group_screen_perms

TAB = "daily_entry_list"
OTHER = "bird_sale_list"


class CopyFromTests(TestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.admin = User.objects.create_superuser("cp_admin", "a@x.com", "Str0ngPass!")
        self.source = Group.objects.create(name="Source Group")
        self.target = Group.objects.create(name="Target Group")
        for group in (self.source, self.target):
            GroupTabPermission.objects.create(
                group=group, tab_code=TAB, can_view=True, can_add=True,
                can_edit=True, can_delete=True)
        # The source can also reach a second screen; the target cannot.
        GroupTabPermission.objects.create(
            group=self.source, tab_code=OTHER, can_view=True, can_add=True)
        GroupMobileTabPermission.objects.create(
            group=self.source, tab_code=TAB, can_view=True, can_add=True,
            can_edit=False, can_delete=False)
        GroupMobileTabPermission.objects.create(
            group=self.source, tab_code=OTHER, can_view=True, can_add=True)
        self.client.force_login(self.admin)

    def html(self, **params):
        return self.client.get(reverse("mobile_access_form"),
                               {"group": self.target.id, **params}).content.decode()

    def test_the_form_offers_the_other_groups(self):
        html = self.html()
        self.assertIn("Start from", html)
        self.assertIn("The phone settings of Source Group", html)
        self.assertIn("Its Web Access ticks", html)

    def test_copying_shows_the_source_configuration(self):
        html = self.html(copy_from=self.source.id)
        self.assertIn("Showing “Source Group”", html)
        self.assertIn(f'name="p_{TAB}_view"', html)

    def test_copying_saves_nothing_by_itself(self):
        """It fills the form so it can be reviewed first."""
        self.html(copy_from=self.source.id)
        self.assertFalse(
            GroupMobileTabPermission.objects.filter(group=self.target).exists())

    def test_a_screen_the_target_has_no_web_access_to_is_copied_as_it_is(self):
        """The phone decides on its own, so a copy is not held to the target's Web Access."""
        html = self.html(copy_from=self.source.id)
        marker = f'name="p_{OTHER}_view"'
        row = html[html.index(marker) - 400:html.index(marker) + 200]
        self.assertNotIn("disabled", row)
        self.assertIn("checked", row)

    def test_starting_from_web_access_ticks_what_the_web_gives_and_saves_nothing(self):
        html = self.html(copy_from="web")
        self.assertIn("Web Access ticks", html)
        marker = f'name="p_{TAB}_edit"'
        self.assertIn("checked", html[html.index(marker) - 300:html.index(marker) + 260])
        marker = f'name="p_{OTHER}_view"'
        self.assertNotIn("checked", html[html.index(marker) - 300:html.index(marker) + 260])
        self.assertFalse(GroupMobileTabPermission.objects.filter(group=self.target).exists())

    def test_copying_from_itself_is_ignored(self):
        self.assertNotIn("Showing “Target Group”",
                         self.html(copy_from=self.target.id))

    def test_a_rubbish_source_does_not_break_the_page(self):
        self.assertEqual(
            self.client.get(reverse("mobile_access_form"),
                            {"group": self.target.id, "copy_from": "abc"}).status_code,
            200)


class ApplyToManyTests(TestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.admin = User.objects.create_superuser("bm_admin", "b@x.com", "Str0ngPass!")
        self.first = Group.objects.create(name="First Group")
        self.second = Group.objects.create(name="Second Group")
        self.narrow = Group.objects.create(name="Narrow Group")
        for group in (self.first, self.second):
            GroupTabPermission.objects.create(
                group=group, tab_code=TAB, can_view=True, can_add=True,
                can_edit=True, can_delete=True)
        # Narrow may view but not add — the same save must respect that.
        GroupTabPermission.objects.create(group=self.narrow, tab_code=TAB,
                                          can_view=True)
        self.client.force_login(self.admin)

    def save(self, also=(), **extra):
        data = {"group": self.first.id, f"p_{TAB}_view": "on",
                f"p_{TAB}_add": "on", **extra}
        if also:
            data["also"] = [g.id for g in also]
        return self.client.post(reverse("mobile_access_form"), data)

    def test_a_plain_save_touches_only_its_own_group(self):
        self.save()
        self.assertTrue(group_screen_perms(self.first))
        self.assertIsNone(group_screen_perms(self.second))

    def test_applying_to_another_group_writes_it_there_too(self):
        self.save(also=[self.second])
        for group in (self.first, self.second):
            with self.subTest(group=group.name):
                perms = group_screen_perms(group)
                self.assertTrue(perms[TAB]["view"])
                self.assertTrue(perms[TAB]["add"])


    def test_the_phone_gets_what_was_saved_and_the_website_is_untouched(self):
        """Applied through the shortcut, the phone follows the page and the web stays as it was."""
        from user.access import user_can
        from user.services.phone_mode import phone_mode

        self.save(also=[self.narrow], on_broiler="on")
        self.assertTrue(group_screen_perms(self.narrow)[TAB]["add"])

        member = get_user_model().objects.create_user("bm_m", "m@x.com", "Str0ngPass!")
        member.groups.add(self.narrow)
        member = get_user_model().objects.get(pk=member.pk)

        self.assertTrue(user_can(member, TAB, "view"))
        self.assertFalse(user_can(member, TAB, "add"))        # the website: Narrow may only view
        with phone_mode():
            self.assertTrue(user_can(member, TAB, "add"))     # the phone: what the page said

    def test_the_message_names_the_extra_groups(self):
        from django.contrib.messages import get_messages

        response = self.save(also=[self.second])
        text = " ".join(str(m) for m in get_messages(response.wsgi_request))
        self.assertIn("Second Group", text)
        self.assertIn("First Group", text)

    def test_a_group_listed_twice_is_written_once(self):
        """The form's own group is excluded from `also`, so naming it again
        cannot make the write happen twice."""
        self.save(also=[self.first, self.second])
        perms = group_screen_perms(self.first)
        self.assertTrue(perms[TAB]["view"])

    def test_modules_carry_across_too(self):
        self.save(also=[self.second], on_broiler="on", pos_broiler="3")
        row = GroupMobileAccess.objects.get(group=self.second, module_key="broiler")
        self.assertTrue(row.enabled)
        self.assertEqual(row.position, 3)


class StaleTickDisplayTests(TestCase):
    """A saved tick stays as saved, whatever Web Access says now.

    The phone follows this page on its own, so a tick the web does not grant is
    still in effect and must still show as ticked, and live.
    """

    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.admin = User.objects.create_superuser("st_admin", "s@x.com", "Str0ngPass!")
        self.group = Group.objects.create(name="Stale Group")
        GroupTabPermission.objects.create(group=self.group, tab_code=TAB,
                                          can_view=True)   # view only
        GroupMobileTabPermission.objects.create(
            group=self.group, tab_code=TAB, can_view=True, can_edit=True)
        self.client.force_login(self.admin)

    def test_an_action_the_web_does_not_grant_stays_ticked_and_live(self):
        html = self.client.get(reverse("mobile_access_form"),
                               {"group": self.group.id}).content.decode()
        marker = f'name="p_{TAB}_edit"'
        row = html[html.index(marker) - 300:html.index(marker) + 260]
        self.assertNotIn("disabled", row)
        self.assertIn("checked", row)

    def test_the_action_still_granted_stays_checked(self):
        html = self.client.get(reverse("mobile_access_form"),
                               {"group": self.group.id}).content.decode()
        marker = f'name="p_{TAB}_view"'
        row = html[html.index(marker) - 300:html.index(marker) + 260]
        self.assertIn("checked", row)
