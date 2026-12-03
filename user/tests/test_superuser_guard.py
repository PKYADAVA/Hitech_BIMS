"""Only a superuser makes a superuser, or touches one.

Rights on the user screens let an administrator manage staff accounts. They do
not let them mint a superuser, nor take one over by resetting its password.
"""
from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from user.access import ALL_TAB_CODES
from user.models import GroupTabPermission

AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
PASSWORD = "Zx9!qpLm27-probe"


class GuardTestCase(TestCase):
    def setUp(self):
        group = Group.objects.create(name="User admins")
        GroupTabPermission.objects.bulk_create([
            GroupTabPermission(group=group, tab_code=tab, can_view=True, can_add=True,
                               can_edit=True, can_delete=True, can_print=True)
            for tab in ALL_TAB_CODES])
        self.manager = User.objects.create_user("manager", password=PASSWORD)
        self.manager.groups.add(group)
        self.boss = User.objects.create_superuser("boss", "b@test.local", PASSWORD)
        self.clerk = User.objects.create_user("clerk", password=PASSWORD)

    def create(self, username, superuser):
        data = {"username": username, "password": PASSWORD, "confirm_password": PASSWORD}
        if superuser:
            data["is_superuser"] = "on"
        return self.client.post(reverse("create_user"), data, **AJAX)

    def update(self, target, **changes):
        data = {"username": target.username, "password": "", "confirm_password": "",
                "is_superuser": "on" if target.is_superuser else "off"}
        data.update(changes)
        return self.client.post(reverse("update_user", args=[target.id]), data, **AJAX)


class SomeoneWhoManagesUsersTests(GuardTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.manager)

    def test_can_still_create_an_ordinary_user(self):
        self.create("newclerk", superuser=False)
        self.assertFalse(User.objects.get(username="newclerk").is_superuser)

    def test_cannot_create_a_superuser(self):
        response = self.create("sneaky", superuser=True)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(User.objects.filter(username="sneaky").exists())

    def test_cannot_promote_anyone_including_themselves(self):
        for target in (self.clerk, self.manager):
            with self.subTest(target=target.username):
                response = self.update(target, is_superuser="on")
                self.assertEqual(response.status_code, 403)
                target.refresh_from_db()
                self.assertFalse(target.is_superuser)

    def test_can_still_edit_an_ordinary_user(self):
        response = self.update(self.clerk, username="clerk2")
        self.assertEqual(response.status_code, 200)

    def test_cannot_take_over_a_superuser(self):
        response = self.update(self.boss, password="Taken-0ver!99",
                               confirm_password="Taken-0ver!99")
        self.assertEqual(response.status_code, 403)
        self.boss.refresh_from_db()
        self.assertTrue(self.boss.check_password(PASSWORD))
        self.assertTrue(self.boss.is_superuser)

    def test_cannot_switch_off_or_delete_a_superuser(self):
        User.objects.create_superuser("boss2", "c@test.local", PASSWORD)
        off = self.client.post(
            reverse("create_user_toggle_active", args=[self.boss.id]), **AJAX)
        gone = self.client.post(
            reverse("create_user_delete", args=[self.boss.id]), **AJAX)
        self.assertEqual((off.status_code, gone.status_code), (403, 403))
        self.boss.refresh_from_db()
        self.assertTrue(self.boss.is_active)

    def test_cannot_change_a_superusers_roles(self):
        role = Group.objects.create(name="Other")
        response = self.client.post(
            reverse("assign_groups"), {"user": self.boss.id, "groups[]": [role.id]}, **AJAX)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.boss.groups.count(), 0)

    def test_is_not_offered_what_they_cannot_do(self):
        html = self.client.get(reverse("create_user")).content.decode()
        self.assertNotIn('id="is_superuser"', html)
        self.assertNotIn('id="edit_is_superuser"', html)
        # No Edit, switch or Delete button on a superuser's row.
        self.assertNotIn('data-username="boss"', html)
        self.assertIn('data-username="clerk"', html)


class SuperuserTests(GuardTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.boss)

    def test_can_create_and_promote_superusers(self):
        self.create("second", superuser=True)
        self.assertTrue(User.objects.get(username="second").is_superuser)
        self.assertEqual(self.update(self.clerk, is_superuser="on").status_code, 200)
        self.clerk.refresh_from_db()
        self.assertTrue(self.clerk.is_superuser)

    def test_is_offered_the_tick_box(self):
        html = self.client.get(reverse("create_user")).content.decode()
        self.assertIn('id="is_superuser"', html)
        self.assertIn('id="edit_is_superuser"', html)
