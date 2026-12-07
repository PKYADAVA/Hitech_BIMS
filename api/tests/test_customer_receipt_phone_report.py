"""Customer Receipt Report as a native phone report.

It was a web page the phone opened in a browser. The phone reads the same rows, filters and totals
from the web report's own data function, so the two cannot drift apart.
"""
from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.urls import reverse
from rest_framework.test import APIClient

from account.models import ChartOfAccount
from sales.models import Customer, CustomerGroup, SalesReceipt, SalesReceiptAttachment
from user.models import GroupAccessProfile
from user.services import mobile_access
from user.tests.test_record_reach import ReachTestCase


class ReceiptTestCase(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)
        self.cash = ChartOfAccount.objects.create(code="1001", description="Cash in Hand", type="Asset")
        self.ravi = Customer.objects.create(name="Ravi Traders", mobile="9876543210")
        self.anil = Customer.objects.create(name="Anil Stores", mobile="9876543211")
        self.new = self.receipt(self.ravi, "125000", side="A", reference_no="DC-7")
        self.bank = self.receipt(self.anil, "500", side="B", mode="Bank Transfer", days=1)
        self.old = self.receipt(self.ravi, "40", side="A", days=30)

    def receipt(self, customer, amount, side, days=0, mode="Cash", **extra):
        return SalesReceipt.objects.create(
            customer=customer, amount=Decimal(amount), mode=mode, receipt_account=self.cash,
            location=self.site[side]["store"], date=self.today - timedelta(days=days),
            created_by=self.user, **extra)

    def data(self, **params):
        response = self.phone.get("/api/v1/reports/customer-receipt", params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["data"]

    def numbers(self, **params):
        return [r["receipt_no"] for r in self.data(**params)["rows"]]

    def filters(self, data):
        return {f["name"]: f for f in data["filters"]}


class CustomerReceiptReportTests(ReceiptTestCase):
    def test_opens_on_the_last_seven_days_and_says_so(self):
        data = self.data()
        self.assertEqual([r["receipt_no"] for r in data["rows"]],
                         [self.new.receipt_no, self.bank.receipt_no])
        filters = self.filters(data)
        self.assertEqual(filters["from_date"]["value"], str(self.today - timedelta(days=6)))
        self.assertEqual(filters["to_date"]["value"], str(self.today))

    def test_an_earlier_from_date_reaches_older_receipts(self):
        since = str(self.today - timedelta(days=60))
        self.assertIn(self.old.receipt_no, self.numbers(from_date=since, to_date=str(self.today)))

    def test_totals_and_cells(self):
        data = self.data()
        self.assertEqual(data["totals"]["Total Receipts"], 2)
        self.assertEqual(data["totals"]["Total Amount"], "1,25,500.00")
        self.assertEqual(data["totals"]["Cash Receipts"], "1,25,000.00")
        self.assertEqual(data["totals"]["Bank / Transfer"], "500.00")
        row = data["rows"][0]
        self.assertEqual(next(iter(row)), "customer")
        self.assertEqual(row["customer"], "Ravi Traders")
        self.assertEqual(row["date"], self.today.strftime("%d-%m-%Y"))
        self.assertEqual(row["dc_no"], "DC-7")
        self.assertEqual(row["payment_method"], "1001 - Cash in Hand")
        self.assertTrue(row["balance"].endswith(("Cr", "Dr")), row["balance"])
        # The second receipt has no DC number, so its card carries no empty one.
        self.assertNotIn("dc_no", data["rows"][1])
        self.assertNotIn("_files", row)

    def test_the_web_pages_filters(self):
        self.assertEqual(self.numbers(customer=str(self.anil.id)), [self.bank.receipt_no])
        self.assertEqual(self.numbers(mode="Cash"), [self.new.receipt_no])
        self.assertEqual(self.numbers(location=str(self.site["B"]["store"].id)), [self.bank.receipt_no])
        self.assertEqual(self.numbers(source="chick_sale"), [])

    def test_the_longer_filters_are_marked_to_be_tucked_away(self):
        filters = self.filters(self.data())
        self.assertEqual([n for n, f in filters.items() if f.get("more")],
                         ["customer_group", "mode", "account", "location", "added_by"])

    def test_a_receipts_proof_rides_along(self):
        SalesReceiptAttachment.objects.create(
            receipt=self.new, caption="Bank slip", file="sales_receipt/attachments/slip.jpg")
        files = self.data()["rows"][0]["_files"]
        self.assertEqual(files[0]["name"], "Bank slip")
        self.assertIn("slip.jpg", files[0]["url"])

    def test_same_receipts_and_amount_as_the_web_page(self):
        page = self.client.get(reverse("customer_receipt_report"))
        self.assertEqual([r["receipt_no"] for r in page.context["rows"]], self.numbers())
        self.assertEqual(page.context["total_amount"], Decimal("125500.00"))
        self.assertContains(page, "1,25,500.00")

    def test_held_to_the_users_warehouse(self):
        self.limit("warehouse", "A")
        cache.clear()
        self.assertEqual(self.numbers(), [self.new.receipt_no])


class ReceiptPhoneTileTests(ReceiptTestCase):
    def test_it_is_a_phone_report_and_no_longer_a_web_tile(self):
        self.assertIn(("customer-receipt", "customer_receipt_report"), mobile_access.PHONE_REPORTS)
        self.assertNotIn("customer_receipt_report", dict(mobile_access.WEB_SCREENS))


class ReceiptCustomerLimitTests(ReceiptTestCase):
    def test_held_to_the_users_customer_group(self):
        mine = CustomerGroup.objects.create(code="RT", description="Retail")
        other = CustomerGroup.objects.create(code="TD", description="Trade")
        Customer.objects.filter(id=self.ravi.id).update(customer_group=mine)
        Customer.objects.filter(id=self.anil.id).update(customer_group=other)
        profile = GroupAccessProfile.objects.create(group=self.role, all_customer_groups=False)
        profile.customer_groups.set([mine])
        cache.clear()
        data = self.data()
        self.assertEqual([r["customer"] for r in data["rows"]], ["Ravi Traders"])
        self.assertEqual([o["label"] for o in self.filters(data)["customer"]["options"]], ["Ravi Traders"])
