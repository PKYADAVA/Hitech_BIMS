"""Asking for a change to a locked record needs the screen's View right, no more."""
from django.contrib.auth.models import Group, User
from django.db import transaction
from django.test import TestCase

from user.access import ALL_TAB_CODES, REQUEST_CHANGE_URLS
from user.models import GroupAccessProfile, GroupTabPermission
from user.tests.test_unmapped_writes import concrete, paths

AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}


class RequestChangeRightsTests(TestCase):
    def setUp(self):
        self.role = Group.objects.create(name="Viewer")
        GroupAccessProfile.objects.create(group=self.role)     # set up, nothing ticked
        self.user = User.objects.create_user("viewer", password="pw")
        self.user.groups.add(self.role)
        self.client.force_login(self.user)
        self.paths = paths()

    def grant(self, tab, **rights):
        GroupTabPermission.objects.filter(group=self.role).delete()
        GroupTabPermission.objects.create(group=self.role, tab_code=tab, can_view=True, **rights)

    def call(self, method, name):
        with transaction.atomic():
            try:
                status = getattr(self.client, method)(
                    concrete(self.paths[name]), {}, **AJAX).status_code
            except Exception:                  # it ran, and broke on an empty form
                status = "ran"
            transaction.set_rollback(True)
        return status

    def test_every_entry_names_a_real_address_and_screen(self):
        for name, tab in REQUEST_CHANGE_URLS.items():
            with self.subTest(address=name):
                self.assertIn(name, self.paths)
                self.assertIn(tab, ALL_TAB_CODES)

    def test_no_view_right_opens_and_sends_nothing(self):
        for name in REQUEST_CHANGE_URLS:
            for method in ("get", "post"):
                with self.subTest(address=name, method=method):
                    self.assertEqual(self.call(method, name), 403)

    def test_another_screens_view_does_not_help(self):
        self.grant("employee_list")
        for name in REQUEST_CHANGE_URLS:
            with self.subTest(address=name):
                self.assertEqual(self.call("post", name), 403)

    def test_view_alone_is_enough_to_ask(self):
        for name, tab in REQUEST_CHANGE_URLS.items():
            self.grant(tab)
            for method in ("get", "post"):
                with self.subTest(address=name, method=method):
                    self.assertNotEqual(self.call(method, name), 403)

    def test_a_superuser_is_unaffected(self):
        boss = User.objects.create_superuser("boss", "b@x.com", "Str0ngPass!")
        self.client.force_login(boss)
        for name in REQUEST_CHANGE_URLS:
            with self.subTest(address=name):
                self.assertNotEqual(self.call("post", name), 403)
