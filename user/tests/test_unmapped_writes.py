"""Addresses no screen claims, that change data, are held to their screen's right.

Reading stays open: several of these also feed other screens' dropdowns.
"""
import re

from django.contrib.auth.models import Group, User
from django.db import transaction
from django.test import TestCase
from django.urls import get_resolver

from user.access import ALL_TAB_CODES, UNMAPPED_WRITES, WRITE_RIGHTS
from user.models import GroupAccessProfile, GroupTabPermission

AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}

#: Reads that must keep working for a user with no rights at all.
OPEN_READS = ("category_list", "item_list", "uom_list", "vendor_group_list",
              "financial_year_list", "sales_price_list")


def paths():
    def walk(patterns, prefix=""):
        for pattern in patterns:
            path = prefix + str(pattern.pattern)
            if hasattr(pattern, "url_patterns"):
                yield from walk(pattern.url_patterns, path)
            elif pattern.name:
                yield pattern.name, path

    return dict(walk(get_resolver().url_patterns))


def concrete(path):
    return "/" + re.sub(r"<[^>]+>", "999999", path)


class UnmappedWriteTests(TestCase):
    def setUp(self):
        self.role = Group.objects.create(name="Nothing")
        GroupAccessProfile.objects.create(group=self.role)     # set up, nothing ticked
        self.user = User.objects.create_user("nobody", password="pw")
        self.user.groups.add(self.role)
        self.client.force_login(self.user)
        self.paths = paths()

    def post(self, name):
        with transaction.atomic():
            try:
                status = self.client.post(concrete(self.paths[name]), {}, **AJAX).status_code
            except Exception:                  # it ran, and broke on an empty form
                status = "ran"
            transaction.set_rollback(True)
        return status

    def grant(self, tab, *actions):
        GroupTabPermission.objects.filter(group=self.role).delete()
        GroupTabPermission.objects.create(
            group=self.role, tab_code=tab, can_view=True,
            **{"can_%s" % action: True for action in actions})

    def test_every_entry_names_a_real_address_and_screen(self):
        for name, (tab, operation) in UNMAPPED_WRITES.items():
            with self.subTest(address=name):
                self.assertIn(name, self.paths)
                self.assertIn(tab, ALL_TAB_CODES)
                self.assertIn(operation, (None, *WRITE_RIGHTS))

    def test_no_rights_changes_nothing(self):
        for name in UNMAPPED_WRITES:
            with self.subTest(address=name):
                self.assertEqual(self.post(name), 403)

    def test_view_alone_is_not_enough(self):
        for name, (tab, _op) in UNMAPPED_WRITES.items():
            with self.subTest(address=name):
                self.grant(tab)
                self.assertEqual(self.post(name), 403)

    def test_the_screens_own_right_lets_it_through(self):
        needs = {"change": ("edit",), "delete": ("delete",), "create": ("add",)}
        for name, (tab, operation) in UNMAPPED_WRITES.items():
            operation = operation or self.operation_of(name, self.paths[name])
            with self.subTest(address=name, operation=operation):
                self.grant(tab, *needs[operation])
                self.assertNotEqual(self.post(name), 403)

    @staticmethod
    def operation_of(name, path):
        """What a POST to this address does: one that names a record changes it."""
        from user.access import write_operation

        return write_operation(name, "POST", "<int:" in path)

    def test_another_screens_right_does_not_help(self):
        self.grant("employee_list", "add", "edit", "delete")
        for name in UNMAPPED_WRITES:
            with self.subTest(address=name):
                self.assertEqual(self.post(name), 403)

    def test_reading_the_lists_still_works_for_the_dropdowns(self):
        for name in OPEN_READS:
            with self.subTest(address=name):
                status = self.client.get(concrete(self.paths[name]), **AJAX).status_code
                self.assertNotEqual(status, 403)

    def test_a_superuser_is_unaffected(self):
        boss = User.objects.create_superuser("boss", "b@x.com", "Str0ngPass!")
        self.client.force_login(boss)
        for name in UNMAPPED_WRITES:
            with self.subTest(address=name):
                self.assertNotEqual(self.post(name), 403)
