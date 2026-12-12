"""The side a customer's opening balance sits on.

The master stores an amount and a direction, "To Receive" or "To Pay". "To Pay"
is money the business owes the customer, so it has to reduce what the customer
owes, on every screen that works the balance out.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from sales.models import Customer
from sales.views import (
    _customer_balance_row, _customer_closing_balances,
    _customer_current_balance, customer_balance_timelines,
)


class CustomerOpeningDirectionTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_superuser(
            "opening-tester", "o@example.com", "Str0ngPass!")
        self.client.force_login(user)

    def customer(self, direction, amount="500"):
        return Customer.objects.create(
            name="Party %s" % direction, to_pay_to_receive=direction,
            opening_balance=Decimal(amount) if amount is not None else None)

    def assert_signed(self, cust, expected):
        """Every place that works out a customer's balance agrees."""
        expected = Decimal(expected)
        row = _customer_balance_row(cust, None, None, date.today())
        self.assertEqual(row["debit"] - row["credit"], expected)
        closing = _customer_closing_balances([cust])[cust.id]
        self.assertEqual(closing["debit"] - closing["credit"], expected)
        self.assertEqual(customer_balance_timelines([cust.id])[cust.id][0], expected)
        self.assertEqual(_customer_current_balance(cust.id), expected)
        kpi = self.client.get("/customer-ledger/", {"customer": cust.id}).context["kpi"]
        self.assertEqual(kpi["opening"], abs(expected))
        self.assertEqual(kpi["opening_cr_dr"], "Dr" if expected >= 0 else "Cr")

    def test_to_pay_is_a_credit(self):
        self.assert_signed(self.customer("To Pay"), "-500")

    def test_to_receive_is_a_debit(self):
        self.assert_signed(self.customer("To Receive"), "500")

    def test_no_direction_keeps_the_amount_as_typed(self):
        self.assert_signed(self.customer(None, "-200"), "-200")

    def test_no_opening_balance_is_nil(self):
        self.assert_signed(self.customer("To Pay", None), "0")
