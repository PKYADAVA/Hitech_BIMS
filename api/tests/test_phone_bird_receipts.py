"""The phone's Bird Receipt list: what the web list shows, filters, proof files and WhatsApp."""
from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework.test import APIClient

from account.models import ChartOfAccount
from broiler.models import BirdSaleReceipt
from inventory.models import Warehouse
from sales.models import Customer
from user.access import user_can
from user.models import GroupTabPermission
from user.services import mobile_access
from user.tests.test_record_reach import ReachTestCase

URL = "/api/v1/broiler/bird-sale-receipts/"


class ReceiptTestCase(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)
        self.store = Warehouse.objects.create(name="Main Store")
        self.account = ChartOfAccount.objects.first() or ChartOfAccount.objects.create(
            code="1002", description="Bank")
        self.customer = Customer.objects.create(name="Rama Traders")
        self.receipt = self.make(amount="500", reference_no="UTR99")

    def make(self, **extra):
        values = dict(date=self.today, location=self.store, sale_type="customer",
                      customer=self.customer, mode="Cash", receipt_account=self.account,
                      amount=Decimal(str(extra.pop("amount", "100"))))
        values.update(extra)
        return BirdSaleReceipt.objects.create(**values)

    def rows(self, **params):
        response = self.phone.get(URL, params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["data"]

    def grant(self, *actions):
        """Exactly these rights on the receipt list; the test role starts with most of them."""
        GroupTabPermission.objects.filter(
            group=self.role, tab_code__in=["bird_sale_receipt_list", "whatsapp_transaction"]).delete()
        GroupTabPermission.objects.create(
            group=self.role, tab_code="bird_sale_receipt_list",
            **{"can_%s" % a: True for a in actions})
        cache.clear()


class ListTests(ReceiptTestCase):
    def setUp(self):
        super().setUp()
        self.grant("view")

    def test_a_row_carries_the_web_columns(self):
        [row] = self.rows()
        self.assertEqual(row["location_label"], "Main Store")
        self.assertIn("Rama Traders", row["customer_label"])
        self.assertTrue(row["receipt_account_label"])
        self.assertRegex(row["balance"], r"^[\d,]+\.\d\d (Dr|Cr)$")
        self.assertEqual(row["files"], [])

    def test_dates_warehouse_and_search_are_answered_by_the_server(self):
        other = Warehouse.objects.create(name="Other Store")
        old = self.make(date=self.today - timedelta(days=40), location=other)
        recent = (self.today - timedelta(days=6)).isoformat()
        self.assertEqual([r["id"] for r in self.rows(from_date=recent)], [self.receipt.id])
        self.assertEqual([r["id"] for r in self.rows(warehouse=other.id)], [old.id])
        self.assertEqual([r["id"] for r in self.rows(search="UTR99")], [self.receipt.id])

    def test_the_filter_offers_years_and_warehouses(self):
        data = self.phone.get("/api/v1/broiler/bird-receipt-filters").json()["data"]
        self.assertIn("years", data)
        self.assertIn({"id": self.store.id, "name": "Main Store"}, data["places"]["warehouse"])


class FileTests(ReceiptTestCase):
    def url(self):
        return f"{URL}{self.receipt.id}/attachments"

    def upload(self):
        return self.phone.post(self.url(), {"files": SimpleUploadedFile(
            "slip.jpg", b"\xff\xd8\xff", content_type="image/jpeg")}, format="multipart")

    def test_proof_is_added_and_shows_on_the_row(self):
        self.grant("view", "add", "upload")
        with self.settings(MEDIA_ROOT=self.media):
            response = self.upload()
            self.assertEqual(response.status_code, 201, response.content)
            [filed] = self.phone.get(self.url()).json()["data"]
            self.assertTrue(filed["name"].startswith("slip"))
            [row] = self.rows()
            self.assertEqual(len(row["files"]), 1)

    def test_without_add_it_is_refused(self):
        self.grant("view")
        self.assertEqual(self.upload().status_code, 403)
        self.assertEqual(self.receipt.attachments.count(), 0)

    def setUp(self):
        super().setUp()
        import shutil
        import tempfile

        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)


@override_settings(WHATSAPP_ENABLED=True, WHATSAPP_MOCK=True)
class WhatsappAndRegistryTests(ReceiptTestCase):
    def test_the_button_follows_the_web_tick(self):
        url = f"/api/v1/whatsapp/document/bird_receipt/{self.receipt.id}"
        self.grant("view")
        self.assertEqual(self.phone.get(url).status_code, 403)
        self.grant("whatsapp")
        self.assertTrue(user_can(self.user, "bird_sale_receipt_list", "whatsapp"))
        response = self.phone.get(url)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["data"]["document"]["doc_no"], self.receipt.receipt_no)

    def test_the_receipt_screen_offers_upload_on_mobile_access(self):
        self.assertIn("upload", mobile_access.screen_actions("bird_sale_receipt_list"))
