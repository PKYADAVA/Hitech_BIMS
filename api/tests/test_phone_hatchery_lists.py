"""The phone's hatchery lists: the web columns, files and data limits."""
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from account.models import ChartOfAccount
from hatchery.models import (ChickSale, ChickSaleItem, ChickSaleReceipt, DeliveryChallan,
                             DeliveryChallanItem, EggGrading, EggGradingHatchItem,
                             EggPurchase, EggPurchaseItem, HatchEntry, TraySetting)
from hatchery_master.models import Hatchery
from purchase.models import Supplier
from sales.models import Customer
from user.models import GroupTabPermission
from user.services import mobile_access
from user.tests.test_record_reach import ReachTestCase

BASE = "/api/v1/hatchery/"
REGISTERS = {
    "egg-purchases": "egg_purchase_list",
    "egg-gradings": "egg_grading_list",
    "tray-settings": "tray_set_list",
    "hatch-entries": "hatch_entry_list",
    "delivery-challans": "delivery_challan_list",
    "chick-sales": "chick_sale_list",
    "chick-sale-receipts": "chick_sale_receipt_list",
}


class HatcheryListTestCase(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)
        account = ChartOfAccount.objects.get_or_create(
            code="1002", defaults={"description": "Bank", "type": "Asset"})[0]
        supplier = Supplier.objects.create(name="Breeder Farm")
        customer = Customer.objects.create(name="Metro Poultry")
        store = self.site["A"]["store"]
        day = self.today

        purchase = EggPurchase.objects.create(date=day, supplier=supplier, warehouse=store,
                                              dc_no="DC-7")
        EggPurchaseItem.objects.create(egg_purchase=purchase, item=self.item,
                                       rcv_qty=Decimal("100"))
        grading = EggGrading.objects.create(
            date=day, storage_location=store, supplier=supplier, purchase_invoice=purchase,
            item=self.item, quantity=Decimal("100"))
        EggGradingHatchItem.objects.create(egg_grading=grading, hatch_item=self.item,
                                           quantity=Decimal("90"))
        hatchery = Hatchery.objects.create(hatchery_name="North Hatchery",
                                           operation_type="Own")
        tray = TraySetting.objects.create(hatchery=hatchery, grading=grading,
                                          setting_date=day, hatch_date=day + timedelta(days=21))
        entry = HatchEntry.objects.create(tray_setting=tray)
        challan = DeliveryChallan.objects.create(date=day, customer=customer, warehouse=store,
                                                 vehicle_no="UP53 1111")
        DeliveryChallanItem.objects.create(challan=challan, item=self.item,
                                           quantity=Decimal("10"), price=Decimal("5"))
        sale = ChickSale.objects.create(date=day, customer=customer, warehouse=store,
                                        delivery_challan=challan)
        ChickSaleItem.objects.create(sale=sale, item=self.item)
        receipt = ChickSaleReceipt.objects.create(
            date=day, customer=customer, location=store, receipt_account=account,
            amount=Decimal("500"))
        self.records = {
            "egg-purchases": purchase, "egg-gradings": grading, "tray-settings": tray,
            "hatch-entries": entry, "delivery-challans": challan, "chick-sales": sale,
            "chick-sale-receipts": receipt,
        }

    def rows(self, register, **params):
        response = self.phone.get(f"{BASE}{register}/", params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["data"]

    def row(self, register):
        return next(r for r in self.rows(register) if r["id"] == self.records[register].id)


class ColumnTests(HatcheryListTestCase):
    def test_every_list_carries_its_web_columns(self):
        columns = {
            "egg-purchases": ["supplier_label", "item_names", "net_quantity", "net_rate",
                              "net_amount", "warehouse_label"],
            "egg-gradings": ["item_code", "hatch_egg_summary", "storage_location_label"],
            "tray-settings": ["hatchery_name", "grading_no", "total_eggs", "total_eggs_set",
                              "total_expected_chicks"],
            "hatch-entries": ["hatchery_name", "setting_date", "shown_hatch_date"],
            "delivery-challans": ["customer_label", "total_quantity", "total_amount"],
            "chick-sales": ["customer_label", "dc_no", "item_names", "total_sale_qty",
                            "warehouse_label"],
            "chick-sale-receipts": ["customer_label", "receipt_account_label", "amount"],
        }
        for register, names in columns.items():
            row = self.row(register)
            for name in names:
                self.assertTrue(row.get(name) not in (None, ""), (register, name, row))
            self.assertEqual(row["files"], [], register)
        self.assertIn("(90", self.row("egg-gradings")["hatch_egg_summary"])
        self.assertEqual(self.row("chick-sales")["dc_no"],
                         self.records["delivery-challans"].challan_no)

    def test_a_hatch_entry_without_its_own_date_is_found_by_the_tray_sets(self):
        entry = self.records["hatch-entries"]
        HatchEntry.objects.filter(pk=entry.pk).update(hatch_date=None)
        due = (self.today + timedelta(days=21)).isoformat()
        ids = [r["id"] for r in self.rows("hatch-entries", hatch_date__gte=due,
                                          hatch_date__lte=due)]
        self.assertEqual(ids, [entry.id])
        later = (self.today + timedelta(days=22)).isoformat()
        self.assertEqual(self.rows("hatch-entries", hatch_date__gte=later), [])


class ReachTests(HatcheryListTestCase):
    def test_egg_grading_is_held_to_the_users_warehouse(self):
        record = self.records["egg-gradings"]
        self.limit("warehouse", "B")
        cache.clear()
        self.assertEqual(self.rows("egg-gradings"), [])
        self.assertEqual(self.phone.get(f"{BASE}egg-gradings/{record.id}/").status_code, 404)
        self.limit("warehouse", "A")
        cache.clear()
        self.assertEqual([r["id"] for r in self.rows("egg-gradings")], [record.id])


class FileTests(HatcheryListTestCase):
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
                self.assertEqual(len(self.row(register)["files"]), 1, register)

    def test_without_add_it_is_refused(self):
        for register, tab in REGISTERS.items():
            self.grant(tab, "view")
            self.assertEqual(self.upload(register).status_code, 403, register)
            self.assertEqual(self.records[register].attachments.count(), 0, register)

    def test_every_screen_offers_upload_on_mobile_access(self):
        for register, tab in REGISTERS.items():
            self.assertIn("upload", mobile_access.screen_actions(tab), register)
