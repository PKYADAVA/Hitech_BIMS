"""The fields the phone's forms now carry reach the ERP's own records.

The app's Customer, Supplier, Farm, Farmer, Delivery Challan, Chick Sale and Egg Purchase forms were
missing columns the web forms have. Each test here sends the new fields the way the app does — JSON,
or multipart when a file rides along — and reads them back from the model, so a field the server
silently drops, or refuses, fails here instead of on somebody's phone.
"""
import datetime
import io

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from PIL import Image

from broiler.models import Branch, BroilerFarm, Farmer, Region, Supervisor
from hatchery.models import ChickSale, DeliveryChallan, EggPurchase
from inventory.models import Warehouse
from purchase.models import Supplier
from sales.models import Customer

def image(name="scan.png"):
    """A genuine 2x2 PNG: the serializer checks image fields with Pillow."""
    buf = io.BytesIO()
    Image.new("RGB", (2, 2), (200, 30, 30)).save(buf, format="PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


class FormFieldParityTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser("parity", "p@x.com", "Str0ngPass!")
        self.client.force_login(self.admin)

    def post_json(self, path, body):
        resp = self.client.post(f"/api/v1/{path}/", body, content_type="application/json")
        self.assertIn(resp.status_code, (200, 201), resp.content)
        return resp.json().get("data", resp.json())

    def post_form(self, path, body):
        resp = self.client.post(f"/api/v1/{path}/", body)  # multipart, as the app sends a photo
        self.assertIn(resp.status_code, (200, 201), resp.content)
        return resp.json().get("data", resp.json())

    PARTY = {
        "mobile_2": "9000000002", "aadhar": "1234 5678 9012", "contact_type": "Customer",
        "party_category": "Retail", "to_pay_to_receive": "To Receive", "as_on_date": "2026-04-01",
        "country": "India", "currency": "INR", "account_no": "000111222", "ifsc_code": "HDFC0001234",
        "bank_details": "HDFC, Main Rd", "terms": "30 days", "agreement_start_date": "2026-04-01",
        "agreement_months": 12,
        # the server requires these two, and the app form now marks them so
        "mobile": "9000000001", "address": "1 Market Rd",
    }

    def check_party(self, obj):
        self.assertEqual(obj.mobile_2, "9000000002")
        self.assertEqual(obj.aadhar, "1234 5678 9012")
        self.assertEqual(obj.party_category, "Retail")
        self.assertEqual(obj.to_pay_to_receive, "To Receive")
        self.assertEqual(obj.as_on_date, datetime.date(2026, 4, 1))
        self.assertEqual(obj.ifsc_code, "HDFC0001234")
        self.assertEqual(obj.bank_details, "HDFC, Main Rd")
        self.assertEqual(obj.agreement_months, 12)

    def test_customer_carries_the_web_columns(self):
        row = self.post_json("sales/customers", {"name": "Ramesh Traders", **self.PARTY})
        self.check_party(Customer.objects.get(pk=row["id"]))

    def test_customer_agreement_copy_uploads_as_a_file(self):
        row = self.post_form("sales/customers", {"name": "Filed Co", **self.PARTY,
                                                 "agreement_copy": image("agreement.png")})
        self.assertTrue(Customer.objects.get(pk=row["id"]).agreement_copy.name.endswith(".png"))

    def test_supplier_carries_the_web_columns(self):
        row = self.post_json("purchase/suppliers", {"name": "Feed Mill", "credit_term": 45,
                                                    "supplier_group": "Feed", **self.PARTY})
        sup = Supplier.objects.get(pk=row["id"])
        self.check_party(sup)
        self.assertEqual(sup.credit_term, 45)
        self.assertEqual(sup.supplier_group, "Feed")

    def test_farm_agreement_cheques_and_location(self):
        region = Region.objects.create(description="North")
        branch = Branch.objects.create(branch_name="Lucknow", region=region, prefix="LKO")
        sup = Supervisor.objects.create(branch=branch, name="Ravi")
        farmer = Farmer.objects.create(farmer_name="Owner")
        row = self.post_form("broiler/farms", {
            "region": "North", "line": "L1", "branch": branch.id, "supervisor": sup.id, "farmer": farmer.id,
            "farm_code": "F-P1", "farm_name": "Parity Farm", "farm_sqft": "12000",
            "farm_latitude": "26.8467", "farm_longitude": "80.9462", "location_verified": "true",
            "visit_priority": "high", "agreement_start_date": "2026-01-01",
            "agreement_end_date": "2026-12-31", "agreement_months": 12,
            "cheque_1_no": "000123", "cheque_1_file": image("cheque.png"),
            "agreement_copy": image("agr.png"),
        })
        farm = BroilerFarm.objects.get(pk=row["id"])
        self.assertEqual(farm.visit_priority, "high")
        self.assertTrue(farm.location_verified)
        self.assertEqual(farm.cheque_1_no, "000123")
        self.assertAlmostEqual(farm.farm_latitude, 26.8467)
        self.assertEqual(farm.agreement_end_date, datetime.date(2026, 12, 31))
        self.assertTrue(farm.cheque_1_file.name.endswith(".png"))
        self.assertTrue(farm.agreement_copy.name.endswith(".png"))

    def test_farmer_documents_and_bank_branch(self):
        row = self.post_form("broiler/farmers", {
            "farmer_name": "Hari Singh", "mobile_2": "9000000003", "national_id": "NID-1",
            "usc": "U1", "service_no": "S1", "tds_percent": "1.50", "bank_branch": "Kanpur",
            "status": "inactive", "farmer_photo": image("me.png"), "aadhar_upload_front": image("af.png"),
        })
        farmer = Farmer.objects.get(pk=row["id"])
        self.assertEqual(farmer.status, "inactive")
        self.assertEqual(str(farmer.tds_percent), "1.50")
        self.assertEqual(farmer.bank_branch, "Kanpur")
        self.assertTrue(farmer.farmer_photo.name.endswith(".png"))
        self.assertTrue(farmer.aadhar_upload_front.name.endswith(".png"))

    def test_delivery_challan_transport_block(self):
        cust = Customer.objects.create(name="Chick Buyer")
        row = self.post_json("hatchery/delivery-challans", {
            "date": "2026-12-07", "customer": cust.id, "shipping_address": "Godown 4",
            "transporter_name": "Sharma Roadways", "transport_document_no": "LR-77",
            "transport_document_date": "2026-12-07", "eway_bill_date": "2026-12-07",
            "overall_discount": "100", "print_price_details": False,
        })
        dc = DeliveryChallan.objects.get(pk=row["id"])
        self.assertEqual(dc.transporter_name, "Sharma Roadways")
        self.assertEqual(dc.transport_document_no, "LR-77")
        self.assertEqual(str(dc.overall_discount), "100.00")
        self.assertFalse(dc.print_price_details)

    def test_chick_sale_freight_and_terms(self):
        cust = Customer.objects.create(name="Chick Buyer 2")
        wh = Warehouse.objects.create(name="Hatchery Store")
        row = self.post_json("hatchery/chick-sales", {
            "date": "2026-12-07", "customer": cust.id, "warehouse": wh.id, "freight_type": "Include in Bill",
            "shipping_address": "Gate 2", "terms": "Cash on delivery",
        })
        sale = ChickSale.objects.get(pk=row["id"])
        self.assertEqual(sale.freight_type, "Include in Bill")
        self.assertEqual(sale.shipping_address, "Gate 2")
        self.assertEqual(sale.terms, "Cash on delivery")

    def test_egg_purchase_tcs(self):
        sup = Supplier.objects.create(name="Egg Supplier")
        wh = Warehouse.objects.create(name="Egg Store")
        row = self.post_json("hatchery/egg-purchases", {
            "date": "2026-12-07", "supplier": sup.id, "warehouse": wh.id, "tcs_applicable": True, "tcs_percent": "0.10",
            "freight_type": "Include",
        })
        ep = EggPurchase.objects.get(pk=row["id"])
        self.assertTrue(ep.tcs_applicable)
        self.assertEqual(str(ep.tcs_percent), "0.10")
        self.assertEqual(ep.freight_type, "Include")
