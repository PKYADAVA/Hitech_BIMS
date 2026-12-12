"""The side a supplier's opening balance sits on.

"To Pay" is money the business owes the supplier; "To Receive" is money the
supplier owes the business, an advance. The two must land on opposite sides of
the Supplier Balance and the Supplier Ledger.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from purchase.models import Supplier
from purchase.views import _supplier_balance_row


class SupplierOpeningDirectionTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_superuser(
            "opening-tester", "o@example.com", "Str0ngPass!")
        self.client.force_login(user)

    def assert_payable(self, direction, expected, amount="500"):
        sup = Supplier.objects.create(
            name="Party %s" % direction, to_pay_to_receive=direction,
            opening_balance=Decimal(amount))
        expected = Decimal(expected)   # positive = we owe the supplier
        row = _supplier_balance_row(sup, None, None, date.today())
        self.assertEqual(row["credit"] - row["debit"], expected)
        kpi = self.client.get("/supplier-ledger/", {"supplier": sup.id}).context["kpi"]
        self.assertEqual(kpi["opening"], abs(expected))
        # The ledger marks a payable "Dr" and an advance "Cr".
        self.assertEqual(kpi["opening_cr_dr"], "Dr" if expected >= 0 else "Cr")

    def test_to_receive_is_an_advance(self):
        self.assert_payable("To Receive", "-500")

    def test_to_pay_is_owed_to_the_supplier(self):
        self.assert_payable("To Pay", "500")

    def test_no_direction_keeps_the_amount_as_typed(self):
        self.assert_payable(None, "-200", amount="-200")
