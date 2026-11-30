"""Saving Layer's Access settings: a non-administrator never changes a group they belong to, and someone whose
Settings screen gives View and Edit can do everything that screen offers."""
from django.urls import reverse

from layer import registry
from layer.models import (DAILY_RECORD, LayerFarmAccess, LayerPermissionTemplate, LayerWorkflowPermission)
from layer.tests.factories import superuser
from layer.tests.test_access_page import DAILY, PAGE, Base
from user import access
from user.models import GroupTabPermission


class OwnGroupTests(Base):
    def own_group(self):
        editor = self.settings_editor(groups_right=True)
        self.client.force_login(editor)
        return editor.groups.get()

    def test_nobody_but_an_administrator_changes_a_group_they_belong_to(self):
        mine = self.own_group()
        before = set(GroupTabPermission.objects.filter(group=mine).values_list("tab_code", flat=True))
        response = self.save(mine, follow=True, screens="1", org="1", farms_mode="some", units_mode="all",
                             sheds_mode="all", **{f"tab_{DAILY}_delete": "on", f"wf_{DAILY_RECORD}_delete": "on"})
        self.assertIn("only an administrator can change your own access", self.said(response))
        self.assertEqual(set(GroupTabPermission.objects.filter(group=mine).values_list("tab_code", flat=True)), before)
        self.assertFalse(LayerWorkflowPermission.objects.filter(group=mine).exists())
        self.assertFalse(LayerFarmAccess.objects.filter(group=mine).exists())

    def test_the_page_says_why_and_offers_no_save(self):
        mine = self.own_group()
        reply = self.page(f"?tab=access&group={mine.pk}")
        self.assertContains(reply, "You belong to this group")
        self.assertNotContains(reply, '<div class="ac-bar">')
        self.assertFalse(reply.context["editable"])

    def test_another_group_is_still_theirs_to_set(self):
        self.own_group()
        self.save(**{f"wf_{DAILY_RECORD}_post": "on"})
        self.assertTrue(LayerWorkflowPermission.objects.get(group=self.group).can_post)

    def test_an_administrator_may_set_a_group_they_belong_to(self):
        boss = superuser("second")
        boss.groups.add(self.group)
        self.client.force_login(boss)
        self.save(**{f"wf_{DAILY_RECORD}_post": "on"})
        self.assertTrue(LayerWorkflowPermission.objects.get(group=self.group).can_post)


class ViewAndEditIsEnoughTests(Base):
    """Layer's Settings screens offer View and Edit alone, so nothing on them may ask for more."""

    def test_every_address_edit_governs_is_declared_a_change(self):
        edits = {name for name, (_tab, action) in registry.URL_OVERRIDES.items() if action == "edit"}
        self.assertIn("layer_workflow_settings_save", edits)
        self.assertEqual(set(registry.PAGE_OPERATIONS), edits)
        judge = getattr(access, "write_operation", None)
        if judge is None:
            self.skipTest("this server does not judge a save by the address's name")
        for name in edits:
            with self.subTest(address=name):
                self.assertEqual(judge(name, "POST"), "change")

    def test_templates_can_be_saved_and_removed_with_view_and_edit(self):
        self.client.force_login(self.settings_editor())
        reply = self.client.post(reverse("layer_permission_template_save"),
                                 {"group": self.group.pk, "name": "Night shift", "items": [f"tab:{DAILY}:view"]})
        self.assertEqual(reply.status_code, 302)
        made = LayerPermissionTemplate.objects.get(name="Night shift")
        reply = self.client.post(reverse("layer_permission_template_delete", args=[made.pk]),
                                 {"group": self.group.pk})
        self.assertEqual(reply.status_code, 302)
        self.assertFalse(LayerPermissionTemplate.objects.exists())

    def test_view_alone_still_saves_nothing(self):
        from django.contrib.auth.models import Group
        from layer.tests.factories import plain_user

        viewers = Group.objects.create(name="Lookers")
        GroupTabPermission.objects.create(group=viewers, tab_code=PAGE, can_view=True)
        self.client.force_login(plain_user("looker", [viewers]))
        self.client.post(reverse("layer_permission_template_save"),
                         {"group": self.group.pk, "name": "Sneaky", "items": [f"tab:{DAILY}:view"]})
        self.save(**{f"wf_{DAILY_RECORD}_post": "on"})
        self.assertFalse(LayerPermissionTemplate.objects.exists())
        self.assertFalse(LayerWorkflowPermission.objects.exists())
