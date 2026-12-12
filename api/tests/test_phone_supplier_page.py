"""The phone's Supplier Add page saves as the website's does: the code is given by the server and a
new supplier is saved with a delivery address."""
import json

from django.contrib.auth import get_user_model
from django.test import TestCase

from purchase.models import Supplier


class PhoneSupplierPageTests(TestCase):
    def setUp(self):
        admin = get_user_model().objects.create_superuser("sup_page", "s@x.com", "Str0ngPass!")
        self.client.force_login(admin)

    def send(self, method, path, body):
        resp = getattr(self.client, method)(f"/api/v1/{path}", body, content_type="application/json")
        self.assertIn(resp.status_code, (200, 201), resp.content)
        return resp.json().get("data", resp.json())

    def add(self, **extra):
        body = {"name": "Feed Mill", "mobile": "9000000001", "address": "1 Mill Rd", **extra}
        return Supplier.objects.get(pk=self.send("post", "purchase/suppliers/", body)["id"])

    def test_the_server_gives_the_code(self):
        self.assertEqual(self.add(code="MINE-1").code, "SUP-0001")

    def test_billing_is_the_delivery_address_unless_one_is_given(self):
        address = self.add().shipping_addresses.get()
        self.assertEqual((address.address, address.is_default), ("1 Mill Rd", True))

    def test_a_different_delivery_address_is_kept(self):
        shipping = [{"label": "Yard", "address": "9 Yard Lane", "contact_person": "Sonu",
                     "mobile": "9111111111", "is_default": True}]
        address = self.add(shipping_addresses_json=json.dumps(shipping)).shipping_addresses.get()
        self.assertEqual((address.address, address.contact_person, address.mobile),
                         ("9 Yard Lane", "Sonu", "9111111111"))

    def test_a_malformed_list_falls_back_to_billing(self):
        supplier = self.add(shipping_addresses_json='{"not": "a list"}')
        self.assertEqual(supplier.shipping_addresses.get().address, "1 Mill Rd")

    def test_changing_billing_moves_the_matching_delivery_address(self):
        supplier = self.add()
        self.send("patch", f"purchase/suppliers/{supplier.id}/", {"address": "2 New Road"})
        self.assertEqual(supplier.shipping_addresses.get().address, "2 New Road")
