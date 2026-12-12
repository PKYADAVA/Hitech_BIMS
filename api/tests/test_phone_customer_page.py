"""The phone's Customer list and Add page behave as the website's do.

The list carries each customer's ledger balance, the code is given by the server, and a new customer
is saved with a delivery address.
"""
import json
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from sales.models import Customer


class PhoneCustomerPageTests(TestCase):
    def setUp(self):
        admin = get_user_model().objects.create_superuser("cust_page", "c@x.com", "Str0ngPass!")
        self.client.force_login(admin)

    def send(self, method, path, body):
        resp = getattr(self.client, method)(f"/api/v1/{path}", body, content_type="application/json")
        self.assertIn(resp.status_code, (200, 201), resp.content)
        return resp.json().get("data", resp.json())

    def add(self, **extra):
        body = {"name": "Ramesh Traders", "mobile": "9000000001", "address": "1 Market Rd", **extra}
        return Customer.objects.get(pk=self.send("post", "sales/customers/", body)["id"])

    def test_the_list_carries_the_ledger_balance(self):
        Customer.objects.create(name="Owes", mobile="1", address="a", opening_balance=Decimal("500"),
                                to_pay_to_receive="To Receive")
        Customer.objects.create(name="Advance", mobile="2", address="b", opening_balance=Decimal("-200"),
                                to_pay_to_receive="To Receive")
        body = self.client.get("/api/v1/sales/customers/").json()
        rows = body.get("data", body)
        rows = rows.get("results", rows) if isinstance(rows, dict) else rows
        owed = {r["name"]: (r["ledger_debit"], r["ledger_credit"]) for r in rows}
        self.assertEqual(owed["Owes"], ("500.00", "0.00"))
        self.assertEqual(owed["Advance"], ("0.00", "200.00"))

    def test_the_server_gives_the_code(self):
        self.assertEqual(self.add(code="MINE-1").code, "CUST-0001")

    def test_billing_is_the_delivery_address_unless_one_is_given(self):
        address = self.add().shipping_addresses.get()
        self.assertEqual((address.address, address.is_default), ("1 Market Rd", True))

    def test_a_different_delivery_address_is_kept(self):
        shipping = [{"label": "Godown", "address": "9 Godown Lane", "contact_person": "Sonu",
                     "mobile": "9111111111", "is_default": True}]
        address = self.add(shipping_addresses_json=json.dumps(shipping)).shipping_addresses.get()
        self.assertEqual((address.address, address.contact_person, address.mobile),
                         ("9 Godown Lane", "Sonu", "9111111111"))

    def test_a_malformed_list_falls_back_to_billing(self):
        customer = self.add(shipping_addresses_json='{"not": "a list"}')
        self.assertEqual(customer.shipping_addresses.get().address, "1 Market Rd")

    def test_changing_billing_moves_the_matching_delivery_address(self):
        customer = self.add()
        self.send("patch", f"sales/customers/{customer.id}/", {"address": "2 New Road"})
        self.assertEqual(customer.shipping_addresses.get().address, "2 New Road")
