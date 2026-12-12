"""Copying a permission matrix: fill the grid from a person or a group without
saving, and give the same matrix to other people in one save."""
from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from user.models import GroupTabPermission, UserProfile, UserTabPermission


class PermissionCopyTests(TestCase):
    def setUp(self):
        self.boss = User.objects.create_superuser("boss", password="pw")
        self.client.force_login(self.boss)
        self.group = Group.objects.create(name="Branch Manager")
        GroupTabPermission.objects.create(
            group=self.group, tab_code="daily_entry_list", can_view=True, can_add=True)
        self.template = User.objects.create_user("template", password="pw")
        UserTabPermission.objects.create(user=self.template, tab_code="warehouse", can_view=True)
        self.target = User.objects.create_user("target", password="pw")
        self.other = User.objects.create_user("other", password="pw")
        self.url = lambda u: reverse("create_user_permissions", args=[u.pk])

    def checked(self, response):
        return {(tab["code"], cell["action"])
                for module in response.context["matrix"]
                for section in module["modules"] for tab in section["tabs"]
                for cell in tab["cells"] if cell["checked"]}

    def test_start_from_a_group_fills_the_grid_and_saves_nothing(self):
        response = self.client.get(self.url(self.target), {"copy_from": "group:%d" % self.group.pk})
        self.assertEqual(response.status_code, 200)
        self.assertIn(("daily_entry_list", "view"), self.checked(response))
        self.assertIn(("daily_entry_list", "add"), self.checked(response))
        self.assertEqual(response.context["copied_from"], "group Branch Manager")
        self.assertFalse(UserTabPermission.objects.filter(user=self.target).exists())

    def test_start_from_a_person_uses_their_own_matrix(self):
        response = self.client.get(self.url(self.target), {"copy_from": "user:%d" % self.template.pk})
        self.assertEqual(self.checked(response), {("warehouse", "view")})
        self.assertEqual(response.context["copied_from"], "template")
        self.assertFalse(UserTabPermission.objects.filter(user=self.target).exists())

    def test_a_person_with_no_matrix_says_so_and_changes_nothing(self):
        response = self.client.get(self.url(self.target), {"copy_from": "user:%d" % self.other.pk})
        self.assertIsNone(response.context["copied_from"])
        self.assertIn("nothing to copy", response.context["copy_note"])
        self.assertEqual(self.checked(response), set())

    def test_bad_source_is_ignored(self):
        for spec in ("user:999999", "group:abc", "junk", "user:%d" % self.target.pk):
            response = self.client.get(self.url(self.target), {"copy_from": spec})
            self.assertEqual(response.status_code, 200)
            self.assertIsNone(response.context["copied_from"])

    def test_one_save_can_give_the_same_matrix_to_others(self):
        response = self.client.post(self.url(self.target), {
            "individual_permissions": "on", "perm_warehouse_view": "on",
            "perm_warehouse_add": "on", "also": [self.other.pk, self.template.pk]})
        self.assertEqual(response.status_code, 302)
        for person in (self.target, self.other, self.template):
            rows = UserTabPermission.objects.filter(user=person)
            self.assertEqual([(r.tab_code, r.can_view, r.can_add) for r in rows],
                             [("warehouse", True, True)], person.username)
            self.assertTrue(UserProfile.objects.get(user=person).individual_permissions)

    def test_the_old_matrix_of_the_others_is_replaced_not_merged(self):
        UserTabPermission.objects.create(user=self.other, tab_code="bird_sale_list", can_view=True)
        self.client.post(self.url(self.target), {
            "individual_permissions": "on", "perm_warehouse_view": "on", "also": [self.other.pk]})
        self.assertEqual(
            list(UserTabPermission.objects.filter(user=self.other).values_list("tab_code", flat=True)),
            ["warehouse"])

    def test_without_also_nobody_else_changes(self):
        self.client.post(self.url(self.target), {
            "individual_permissions": "on", "perm_warehouse_view": "on"})
        self.assertFalse(UserTabPermission.objects.filter(user=self.other).exists())
        self.assertEqual(UserTabPermission.objects.get(user=self.template).tab_code, "warehouse")
        self.assertEqual(UserTabPermission.objects.filter(user=self.template).count(), 1)

    def test_a_superuser_account_is_not_changed_by_someone_who_is_not_one(self):
        from user.models import GroupTabPermission as G
        manager = User.objects.create_user("manager", password="pw")
        role = Group.objects.create(name="User Managers")
        for tab in ("user_groups", "create_user"):
            G.objects.create(group=role, tab_code=tab, can_view=True, can_edit=True, can_add=True)
        manager.groups.add(role)
        self.client.force_login(manager)
        response = self.client.post(self.url(self.target), {
            "individual_permissions": "on", "perm_warehouse_view": "on", "also": [self.boss.pk]})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(UserTabPermission.objects.filter(user=self.boss).exists())
        self.assertTrue(UserTabPermission.objects.filter(user=self.target).exists())

    def test_the_page_offers_the_controls(self):
        html = self.client.get(self.url(self.target)).content.decode()
        self.assertIn("Start from", html)
        self.assertIn("Also apply this matrix to", html)
