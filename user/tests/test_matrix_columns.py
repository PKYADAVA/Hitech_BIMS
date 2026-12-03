"""The Favorite column is gone from the matrix screens; what was stored is not touched."""
from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from user.access import (ACTIONS, HIDDEN_COLUMNS, allowed_view_tabs, iter_tabs,
                         matrix_columns)
from user.models import GroupAccessProfile, GroupTabPermission

TAB = next(iter_tabs())[2]


class MatrixColumnTests(TestCase):
    def setUp(self):
        self.boss = User.objects.create_superuser("boss", "b@x.com", "Str0ngPass!")
        self.client.force_login(self.boss)
        self.role = Group.objects.create(name="Desk")
        GroupAccessProfile.objects.create(group=self.role)

    def test_favorite_is_not_drawn_but_is_still_a_stored_action(self):
        self.assertNotIn("favorite", matrix_columns())
        self.assertIn("favorite", ACTIONS)
        self.assertEqual(HIDDEN_COLUMNS, {"favorite"})

    def test_the_role_screen_has_no_favorite_header_or_boxes(self):
        html = self.client.get(reverse("user_groups"), {"group": self.role.id}).content.decode()
        self.assertNotIn("_favorite", html)
        self.assertNotIn(">Favorite", html)
        self.assertIn(">View", html)

    def test_the_person_screen_has_no_favorite_header_or_boxes(self):
        person = User.objects.create_user("p", password="pw12345!")
        html = self.client.get(reverse("create_user_permissions", args=[person.id])).content.decode()
        self.assertNotIn("_favorite", html)
        self.assertNotIn(">Favorite", html)

    def test_saving_a_role_leaves_a_stored_favorite_tick_alone(self):
        GroupTabPermission.objects.create(group=self.role, tab_code=TAB, can_view=True,
                                          can_favorite=True)
        self.client.post(reverse("user_groups"), {
            "group": self.role.id, "name": self.role.name, "access_type": "sub_admin",
            "perm_%s_view" % TAB: "on", "perm_%s_edit" % TAB: "on"})
        row = GroupTabPermission.objects.get(group=self.role, tab_code=TAB)
        self.assertTrue(row.can_favorite)
        self.assertTrue(row.can_edit)

    def test_access_is_unchanged_for_a_row_that_only_ever_had_favorite_ticked(self):
        GroupTabPermission.objects.create(group=self.role, tab_code=TAB, can_favorite=True)
        person = User.objects.create_user("q", password="pw12345!")
        person.groups.add(self.role)
        self.assertIn(TAB, allowed_view_tabs(person))
