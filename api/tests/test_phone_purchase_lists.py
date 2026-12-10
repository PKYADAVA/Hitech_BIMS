"""The phone's purchase lists: the web's own columns, filters, files and data limits."""
import shutil
import tempfile
from decimal import Decimal

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from account.models import ChartOfAccount
from purchase.models import (ChicksPurchase, CreditNote, DebitNote, GeneralPurchase,
                             GeneralPurchaseItem, SupplierPayment, SupplierPaymentLine,
                             Supplier)
from user.models import GroupTabPermission
from user.services import mobile_access
from user.tests.test_record_reach import ReachTestCase

BASE = "/api/v1/purchase/"
REGISTERS = {
    "general-purchases": "general_purchase_list",
    "chicks-purchases": "chicks_purchase_list",
    "supplier-payments": "payment_list",
    "debit-notes": "debit_note_list",
    "credit-notes": "credit_note_list",
}


class PurchaseListTestCase(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)
        account = ChartOfAccount.objects.get_or_create(
            code="1002", defaults={"description": "Bank", "type": "Asset"})[0]
        supplier = Supplier.objects.create(name="Agro Feeds")
        store = self.site["A"]["store"]
        day = self.today

        general = GeneralPurchase.objects.create(
            date=day, supplier=supplier, bill_no="B-1", vehicle_no="UP53 1111")
        GeneralPurchaseItem.objects.create(
            purchase=general, item=self.item, farm_warehouse=store,
            sent_qty=Decimal("10"), rcv_qty=Decimal("10"), rate=Decimal("40"))
        chicks = ChicksPurchase.objects.create(
            date=day, supplier=supplier, item=self.item, bill_no="B-2")
        payment = SupplierPayment.objects.create(date=day, location=store)
        SupplierPaymentLine.objects.create(
            payment=payment, supplier=supplier, pay_account=account, mode="Cash",
            amount=Decimal("300"))
        note = dict(date=day, supplier=supplier, account=account, sector=store,
                    amount=Decimal("50"), against_bill="B-1")
        self.records = {
            "general-purchases": general, "chicks-purchases": chicks,
            "supplier-payments": payment,
            "debit-notes": DebitNote.objects.create(**note),
            "credit-notes": CreditNote.objects.create(**note),
        }

    def rows(self, register, **params):
        response = self.phone.get(f"{BASE}{register}/", params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["data"]


class ColumnTests(PurchaseListTestCase):
    def test_every_list_carries_the_web_columns(self):
        columns = {
            "general-purchases": ["supplier_name", "item_names", "quantity", "avg_rate",
                                  "net_amount", "farm_warehouse_names", "vehicle_no"],
            "chicks-purchases": ["supplier_name", "item_name", "bill_no"],
            "supplier-payments": ["supplier_name", "mode", "method", "amount"],
            "debit-notes": ["supplier_name", "account_name", "sector_name", "against_bill"],
            "credit-notes": ["supplier_name", "account_name", "sector_name", "against_bill"],
        }
        for register, names in columns.items():
            [row] = self.rows(register)
            for name in names:
                self.assertTrue(row.get(name) not in (None, ""), (register, name, row))
            self.assertEqual(row["files"], [], register)

    def test_general_purchase_filters_by_category_warehouse_and_search(self):
        record = self.records["general-purchases"]
        for params in ({"category": self.item.category_id},
                       {"warehouse": self.site["A"]["store"].id}, {"search": "Agro"}):
            self.assertEqual([r["id"] for r in self.rows("general-purchases", **params)],
                             [record.id], params)
        self.assertEqual(self.rows("general-purchases",
                                   warehouse=self.site["B"]["store"].id), [])
        data = self.phone.get(f"{BASE}general-purchase-filters").json()["data"]
        self.assertEqual(set(data["places"]), {"category", "warehouse"})

    def test_a_note_can_still_be_edited_from_the_phone(self):
        note = self.records["debit-notes"]
        response = self.phone.patch(f"{BASE}debit-notes/{note.id}/", {"amount": "75"},
                                    format="json")
        self.assertEqual(response.status_code, 200, response.content)
        note.refresh_from_db()
        self.assertEqual(note.amount, Decimal("75"))


class ReachTests(PurchaseListTestCase):
    def test_notes_are_held_to_the_users_warehouse(self):
        for register in ("debit-notes", "credit-notes"):
            record = self.records[register]
            self.limit("warehouse", "B")
            cache.clear()
            self.assertEqual(self.rows(register), [], register)
            self.assertEqual(self.phone.get(f"{BASE}{register}/{record.id}/").status_code,
                             404, register)
            self.limit("warehouse", "A")
            cache.clear()
            self.assertEqual([r["id"] for r in self.rows(register)], [record.id], register)


class FileTests(PurchaseListTestCase):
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

    def test_every_screen_offers_upload_on_mobile_access(self):
        for register, tab in REGISTERS.items():
            self.assertIn("upload", mobile_access.screen_actions(tab), register)
