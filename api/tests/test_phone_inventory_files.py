"""The phone's Upload on the five inventory registers: the same file endpoint the Sales and
Purchase lists have, answered by the website's own attachment view."""
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from user.services import mobile_access
from user.models import GroupTabPermission
from user.tests.test_record_reach import ReachTestCase

REGISTERS = {
    "stock-transfers": "stock_transfer_list",
    "medicine-transfers": "medicine_transfer_list",
    "adjustments": "inventory_adjustment_list",
    "stock-issues": "stock_issue_list",
    "stock-receives": "stock_receive_list",
}


class InventoryFileTests(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)

    def grant(self, tab, *actions):
        GroupTabPermission.objects.filter(group=self.role, tab_code=tab).delete()
        if actions:
            GroupTabPermission.objects.create(
                group=self.role, tab_code=tab, **{"can_%s" % a: True for a in actions})
        cache.clear()

    def upload(self, register, pk=999999):
        return self.phone.post(
            f"/api/v1/inventory/{register}/{pk}/attachments",
            {"files": SimpleUploadedFile("slip.jpg", b"\xff\xd8\xff", content_type="image/jpeg")},
            format="multipart")

    def test_the_endpoint_exists_and_answers_for_a_record_that_is_not_there(self):
        for register, tab in REGISTERS.items():
            self.grant(tab, "view", "add", "upload")
            self.assertEqual(self.upload(register).status_code, 404, register)

    def test_without_add_it_is_refused(self):
        for register, tab in REGISTERS.items():
            self.grant(tab, "view")
            self.assertEqual(self.upload(register).status_code, 403, register)

    def test_every_register_offers_upload_on_mobile_access(self):
        for register, tab in REGISTERS.items():
            self.assertIn("upload", mobile_access.screen_actions(tab), register)
