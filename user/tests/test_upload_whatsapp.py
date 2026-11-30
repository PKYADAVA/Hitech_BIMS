"""The Upload and WhatsApp columns of the permission matrix.

Both are new. Until a role's tick is set either way it follows what applied
before: Upload follows Add or Edit, and a register's WhatsApp follows Add on
WhatsApp Transaction Send. So nothing changes for anyone until someone ticks
or clears a box. SMS is built the same way and appears once a register has it.
"""
from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from user import access
from user.access import may_send_document, matrix_columns, user_can
from user.models import GroupTabPermission

AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
REGISTERS = {
    "bird_sale_list": "bird_sale",
    "bird_sale_receipt_list": "bird_receipt",
    "chick_sale_list": "sales",
    "chick_sale_receipt_list": "chick_receipt",
    "delivery_challan_list": "dispatch",
}


class RoleTestCase(TestCase):
    def setUp(self):
        self.group = Group.objects.create(name="Role under test")
        self.user = User.objects.create_user("worker", password="pw")
        self.user.groups.add(self.group)
        self.client.force_login(self.user)

    def grant(self, tab, group=None, **ticks):
        group = group or self.group
        GroupTabPermission.objects.filter(group=group, tab_code=tab).delete()
        return GroupTabPermission.objects.create(
            group=group, tab_code=tab,
            **{"can_%s" % action: on for action, on in ticks.items()})

    def boss(self):
        user = User.objects.create_superuser("boss", "b@test.local", "pw")
        self.client.force_login(user)
        return user

    def matrix(self):
        page = self.client.get(reverse("user_groups") + "?group=%d" % self.group.id)
        return page, {
            (tab["code"], cell["action"]): cell
            for module in page.context["matrix"] for section in module["modules"]
            for tab in section["tabs"] for cell in tab["cells"]}


class WhatsappColumnTests(RoleTestCase):
    def test_unset_follows_add_on_whatsapp_transaction_send(self):
        for tab in REGISTERS:
            with self.subTest(register=tab):
                self.grant(tab, view=True)
                self.grant("whatsapp_transaction", view=True)
                self.assertFalse(user_can(self.user, tab, "whatsapp"))
                self.grant("whatsapp_transaction", add=True)
                self.assertTrue(user_can(self.user, tab, "whatsapp"))

    def test_a_registers_own_tick_decides_either_way(self):
        self.grant("whatsapp_transaction", add=True)
        self.grant("bird_sale_list", view=True, whatsapp=False)
        self.grant("chick_sale_list", view=True)
        self.assertFalse(user_can(self.user, "bird_sale_list", "whatsapp"))
        self.assertTrue(user_can(self.user, "chick_sale_list", "whatsapp"))
        GroupTabPermission.objects.filter(
            group=self.group, tab_code="whatsapp_transaction").delete()
        self.grant("bird_sale_list", view=True, whatsapp=True)
        self.assertTrue(user_can(self.user, "bird_sale_list", "whatsapp"))

    def test_another_role_can_still_give_it(self):
        self.grant("bird_sale_list", view=True, whatsapp=False)
        other = Group.objects.create(name="Sender")
        self.user.groups.add(other)
        self.grant("whatsapp_transaction", group=other, add=True)
        self.assertTrue(user_can(self.user, "bird_sale_list", "whatsapp"))

    def test_the_server_matches_the_document_to_its_register(self):
        self.grant("bird_sale_list", view=True, whatsapp=True)
        self.assertTrue(may_send_document(self.user, "bird_sale"))
        for module in ("sales", "dispatch", "purchase"):
            with self.subTest(module=module):
                self.assertFalse(may_send_document(self.user, module))

    def test_the_send_addresses_follow_it(self):
        self.grant("bird_sale_list", view=True, whatsapp=False)
        url = reverse("whatsapp_transaction_send")
        body = {"module": "bird_sale", "doc_id": 999999, "template_id": 999999}
        refused = self.client.post(url, body, content_type="application/json", **AJAX)
        self.assertEqual(refused.status_code, 403)
        preview = self.client.get(
            reverse("whatsapp_transaction_document"),
            {"module": "bird_sale", "doc_id": 999999}, **AJAX)
        self.assertEqual(preview.status_code, 403)
        self.grant("bird_sale_list", view=True, whatsapp=True)
        allowed = self.client.post(url, body, content_type="application/json", **AJAX)
        # Past the permission check: it now complains about the template.
        self.assertEqual(allowed.status_code, 400)

    def test_each_register_offers_its_button_by_its_own_tick(self):
        for tab in REGISTERS:
            with self.subTest(register=tab):
                GroupTabPermission.objects.filter(group=self.group).delete()
                self.grant(tab, view=True, whatsapp=False)
                self.assertFalse(
                    self.client.get(reverse(tab)).context["can_whatsapp_send"])
                self.grant(tab, view=True, whatsapp=True)
                self.assertTrue(
                    self.client.get(reverse(tab)).context["can_whatsapp_send"])


class SmsIsReadyTests(RoleTestCase):
    def test_no_sms_column_while_no_register_sends_sms(self):
        self.assertIn("whatsapp", matrix_columns())
        self.assertNotIn("sms", matrix_columns())

    def test_listing_a_register_is_all_it_takes(self):
        from unittest import mock

        screens = {"bird_sale_list": "bird_sale"}
        with mock.patch.dict(access.SEND_COLUMNS["sms"], {"screens": screens}):
            self.assertIn("sms", matrix_columns())
            self.grant("bird_sale_list", view=True)
            self.grant("sms_transaction", add=True)
            self.assertTrue(user_can(self.user, "bird_sale_list", "sms"))
            self.grant("bird_sale_list", view=True, sms=False)
            self.assertFalse(user_can(self.user, "bird_sale_list", "sms"))

    def test_saving_a_role_today_leaves_sms_unset(self):
        self.boss()
        self.client.post(reverse("user_groups"), {
            "group": self.group.id, "name": self.group.name,
            "perm_bird_sale_list_view": "on"})
        row = GroupTabPermission.objects.get(group=self.group, tab_code="bird_sale_list")
        self.assertIsNone(row.can_sms)
        self.assertIs(row.can_whatsapp, False)


class UploadColumnTests(RoleTestCase):
    def upload(self, url_name, *args):
        return self.client.post(
            reverse(url_name, args=args),
            {"file": SimpleUploadedFile("a.pdf", b"%PDF-1.4 probe", "application/pdf")},
            **AJAX)

    def refused_for_upload(self, response):
        return (response.status_code == 403
                and "Upload" in response.json().get("error", ""))

    def test_unset_follows_add_or_edit(self):
        for ticks, expected in ((dict(view=True), False), (dict(add=True), True),
                                (dict(edit=True), True)):
            with self.subTest(ticks=ticks):
                self.grant("bird_sale_list", **ticks)
                self.assertEqual(
                    user_can(self.user, "bird_sale_list", "upload"), expected)
        self.grant("bird_sale_list", add=True, edit=True, upload=False)
        self.assertFalse(user_can(self.user, "bird_sale_list", "upload"))

    def test_an_attachment_address_needs_it(self):
        self.grant("stock_transfer_list", view=True, add=True, edit=True, upload=False)
        self.assertTrue(self.refused_for_upload(
            self.upload("stock_transfer_attachments", 999999)))
        self.grant("stock_transfer_list", view=True, add=True, edit=True, upload=True)
        self.assertFalse(self.refused_for_upload(
            self.upload("stock_transfer_attachments", 999999)))

    def test_upload_alone_gives_nothing_new(self):
        """The screen still asks for Add. It looks the record up first, so
        the transfer has to be a real one for that check to be reached."""
        from django.utils import timezone

        from inventory.models import Item, ItemCategory, StockTransfer, Warehouse

        item = Item.objects.create(
            description="Tonic", category=ItemCategory.objects.create(name="Medicine"),
            valuation_method="Weighted Average", standard_cost_per_unit=40,
            usage="Consumed", source="Purchased", type="Raw Material",
            item_account="Expense")
        # Saved straight to the table: the stock rules are not what is on test.
        StockTransfer.objects.bulk_create([StockTransfer(
            date=timezone.localdate(), item=item, quantity=1,
            from_warehouse=Warehouse.objects.create(name="Main Store"),
            to_warehouse=Warehouse.objects.create(name="Second Store"))])
        transfer = StockTransfer.objects.get()
        self.grant("stock_transfer_list", view=True, upload=True)
        response = self.upload("stock_transfer_attachments", transfer.id)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(transfer.attachments.count(), 0)

    def test_a_linked_screen_needs_it_too(self):
        self.grant("coa", view=True, add=True, save=True, upload=False)
        self.assertTrue(self.refused_for_upload(self.upload("api_coa_import")))

    def test_the_company_logo_needs_it(self):
        """No permission check of its own was found on this one."""
        self.grant("company_profile", view=True)
        self.assertTrue(self.refused_for_upload(
            self.upload("company_profile_logo", 999999)))

    def test_a_form_saved_without_a_file_is_not_held_to_it(self):
        self.grant("payment_mode", view=True, add=True, upload=False)
        response = self.client.post(
            reverse("payment_mode_master_create"), '{"name": "No File"}',
            content_type="application/json", **AJAX)
        self.assertEqual(response.status_code, 201)

    def test_a_page_without_upload_says_so(self):
        self.grant("bird_sale_list", view=True)
        self.assertContains(self.client.get(reverse("bird_sale_list")),
                            'data-no-upload="1"')
        self.grant("bird_sale_list", view=True, add=True)
        self.assertNotContains(self.client.get(reverse("bird_sale_list")),
                               'data-no-upload="1"')
        # A screen that takes no files is never marked.
        self.grant("payment_mode", view=True)
        self.assertNotContains(self.client.get(reverse("payment_mode")),
                               'data-no-upload="1"')


class EveryScreenWithFilesTests(RoleTestCase):
    def test_screens_that_were_missed_once_offer_upload(self):
        from user.access import UPLOAD_TABS

        for tab in ("chicks_placement_list", "hatchery_master_list", "supplier"):
            with self.subTest(screen=tab):
                self.assertIn(tab, UPLOAD_TABS)

    def test_chicks_placement_hides_its_paperclip_without_upload(self):
        self.grant("chicks_placement_list", view=True, add=True, upload=False)
        self.assertContains(self.client.get(reverse("chicks_placement_list")),
                            'data-no-upload="1"')

    def test_its_attachments_travel_by_the_stock_transfer_address(self):
        from user.access import upload_tabs_for

        self.assertEqual(
            set(upload_tabs_for("stock_transfer_attachments")),
            {"stock_transfer_list", "chicks_placement_list"})


class MatrixEditorTests(RoleTestCase):
    def test_the_new_boxes_appear_only_where_they_do_something(self):
        self.boss()
        page, cells = self.matrix()
        self.assertTrue(cells[("bird_sale_list", "whatsapp")]["applies"])
        self.assertFalse(cells[("region", "whatsapp")]["applies"])
        self.assertTrue(cells[("stock_transfer_list", "upload")]["applies"])
        self.assertFalse(cells[("region", "upload")]["applies"])
        html = page.content.decode()
        self.assertIn('name="perm_bird_sale_list_whatsapp"', html)
        self.assertNotIn('name="perm_region_whatsapp"', html)
        self.assertIn("WhatsApp", html)
        self.assertNotIn('_sms"', html)

    def test_it_shows_what_applies_today_and_keeps_it_on_saving(self):
        self.grant("bird_sale_list", view=True, add=True)
        self.grant("whatsapp_transaction", add=True)
        self.boss()
        _page, cells = self.matrix()
        self.assertTrue(cells[("bird_sale_list", "whatsapp")]["checked"])
        self.assertTrue(cells[("bird_sale_list", "upload")]["checked"])
        self.assertFalse(cells[("chick_sale_list", "whatsapp")]["checked"])

    def test_a_row_that_takes_no_files_stores_nothing_for_upload(self):
        self.boss()
        self.client.post(reverse("user_groups"), {
            "group": self.group.id, "name": self.group.name,
            "perm_region_view": "on"})
        row = GroupTabPermission.objects.get(group=self.group, tab_code="region")
        self.assertEqual((row.can_upload, row.can_whatsapp), (None, None))
