"""Save, Update and Print in the Web-Access matrix, and what View may not do.

Add opens a new entry and Save commits it; Edit opens a saved one and Update
commits it. The server holds every write to that, whatever address it arrives
on: an address listed under a screen used to ask only for View, so a role that
could look at a page could change what was on it.
"""
import json

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from account.models import PaymentMode
from broiler.models import Farmer, Region
from hr.models import LeaveType
from user.access import user_can, write_operation
from user.models import GroupAccessProfile, GroupTabPermission, UserProfile

AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}


class RoleTestCase(TestCase):
    def setUp(self):
        self.group = Group.objects.create(name="Role under test")
        self.user = User.objects.create_user("worker", password="pw")
        self.user.groups.add(self.group)
        self.client.force_login(self.user)

    def grant(self, tab, **ticks):
        """A row with exactly these ticks. Save and Update left out stay unset."""
        GroupTabPermission.objects.filter(group=self.group, tab_code=tab).delete()
        return GroupTabPermission.objects.create(
            group=self.group, tab_code=tab,
            **{"can_%s" % action: on for action, on in ticks.items()})


class ViewOnlyCannotWriteTests(RoleTestCase):
    def test_cannot_make_a_farmer_inactive(self):
        self.grant("branch_farm", view=True)
        farmer = Farmer.objects.create(farmer_name="Probe Farmer")
        response = self.client.post(
            reverse("farmer_toggle_active", args=[farmer.id]), **AJAX)
        self.assertEqual(response.status_code, 403)
        farmer.refresh_from_db()
        self.assertEqual(farmer.status, "active")

    def test_cannot_add_or_delete_a_payment_mode(self):
        self.grant("payment_mode", view=True)
        mode = PaymentMode.objects.create(name="Probe Mode")
        added = self.client.post(
            reverse("payment_mode_master_create"),
            json.dumps({"name": "Made by viewer"}), content_type="application/json")
        removed = self.client.delete(
            reverse("payment_mode_master_delete", args=[mode.id]))
        self.assertEqual((added.status_code, removed.status_code), (403, 403))
        self.assertFalse(PaymentMode.objects.filter(name="Made by viewer").exists())
        self.assertTrue(PaymentMode.objects.filter(id=mode.id).exists())

    def test_cannot_delete_a_leave_type(self):
        self.grant("leave_type", view=True)
        leave = LeaveType.objects.create(name="Probe Leave")
        response = self.client.delete(reverse("leave_type_delete", args=[leave.id]))
        self.assertEqual(response.status_code, 403)
        self.assertTrue(LeaveType.objects.filter(id=leave.id).exists())

    def test_cannot_create_a_user_let_alone_a_superuser(self):
        self.grant("create_user", view=True)
        self.client.post(reverse("create_user"), {
            "username": "intruder", "password": "Zx9!qpLm27", "is_superuser": "on",
            "confirm_password": "Zx9!qpLm27"}, **AJAX)
        self.assertFalse(User.objects.filter(username="intruder").exists())

    def test_cannot_make_their_own_role_an_admin_role(self):
        self.grant("user_groups", view=True)
        self.client.post(reverse("user_groups"), {
            "group": self.group.id, "name": self.group.name,
            "access_type": "admin"}, **AJAX)
        self.assertFalse(GroupAccessProfile.objects.filter(
            group=self.group, access_type="admin").exists())

    def test_can_still_read(self):
        self.grant("payment_mode", view=True)
        response = self.client.get(reverse("payment_mode_master_list"), **AJAX)
        self.assertEqual(response.status_code, 200)


class SaveAndUpdateTests(RoleTestCase):
    def add_mode(self, name="Cash Box"):
        return self.client.post(
            reverse("payment_mode_master_create"),
            json.dumps({"name": name}), content_type="application/json")

    def change_mode(self, mode):
        return self.client.put(
            reverse("payment_mode_master_update", args=[mode.id]),
            json.dumps({"name": "Renamed"}), content_type="application/json")

    def test_add_without_save_cannot_save(self):
        self.grant("payment_mode", view=True, add=True, save=False)
        response = self.add_mode()
        self.assertEqual(response.status_code, 403)
        self.assertIn("Save", response.json()["error"])
        self.assertFalse(PaymentMode.objects.filter(name="Cash Box").exists())

    def test_save_without_add_cannot_save(self):
        self.grant("payment_mode", view=True, save=True)
        self.assertEqual(self.add_mode().status_code, 403)

    def test_add_with_save_saves(self):
        self.grant("payment_mode", view=True, add=True, save=True)
        self.assertEqual(self.add_mode().status_code, 201)

    def test_edit_without_update_cannot_update(self):
        mode = PaymentMode.objects.create(name="Old Name")
        self.grant("payment_mode", view=True, edit=True, update=False)
        response = self.change_mode(mode)
        self.assertEqual(response.status_code, 403)
        self.assertIn("Update", response.json()["error"])
        mode.refresh_from_db()
        self.assertEqual(mode.name, "Old Name")

    def test_edit_with_update_updates(self):
        mode = PaymentMode.objects.create(name="Old Name")
        self.grant("payment_mode", view=True, edit=True, update=True)
        self.assertEqual(self.change_mode(mode).status_code, 200)

    def test_save_does_not_stand_in_for_update(self):
        mode = PaymentMode.objects.create(name="Old Name")
        self.grant("payment_mode", view=True, add=True, save=True)
        self.assertEqual(self.change_mode(mode).status_code, 403)

    def test_delete_needs_only_delete(self):
        mode = PaymentMode.objects.create(name="Old Name")
        self.grant("payment_mode", view=True, delete=True, save=False, update=False)
        response = self.client.delete(
            reverse("payment_mode_master_delete", args=[mode.id]))
        self.assertEqual(response.status_code, 200)


class UnsetFollowsTests(RoleTestCase):
    """Roles saved before Save and Update meant anything keep working."""

    def test_unset_save_follows_add_and_unset_update_follows_edit(self):
        self.grant("region", add=True)
        self.assertTrue(user_can(self.user, "region", "save"))
        self.assertFalse(user_can(self.user, "region", "update"))
        self.grant("region", edit=True)
        self.assertFalse(user_can(self.user, "region", "save"))
        self.assertTrue(user_can(self.user, "region", "update"))

    def test_an_explicit_no_wins(self):
        self.grant("region", add=True, edit=True, save=False, update=False)
        self.assertFalse(user_can(self.user, "region", "save"))
        self.assertFalse(user_can(self.user, "region", "update"))

    def test_the_editor_shows_what_applies_and_saves_what_is_ticked(self):
        self.grant("region", view=True, add=True)
        boss = User.objects.create_superuser("boss", "b@test.local", "pw")
        self.client.force_login(boss)
        page = self.client.get(reverse("user_groups") + "?group=%d" % self.group.id)
        cells = {
            (tab["code"], cell["action"]): cell["checked"]
            for module in page.context["matrix"] for section in module["modules"]
            for tab in section["tabs"] for cell in tab["cells"]}
        self.assertTrue(cells[("region", "save")])
        self.assertFalse(cells[("region", "update")])

        self.client.post(reverse("user_groups"), {
            "group": self.group.id, "name": self.group.name,
            "perm_region_view": "on", "perm_region_add": "on"})
        row = GroupTabPermission.objects.get(group=self.group, tab_code="region")
        self.assertIs(row.can_save, False)

    def test_a_persons_own_matrix_behaves_the_same(self):
        from user.models import UserTabPermission

        UserProfile.objects.update_or_create(
            user=self.user, defaults={"individual_permissions": True})
        UserTabPermission.objects.create(user=self.user, tab_code="region", can_add=True)
        self.assertTrue(user_can(self.user, "region", "save"))

    def test_only_favorite_is_still_marked_as_doing_nothing(self):
        from user.access import UNENFORCED_ACTIONS

        self.assertEqual(UNENFORCED_ACTIONS, ["favorite"])


class WriteOperationTests(TestCase):
    def test_the_method_and_the_name_say_what_is_being_done(self):
        for expected, args in (
                ("delete", ("region_list", "DELETE", True)),
                ("change", ("region_list", "PUT", False)),
                ("create", ("region_list", "POST", False)),
                ("change", ("region_list", "POST", True)),
                ("create", ("payment_mode_master_create", "POST", False)),
                ("change", ("leave_type_update", "POST", True)),
                ("delete", ("leave_type_delete", "POST", True)),
                ("change", ("farmer_toggle_active", "POST", True)),
                ("change", ("farmers_bulk_status", "POST", False)),
                ("create", ("item_price_list_bulk_create", "POST", False)),
                ("change", ("organization_centre_approve", "POST", True)),
                ("delete", ("api_voucher_cancel", "POST", True)),
                ("change", ("sms_settings", "POST", False)),
                ("change", ("breed_standard_save", "POST", False)),
                ("create", ("api_petty_expense_save", "POST", False)),
                ("change", ("api_petty_expense_save", "POST", True)),
        ):
            with self.subTest(request=args):
                self.assertEqual(write_operation(*args), expected)

    def test_working_something_out_is_not_a_write(self):
        for name in ("farm_route_calculate", "items_import_data",
                     "transfer_charge_allocate_preview"):
            self.assertIsNone(write_operation(name, "POST", False))

    def test_screens_with_their_own_rule_are_left_to_it(self):
        for name in ("route_check_in", "change_request_api_list",
                     "layer_flock_closure_action", "layer_egg_sale_attachments"):
            self.assertIsNone(write_operation(name, "POST", True))

    def test_reading_is_never_a_write(self):
        self.assertIsNone(write_operation("region_list", "GET", True))


class PrintTests(RoleTestCase):
    def test_a_page_without_print_says_so_and_one_with_it_does_not(self):
        self.grant("payment_mode", view=True)
        page = self.client.get(reverse("payment_mode"))
        self.assertContains(page, 'data-no-print="1"')
        self.grant("payment_mode", view=True, print=True)
        page = self.client.get(reverse("payment_mode"))
        self.assertNotContains(page, 'data-no-print="1"')

    def test_a_page_without_save_or_update_says_so(self):
        self.grant("payment_mode", view=True, add=True, edit=True,
                   save=False, update=False)
        page = self.client.get(reverse("payment_mode"))
        self.assertContains(page, 'data-no-save="1"')
        self.assertContains(page, 'data-no-update="1"')

    def test_the_row_button_rules_are_told_about_add_edit_and_delete(self):
        self.grant("payment_mode", view=True)
        page = self.client.get(reverse("payment_mode"))
        for flag in ("data-no-add", "data-no-edit", "data-no-delete"):
            self.assertContains(page, flag + '="1"')
        self.grant("payment_mode", view=True, add=True, edit=True, delete=True)
        page = self.client.get(reverse("payment_mode"))
        for flag in ("data-no-add", "data-no-edit", "data-no-delete"):
            self.assertNotContains(page, flag + '="1"')

    def test_a_superuser_gets_no_restriction(self):
        self.client.force_login(
            User.objects.create_superuser("boss", "b@test.local", "pw"))
        page = self.client.get(reverse("payment_mode"))
        for flag in ("data-no-print", "data-no-save", "data-no-update"):
            self.assertNotContains(page, flag + '="1"')

    def test_print_and_export_addresses_need_print(self):
        self.grant("organization_centre", view=True)
        refused = self.client.get(reverse("organization_centre_export_excel"), **AJAX)
        self.assertEqual(refused.status_code, 403)
        self.grant("organization_centre", view=True, print=True)
        allowed = self.client.get(reverse("organization_centre_export_excel"), **AJAX)
        self.assertEqual(allowed.status_code, 200)

    def test_a_history_page_can_be_read_but_not_printed(self):
        from django.template.loader import render_to_string

        hidden = render_to_string("_print_right.html", {"print_refused": True})
        self.assertIn(".btn-print { display: none !important; }", hidden)
        self.assertEqual(
            render_to_string("_print_right.html", {"print_refused": False}).strip(), "")

    def test_the_other_download_addresses_ask_for_print_too(self):
        from user.access import PRINT_URLS

        self.assertEqual(
            PRINT_URLS,
            {"gc_settlement_print": "gc_settlement",
             "ready_bird_lifting_print": "ready_bird_lifting_list",
             "organization_centre_export_excel": "organization_centre",
             "api_coa_export": "coa",
             "farm_distance_export": "farm_distance_finder"})


class PhoneTests(RoleTestCase):
    def ask(self, method):
        from types import SimpleNamespace

        from api.permissions import MatrixPermission

        request = SimpleNamespace(user=self.user, method=method, path="/api/v1/x",
                                  resolver_match=None)
        return MatrixPermission().has_permission(request, SimpleNamespace(tab_code="region"))

    def test_the_phone_is_held_to_save_and_update(self):
        self.grant("region", view=True, add=True, edit=True, save=False, update=False)
        self.assertEqual((self.ask("POST"), self.ask("PUT")), (False, False))
        self.grant("region", view=True, add=True, edit=True)
        self.assertEqual((self.ask("POST"), self.ask("PUT")), (True, True))
