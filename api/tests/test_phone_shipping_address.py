"""A customer's delivery addresses, added from the phone: the label comes from the address and
only one address of a customer is the default — as on the web Customer page."""
from sales.models import CustomerShippingAddress

from .test_phone_receipt_form import _PhoneCase

URL = "/api/v1/sales/shipping-addresses/"


class ShippingAddressTests(_PhoneCase):
    def setUp(self):
        super().setUp()
        self.grant("customer", "view", "add", "edit")

    def add(self, address, **extra):
        return self.phone.post(URL, {"customer": self.customer.id, "address": address, **extra}, format="json")

    def test_a_blank_label_is_made_from_the_address(self):
        made = self.add("Plot 4, Industrial Area, Pune")
        self.assertEqual(made.status_code, 201, made.content)
        row = CustomerShippingAddress.objects.get(pk=made.json()["data"]["id"])
        self.assertEqual(row.label, "Plot 4, Industrial Area, Pune")

    def test_a_given_label_is_kept(self):
        made = self.add("Plot 4", label="Godown")
        self.assertEqual(CustomerShippingAddress.objects.get(pk=made.json()["data"]["id"]).label, "Godown")

    def test_only_one_address_is_the_default(self):
        first = self.add("Plot 4", is_default=True).json()["data"]["id"]
        second = self.add("Plot 9", is_default=True).json()["data"]["id"]
        self.assertFalse(CustomerShippingAddress.objects.get(pk=first).is_default)
        self.assertTrue(CustomerShippingAddress.objects.get(pk=second).is_default)

    def test_editing_the_address_keeps_the_old_label(self):
        made = self.add("Plot 4", label="Godown").json()["data"]["id"]
        edited = self.phone.put(f"{URL}{made}/", {"customer": self.customer.id, "address": "Plot 5"}, format="json")
        self.assertEqual(edited.status_code, 200, edited.content)
        self.assertEqual(CustomerShippingAddress.objects.get(pk=made).label, "Godown")


class SupplierShippingAddressTests(_PhoneCase):
    def setUp(self):
        super().setUp()
        from purchase.models import Supplier
        self.supplier = Supplier.objects.create(name="Feed Mill", mobile="9111111111")
        self.grant("supplier", "view", "add", "edit")

    def test_the_label_comes_from_the_address_and_one_address_is_the_default(self):
        from purchase.models import SupplierShippingAddress
        url = "/api/v1/purchase/shipping-addresses/"
        first = self.phone.post(url, {"supplier": self.supplier.id, "address": "Dock 2", "is_default": True}, format="json")
        self.assertEqual(first.status_code, 201, first.content)
        second = self.phone.post(url, {"supplier": self.supplier.id, "address": "Dock 7", "is_default": True}, format="json")
        a = SupplierShippingAddress.objects.get(pk=first.json()["data"]["id"])
        b = SupplierShippingAddress.objects.get(pk=second.json()["data"]["id"])
        self.assertEqual(a.label, "Dock 2")
        self.assertFalse(a.is_default)
        self.assertTrue(b.is_default)
