"""The phone's Chicks Purchase and Sales Invoice carry what the web forms carry.

Both used to send a handful of boxes, and both web helpers read a box that was not
sent as one that was emptied — so editing on the phone blanked the vehicle, the
payment, the TDS or the GSTIN somebody had typed on the website.  The payloads
here are shaped as ``mobile/src/config/documents.ts`` builds them.
"""
import io
import shutil
import tempfile
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from PIL import Image
from rest_framework.test import APIClient

from broiler.models import Branch, BroilerBatch, BroilerFarm, Farmer, Region, Supervisor
from hatchery.models import EggGrading, EggPurchase, TraySetting
from hatchery_master.models import Hatchery, Setter
from hr.models import Employee, Group
from inventory.models import Item, ItemCategory, ItemPriceList, StockTransfer, Warehouse
from purchase.models import ChicksPurchase, Supplier
from sales.models import Customer, SalesInvoice

CHICKS = "/api/v1/purchase/chicks-purchases/save"
INVOICES = "/api/v1/sales/invoices/save"


class PhoneDocumentTests(TestCase):
    def setUp(self):
        self.phone = APIClient()
        self.phone.force_authenticate(get_user_model().objects.create_superuser(
            "docs", "d@x.com", "Str0ngPass!"))
        self.day = date(2026, 8, 22)
        self.store = Warehouse.objects.create(name="Akbarpur Warehouse")
        self.chicks = Item.objects.create(
            item_code="DOC-0001", description="Day Old Chicks", standard_cost_per_unit=0,
            category=ItemCategory.objects.create(name="Day Old Chicks"))
        ItemPriceList.objects.create(item=self.chicks, price=Decimal("38"),
                                     effective_date=self.day - timedelta(days=30))
        self.supplier = Supplier.objects.create(name="Venky's Hatchery")
        self.customer = Customer.objects.create(name="A Trader", address="12 Market Road")

    def send(self, url, body, pk=None, expect=201):
        call = self.phone.put if pk else self.phone.post
        response = call("%s/%d" % (url, pk) if pk else url, body, format="json")
        self.assertEqual(response.status_code, expect, response.content)
        return response

    def farm(self):
        region = Region.objects.create(description="East")
        branch = Branch.objects.create(branch_name="Akbarpur", region=region, prefix="AKB")
        farm = BroilerFarm.objects.create(
            branch=branch, supervisor=Supervisor.objects.create(branch=branch, name="R. Verma"),
            farmer=Farmer.objects.create(farmer_name="S. Yadav"), region="East", line="L1",
            farm_name="Green Valley Farm", farm_capacity=9000)
        return farm, BroilerBatch.objects.create(broiler_farm=farm, start_date=self.day)

    def bill(self, **extra):
        body = {
            "date": self.day.isoformat(), "supplier": self.supplier.id, "item": self.chicks.id,
            "bill_no": "VH-9", "vehicle_no": "UP53 AB 1", "driver_name": "Ram",
            "payment_mode": "pay_later", "bag_type": "Loose", "no_of_bags": "3",
            "batch_no": "L7", "expiry_date": "2026-09-01", "tds_applicable": "on",
            "tds_code": "194Q", "tds_amount": "10", "other_charges_type": "Deduct",
            "other_charges_amount": "5", "remarks": "from the phone",
            "items": [{"sent_qty": "1000", "free_percent": "2", "rate": "36",
                       "farm_warehouse": self.store.id}],
        }
        body.update(extra)
        return body

    def test_every_chicks_purchase_box_is_saved_and_reads_back(self):
        pk = self.send(CHICKS, self.bill()).json()["data"]["id"]
        saved = ChicksPurchase.objects.get(pk=pk)
        self.assertEqual(
            (saved.vehicle_no, saved.bag_type, saved.batch_no, str(saved.expiry_date),
             saved.tds_applicable, saved.tds_amount, saved.other_charges_type),
            ("UP53 AB 1", "Loose", "L7", "2026-09-01", True, Decimal("10"), "Deduct"))
        self.assertEqual(saved.items.get().free_percent, Decimal("2"))
        loaded = self.phone.get("%s/%d" % (CHICKS, pk)).json()["data"]
        self.assertEqual((loaded["header"]["tds_applicable"], loaded["header"]["driver_name"]),
                         ("on", "Ram"))
        self.assertEqual((loaded["items"][0]["dest_type"], loaded["items"][0]["dest_id"]),
                         ("warehouse", str(self.store.id)))

    def test_a_farm_line_from_the_phone_places_the_chicks(self):
        farm, batch = self.farm()
        self.send(CHICKS, self.bill(items=[{
            "sent_qty": "1000", "free_percent": "0", "rate": "36", "farm": str(farm.id),
            "farm_warehouse": str(self.store.id), "farm_batch": str(batch.id)}]))
        self.assertEqual(StockTransfer.objects.get(to_farm=farm).to_batch_id, batch.id)
        pk = ChicksPurchase.objects.get().id
        [line] = self.phone.get("%s/%d" % (CHICKS, pk)).json()["data"]["items"]
        self.assertEqual(
            (line["dest_type"], line["dest_id"], line["dest_batch"], line["via"]),
            ("farm", str(farm.id), str(batch.id), str(self.store.id)))

    def test_an_edit_keeps_what_the_phone_did_not_send(self):
        pk = self.send(CHICKS, self.bill()).json()["data"]["id"]
        self.send(CHICKS, {"date": self.day.isoformat(), "supplier": self.supplier.id,
                           "item": self.chicks.id, "remarks": "Changed",
                           "items": [{"sent_qty": "900", "free_percent": "2", "rate": "36",
                                      "farm_warehouse": self.store.id}]}, pk=pk)
        saved = ChicksPurchase.objects.get(pk=pk)
        self.assertEqual((saved.vehicle_no, saved.tds_applicable, saved.bill_no, saved.remarks),
                         ("UP53 AB 1", True, "VH-9", "Changed"))

    def test_an_emptied_box_is_still_emptied(self):
        pk = self.send(CHICKS, self.bill()).json()["data"]["id"]
        self.send(CHICKS, self.bill(vehicle_no="", tds_applicable="", expiry_date=None), pk=pk)
        saved = ChicksPurchase.objects.get(pk=pk)
        self.assertEqual((saved.vehicle_no, saved.tds_applicable, saved.expiry_date),
                         ("", False, None))

    def test_an_older_app_may_not_flatten_a_farm_bill(self):
        farm, batch = self.farm()
        pk = self.send(CHICKS, self.bill(items=[{
            "sent_qty": "1000", "rate": "36", "farm": str(farm.id), "free_percent": "0",
            "farm_warehouse": str(self.store.id), "farm_batch": str(batch.id)}])).json()["data"]["id"]
        self.send(CHICKS, self.bill(items=[{"sent_qty": "1000", "rate": "36",
                                            "farm_warehouse": self.store.id}]), pk=pk, expect=400)
        self.assertTrue(StockTransfer.objects.filter(to_farm=farm).exists())

    def invoice(self, **extra):
        body = {
            "transaction_type": "Sales Invoice", "date": self.day.isoformat(),
            "customer": self.customer.id, "reference_no": "PO-1", "reference_date": "2026-08-20",
            "gstin": "09ABCDE1234F1Z5", "transportation": "Road", "eway_bill_no": "EW-1",
            "branch": self.store.id, "sales_person": "Asha", "payment_terms": "15 days",
            "due_date": "2026-09-06", "print_bank_details": "on",
            "items": [{"item": self.chicks.id, "quantity": "10", "rate": "40"}],
        }
        body.update(extra)
        return body

    def test_every_invoice_box_is_saved_and_survives_a_short_edit(self):
        pk = self.send(INVOICES, self.invoice()).json()["data"]["id"]
        saved = SalesInvoice.objects.get(pk=pk)
        self.assertEqual(
            (saved.gstin, str(saved.reference_date), saved.branch_id, saved.sales_person,
             str(saved.due_date), saved.print_bank_details, saved.billing_address,
             saved.shipping_address),
            ("09ABCDE1234F1Z5", "2026-08-20", self.store.id, "Asha", "2026-09-06", True,
             "12 Market Road", "12 Market Road"))
        # What the app already on people's phones sends.
        self.send(INVOICES, {"date": self.day.isoformat(), "customer": self.customer.id,
                             "remarks": "Changed",
                             "items": [{"item": self.chicks.id, "quantity": "9", "rate": "40"}]},
                  pk=pk)
        saved.refresh_from_db()
        self.assertEqual(
            (saved.gstin, saved.sales_person, saved.print_bank_details, saved.remarks),
            ("09ABCDE1234F1Z5", "Asha", True, "Changed"))


class PhoneRowFormTests(TestCase):
    """Egg Grading and Tray Setting carry their rows, as the web grids do."""

    def setUp(self):
        self.phone = APIClient()
        self.phone.force_authenticate(get_user_model().objects.create_superuser(
            "rows", "r@x.com", "Str0ngPass!"))
        self.day = date(2026, 8, 22)
        self.store = Warehouse.objects.create(name="Egg Room")
        self.supplier = Supplier.objects.create(name="Breeder Farm")
        category = ItemCategory.objects.create(name="Hatching Eggs")
        self.eggs, self.grade_a = [Item.objects.create(
            item_code=code, description=code, category=category, standard_cost_per_unit=0)
            for code in ("EGG-1", "EGG-A")]
        self.invoice = EggPurchase.objects.create(
            date=self.day, supplier=self.supplier, warehouse=self.store)

    def send(self, path, body, pk=None, expect=201):
        url = "/api/v1/%s" % path + ("/%d" % pk if pk else "")
        response = (self.phone.put if pk else self.phone.post)(url, body, format="json")
        self.assertEqual(response.status_code, 200 if pk and expect == 201 else expect,
                         response.content)
        return response.json().get("data")

    def grading(self):
        return {"date": self.day.isoformat(), "storage_location": self.store.id,
                "supplier": self.supplier.id, "item": self.eggs.id,
                "purchase_invoice": self.invoice.id, "quantity": "1000", "broken_eggs": "5",
                "hatch_items": [{"hatch_item": self.grade_a.id, "quantity": "990"}]}

    def test_an_egg_grading_keeps_its_hatch_items(self):
        pk = self.send("hatchery/egg-gradings/save", self.grading())["id"]
        self.assertEqual(EggGrading.objects.get(pk=pk).hatch_items.get().quantity, Decimal("990"))
        loaded = self.phone.get("/api/v1/hatchery/egg-gradings/save/%d" % pk).json()["data"]
        self.assertEqual(loaded["items"], [{"hatch_item": str(self.grade_a.id), "quantity": "990.00"}])
        self.send("hatchery/egg-gradings/save", dict(self.grading(), hatch_items=[]), pk=pk)
        self.assertFalse(EggGrading.objects.get(pk=pk).hatch_items.exists())

    def test_a_tray_setting_needs_a_setter_line_and_keeps_it(self):
        grading = self.send("hatchery/egg-gradings/save", self.grading())["id"]
        hatchery = Hatchery.objects.create(hatchery_name="Main")
        setter = Setter.objects.create(hatchery=hatchery, setter_no="S1", capacity=5000)
        body = {"hatchery": hatchery.id, "grading": grading, "setting_date": self.day.isoformat(),
                "transfer_date": None, "hatch_date": None, "setting_time": "09:30",
                "loaded_by": "Asha", "lines": []}
        self.send("hatchery/tray-settings/save", body, expect=400)
        self.assertFalse(TraySetting.objects.exists())
        body["lines"] = [{"setter": setter.id, "no_trays": "10", "tray_size": "90",
                          "total_eggs": "900", "eggs_set": "900", "expected_chicks": "700"}]
        pk = self.send("hatchery/tray-settings/save", body)["id"]
        saved = TraySetting.objects.get(pk=pk)
        self.assertEqual((str(saved.hatch_date), saved.lines.get().eggs_set),
                         ("2026-09-12", Decimal("900")))
        loaded = self.phone.get("/api/v1/hatchery/tray-settings/save/%d" % pk).json()["data"]
        self.assertEqual((loaded["header"]["setting_time"], loaded["items"][0]["no_trays"]),
                         ("09:30", "10"))

    def test_a_group_takes_its_branch_employees(self):
        employee = Employee.objects.create(full_name="Ravi", warehouse=self.store)
        elsewhere = Employee.objects.create(
            full_name="Mina", warehouse=Warehouse.objects.create(name="Other"))
        body = {"name": "Night shift", "warehouse": self.store.id}
        self.send("hr/groups/", dict(body, employees=[elsewhere.id]), expect=400)
        pk = self.send("hr/groups/", dict(body, employees=[employee.id]))["id"]
        self.assertEqual(list(Group.objects.get(pk=pk).employees.all()), [employee])
        self.phone.patch("/api/v1/hr/groups/%d/" % pk, {"employees": []}, format="json")
        self.assertFalse(Group.objects.get(pk=pk).employees.exists())

    def test_a_supervisor_is_copied_from_the_employee(self):
        branch = Branch.objects.create(
            branch_name="East", prefix="EST", region=Region.objects.create(description="R"))
        employee = Employee.objects.create(full_name="Ravi", correspondence_address="Lane 2")
        self.send("broiler/supervisors/", {"branch": branch.id}, expect=400)
        pk = self.send("broiler/supervisors/", {"branch": branch.id, "employee": employee.id})["id"]
        saved = Supervisor.objects.get(pk=pk)
        self.assertEqual((saved.name, saved.address, saved.employee), ("Ravi", "Lane 2", employee))
        # The app already on phones types the name instead.
        self.send("broiler/supervisors/", {"branch": branch.id, "name": "Typed"})

    def test_a_farm_picture_is_filed_against_the_farm(self):
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, True)
        branch = Branch.objects.create(
            branch_name="West", prefix="WST", region=Region.objects.create(description="W"))
        farm = BroilerFarm.objects.create(
            branch=branch, supervisor=Supervisor.objects.create(branch=branch, name="S"),
            farmer=Farmer.objects.create(farmer_name="F"), region="W", line="L1",
            farm_name="Hill Farm", farm_capacity=100)
        picture = io.BytesIO()
        Image.new("RGB", (2, 2)).save(picture, format="PNG")
        with override_settings(MEDIA_ROOT=media):
            response = self.phone.patch(
                "/api/v1/broiler/farms/%d/" % farm.id,
                {"farm_picture": SimpleUploadedFile("shed.png", picture.getvalue(), "image/png")},
                format="multipart")
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(farm.images.count(), 1)
