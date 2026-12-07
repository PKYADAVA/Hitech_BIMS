"""Farmer Ledger and Farmer Reconciliation as native phone reports.

They were web pages the phone opened in a browser. Both read the web report's own figures.
"""
from decimal import Decimal

from django.core.cache import cache
from django.urls import reverse
from rest_framework.test import APIClient

from account.models import ChartOfAccount
from broiler.models import FarmerGCPayment, FarmerGCPaymentLine, GrowingChargeSettlement
from user.services import mobile_access
from user.tests.test_record_reach import ReachTestCase


class FarmerTestCase(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)
        site = self.site["A"]
        self.farmer = site["farm"].farmer
        GrowingChargeSettlement.objects.create(
            batch=site["batch"], farm=site["farm"], gc_date=self.today,
            farmer_payable=Decimal("150000"), tds_percent=Decimal("1"))
        account = ChartOfAccount.objects.create(code="1001", description="Cash in Hand", type="Asset")
        payment = FarmerGCPayment.objects.create(date=self.today)
        FarmerGCPaymentLine.objects.create(
            payment=payment, farm=site["farm"], batch=site["batch"],
            pay_account=account, amount=Decimal("100000"))

    def data(self, name, **params):
        response = self.phone.get("/api/v1/reports/%s" % name, params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["data"]


class FarmerLedgerTests(FarmerTestCase):
    def test_asks_for_a_farmer_first(self):
        data = self.data("farmer-ledger")
        self.assertEqual(data["rows"], [])
        self.assertEqual(data["totals"], {})
        self.assertEqual(data["empty"], "Choose a farmer to see their account.")
        self.assertEqual([o["label"] for o in data["filters"][0]["options"]], ["Farmer A", "Farmer B"])

    def test_the_account_with_its_month_total(self):
        data = self.data("farmer-ledger", farmer=str(self.farmer.id))
        self.assertEqual(data["totals"], {
            "Opening": "0.00",
            "Growing charges (1)": "1,50,000.00",
            "Paid (1)": "1,01,500.00",
            "Still owed": "48,500.00",
        })
        entries = [r["entry"] for r in data["rows"]]
        self.assertEqual(entries[0], self.today.strftime("%B %Y") + " — month total")
        self.assertEqual(entries[1:3], ["Growing charge — B-A", "TDS deducted at 1.00%"])
        self.assertEqual(data["rows"][-1]["balance"], "48,500.00")
        self.assertNotIn("debit", data["rows"][1])

    def test_a_later_from_date_folds_it_into_the_opening(self):
        later = str(self.today.replace(year=self.today.year + 1))
        data = self.data("farmer-ledger", farmer=str(self.farmer.id), from_date=later)
        self.assertEqual(data["totals"]["Opening"], "48,500.00")
        self.assertEqual(data["rows"], [])

    def test_a_farmer_outside_the_users_farm_is_nobody(self):
        self.limit("farm", "B")
        cache.clear()
        data = self.data("farmer-ledger", farmer=str(self.farmer.id))
        self.assertEqual(data["rows"], [])
        self.assertEqual([o["label"] for o in data["filters"][0]["options"]], ["Farmer B"])


class FarmerReconciliationTests(FarmerTestCase):
    def test_records_beside_accounts(self):
        data = self.data("farmer-reconciliation")
        rows = {r["farmer"]: r for r in data["rows"]}
        self.assertEqual(rows["Farmer A"]["from_the_records"], "48,500.00")
        self.assertEqual(rows["Farmer B"]["status"], "Agrees")
        self.assertEqual(data["totals"]["From the records"], "48,500.00")
        self.assertTrue(data["note"])

    def test_only_the_rows_that_disagree_match_the_web_page(self):
        data = self.data("farmer-reconciliation", only_diff="1")
        page = self.client.get(reverse("farmer_reconciliation_report"), {"only_diff": "1"})
        self.assertEqual([r["farmer"] for r in data["rows"]],
                         [r["farmer"].farmer_name for r in page.context["rows"]])
        self.assertEqual(data["totals"]["Farmers out"], page.context["out_by"])

    def test_held_to_the_users_farm(self):
        self.limit("farm", "B")
        cache.clear()
        self.assertEqual([r["farmer"] for r in self.data("farmer-reconciliation")["rows"]], ["Farmer B"])


class FarmerPhoneTileTests(FarmerTestCase):
    def test_native_reports_not_web_tiles(self):
        for key, tab in (("farmer-ledger", "farmer_ledger_report"),
                         ("farmer-reconciliation", "farmer_reconciliation_report")):
            self.assertIn((key, tab), mobile_access.PHONE_REPORTS)
            self.assertNotIn(tab, dict(mobile_access.WEB_SCREENS))
