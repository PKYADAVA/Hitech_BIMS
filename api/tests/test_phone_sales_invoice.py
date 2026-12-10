"""The phone's Sales Invoice screen: the lookups its form is filled from, and a save that carries
the page's round off."""
from decimal import Decimal

from django.core.cache import cache
from rest_framework.test import APIClient

from account.models import TermsConditions
from sales.models import Customer, SalesInvoice
from user.models import GroupTabPermission
from user.tests.test_record_reach import ReachTestCase

SAVE = "/api/v1/sales/invoices/save"
FORM = "/api/v1/sales/invoice-form"


class SalesInvoicePhoneTests(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)
        self.customer = Customer.objects.create(
            name="Metro Traders", contact_type="Customer", address="Bazar", place="Gorakhpur",
            state="Uttar Pradesh", gstin="09ABCDE1234F1Z5", mobile="9000000000")
        GroupTabPermission.objects.filter(group=self.role, tab_code="sales_invoice_list").delete()
        GroupTabPermission.objects.create(
            group=self.role, tab_code="sales_invoice_list", can_view=True, can_add=True, can_edit=True)
        cache.clear()

    def test_the_form_is_filled_from_the_web_pages_lookups(self):
        TermsConditions.objects.create(type="Standard", party_type="Customer", condition="Pay in 7 days")
        data = self.phone.get(FORM).json()["data"]
        self.assertTrue(data["next_invoice_no"].startswith("INV"))
        self.assertIn("Sales Invoice", [t["value"] for t in data["transaction_types"]])
        found = [c for c in data["customers"] if c["id"] == self.customer.id][0]
        self.assertEqual((found["place"], found["state"], found["gstin"]),
                         ("Gorakhpur", "Uttar Pradesh", "09ABCDE1234F1Z5"))
        self.assertTrue(any(i["id"] == self.item.id for i in data["items"]))
        self.assertEqual(data["terms"][0]["condition"], "Pay in 7 days")
        self.assertEqual(set(data["bank"]), {"name", "account_no", "ifsc", "branch"})
        self.assertEqual(set(data["company"]), {"name", "address", "mobile", "email", "gstin", "pan"})

    def test_the_form_needs_the_view_right(self):
        GroupTabPermission.objects.filter(group=self.role, tab_code="sales_invoice_list").delete()
        cache.clear()
        self.assertEqual(self.phone.get(FORM).status_code, 403)

    def test_a_saved_invoice_keeps_the_round_off_the_phone_worked_out(self):
        body = {
            "transaction_type": "Sales Invoice", "date": self.today.isoformat(),
            "customer": str(self.customer.id), "billing_address": "Bazar, Gorakhpur",
            "shipping_address": "Bazar", "gstin": "09ABCDE1234F1Z5", "other_charges_amount": "10",
            "round_off": "-0.4", "print_bank_details": "on", "branch": None,
            "items": [{"item": str(self.item.id), "uom": "Nos", "quantity": "1", "free_qty": "0",
                       "rate": "100.4", "discount_percent": "0", "gst_percent": "0",
                       "batch_no": "", "hsn_sac": ""}],
        }
        response = self.phone.post(SAVE, body, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        invoice = SalesInvoice.objects.get()
        self.assertEqual(invoice.round_off, Decimal("-0.40"))
        self.assertEqual(invoice.net_amount, Decimal("110.00"))
        self.assertTrue(invoice.print_bank_details)
        saved = self.phone.get(f"{SAVE}/{invoice.id}").json()["data"]
        self.assertEqual(saved["header"]["print_bank_details"], "on")
        self.assertEqual(len(saved["items"]), 1)
