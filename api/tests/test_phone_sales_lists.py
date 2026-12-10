"""The phone's sales lists: the web's own columns, files and data limits."""
import shutil
import tempfile
from decimal import Decimal

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from account.models import ChartOfAccount
from sales.models import (Customer, CustomerCreditNote, CustomerDebitNote, SalesInvoice,
                          SalesInvoiceItem, SalesReceipt)
from user.models import GroupTabPermission
from user.services import mobile_access
from user.tests.test_record_reach import ReachTestCase

BASE = "/api/v1/sales/"
REGISTERS = {
    "invoices": "sales_invoice_list",
    "receipts": "sales_receipt_list",
    "customer-debit-notes": "customer_debit_note_list",
    "customer-credit-notes": "customer_credit_note_list",
}


class SalesListTestCase(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)
        account = ChartOfAccount.objects.get_or_create(
            code="1002", defaults={"description": "Bank", "type": "Asset"})[0]
        customer = Customer.objects.create(name="Metro Traders")
        store = self.site["A"]["store"]
        day = self.today

        invoice = SalesInvoice.objects.create(
            date=day, customer=customer, branch=store, reference_no="R-1",
            net_amount=Decimal("400"))
        SalesInvoiceItem.objects.create(
            invoice=invoice, item=self.item, quantity=Decimal("10"), rate=Decimal("40"))
        receipt = SalesReceipt.objects.create(
            date=day, customer=customer, location=store, mode="Cash",
            receipt_account=account, amount=Decimal("300"))
        note = dict(date=day, customer=customer, account=account, sector=store,
                    amount=Decimal("50"), against_bill="B-1")
        self.records = {
            "invoices": invoice, "receipts": receipt,
            "customer-debit-notes": CustomerDebitNote.objects.create(**note),
            "customer-credit-notes": CustomerCreditNote.objects.create(**note),
        }

    def rows(self, register, **params):
        response = self.phone.get(f"{BASE}{register}/", params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["data"]


class ColumnTests(SalesListTestCase):
    def test_every_list_carries_the_web_columns(self):
        note = ["customer_name", "account_name", "sector_name", "against_bill", "amount"]
        columns = {
            "invoices": ["invoice_no", "transaction_type", "customer_name", "reference_no",
                         "total_items", "net_amount"],
            "receipts": ["customer_name", "mode", "receipt_account_name", "amount"],
            "customer-debit-notes": note,
            "customer-credit-notes": note,
        }
        for register, names in columns.items():
            [row] = self.rows(register)
            for name in names:
                self.assertTrue(row.get(name) not in (None, ""), (register, name, row))
            self.assertEqual(row["files"], [], register)

    def test_each_list_is_searched_by_customer(self):
        for register, record in self.records.items():
            self.assertEqual([r["id"] for r in self.rows(register, search="Metro")],
                             [record.id], register)
            self.assertEqual(self.rows(register, search="Nobody"), [], register)


class ReachTests(SalesListTestCase):
    def test_every_list_is_held_to_the_users_warehouse(self):
        for register, record in self.records.items():
            self.limit("warehouse", "B")
            cache.clear()
            self.assertEqual(self.rows(register), [], register)
            self.assertEqual(self.phone.get(f"{BASE}{register}/{record.id}/").status_code,
                             404, register)
            self.limit("warehouse", "A")
            cache.clear()
            self.assertEqual([r["id"] for r in self.rows(register)], [record.id], register)


class FileTests(SalesListTestCase):
    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)

    def grant(self, tab, *actions):
        GroupTabPermission.objects.filter(group=self.role, tab_code=tab).delete()
        GroupTabPermission.objects.create(
            group=self.role, tab_code=tab, **{"can_%s" % a: True for a in actions})
        cache.clear()

    def upload(self, register):
        return self.phone.post(
            f"{BASE}{register}/{self.records[register].id}/attachments",
            {"files": SimpleUploadedFile("slip.jpg", b"\xff\xd8\xff",
                                         content_type="image/jpeg")}, format="multipart")

    def test_a_file_is_added_and_shows_on_every_list(self):
        for register, tab in REGISTERS.items():
            self.grant(tab, "view", "add", "upload")
            with self.settings(MEDIA_ROOT=self.media):
                response = self.upload(register)
                self.assertEqual(response.status_code, 201, (register, response.content))
                [row] = self.rows(register)
                self.assertEqual(len(row["files"]), 1, register)

    def test_without_add_it_is_refused(self):
        for register, tab in REGISTERS.items():
            self.grant(tab, "view")
            self.assertEqual(self.upload(register).status_code, 403, register)
            self.assertEqual(self.records[register].attachments.count(), 0, register)

    def test_a_record_out_of_reach_takes_no_file(self):
        self.limit("warehouse", "B")
        for register, tab in REGISTERS.items():
            self.grant(tab, "view", "add", "upload")
            with self.settings(MEDIA_ROOT=self.media):
                self.assertIn(self.upload(register).status_code, (403, 404), register)
            self.assertEqual(self.records[register].attachments.count(), 0, register)

    def test_every_screen_offers_upload_on_mobile_access(self):
        for register, tab in REGISTERS.items():
            self.assertIn("upload", mobile_access.screen_actions(tab), register)
