"""The phone's report addresses ask for the report's tab and keep to the user's data limits.

They used to ask only for a signed-in user, so anybody with a login could read sales, lifting and
purchase figures for every branch by calling the address directly.
"""
from django.core.cache import cache
from django.urls import get_resolver
from rest_framework.test import APIClient

from api.reports import ReportView
from user.models import GroupTabPermission
from user.tests.test_record_reach import ReachTestCase

REPORTS = {
    "live-flock": "live_flock_summary_report",
    "mortality-trend": "day_record_report",
    "batch-summary": "broiler_batch_report",
    "chicks-placement": "chicks_placement_report",
    "feed-dispatch": "feed_dispatch_stock_report",
    "day-record": "day_record_report",
    "lifting": "lifting_report",
    "hatch-performance": "hatchery_report",
    "egg-intake": "egg_purchase_report",
    "incubation": "incubation_report",
    "delivery-challan": "delivery_challan_report",
    "chick-sale": "chick_sale_report",
    "customer-list": "customer_list_report",
    "supplier-list": "supplier_list_report",
    "customer-receipt": "customer_receipt_report",
    "farmer-ledger": "farmer_ledger_report",
    "farmer-reconciliation": "farmer_reconciliation_report",
    "transfer-charges": "transfer_charges_report",
    "petty-expense": "petty_expense_report",
    "petty-cash": "petty_cash_statement",
    "team-attendance": "team_attendance",
    "daily-attendance": "daily_attendance",
    "attendance-register": "hr_attendance_report",
    "leave-register": "hr_leave_report",
    "payroll-register": "hr_payroll_report",
    "employee-master": "hr_employee_report",
}


class ReportTestCase(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)

    def get(self, name):
        return self.phone.get("/api/v1/reports/%s" % name)

    def rows(self, name):
        response = self.get(name)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["data"]["rows"]


class EveryReportIsGatedTests(ReportTestCase):
    def test_each_report_address_names_a_tab(self):
        def walk(patterns, prefix=""):
            for pattern in patterns:
                path = prefix + str(pattern.pattern)
                if hasattr(pattern, "url_patterns"):
                    yield from walk(pattern.url_patterns, path)
                else:
                    yield path, pattern.callback

        seen = 0
        for path, callback in walk(get_resolver().url_patterns):
            view = getattr(callback, "view_class", None)
            if view is None or view.__module__ != "api.reports":
                continue
            seen += 1
            self.assertTrue(issubclass(view, ReportView), path)
            self.assertTrue(view.tab_code, path)
        self.assertGreaterEqual(seen, len(REPORTS))

    def test_without_the_report_tab_it_is_refused(self):
        GroupTabPermission.objects.filter(group=self.role, tab_code__in=REPORTS.values()).delete()
        cache.clear()
        for name in REPORTS:
            with self.subTest(report=name):
                self.assertEqual(self.get(name).status_code, 403)

    def test_with_the_report_tab_it_opens(self):
        for name in REPORTS:
            with self.subTest(report=name):
                self.assertEqual(self.get(name).status_code, 200)

    def test_signed_out_is_refused(self):
        self.assertIn(APIClient().get("/api/v1/reports/lifting").status_code, (401, 403))


class ReportDataLimitTests(ReportTestCase):
    def test_a_branch_limit_narrows_the_batches(self):
        self.assertEqual({r["farm"] for r in self.rows("live-flock")}, {"Farm A", "Farm B"})
        self.limit("branch")
        cache.clear()
        self.assertEqual({r["farm"] for r in self.rows("live-flock")}, {"Farm A"})
        self.assertEqual({r["farm"] for r in self.rows("batch-summary")}, {"Farm A"})

    def test_a_farm_limit_narrows_the_feed_movements(self):
        self.transfer("A", "A", "MINE")
        self.transfer("B", "B", "OTHERS")
        self.limit("farm")
        cache.clear()
        self.assertEqual([r["transfer"] for r in self.rows("feed-dispatch")], ["MINE"])
