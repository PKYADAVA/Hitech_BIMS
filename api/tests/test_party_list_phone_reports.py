"""Customer List and Supplier List as native phone reports.

They were web pages the phone opened in a browser. The phone report takes the web page's filters,
shows the same rows and totals, and keeps to the same data limits.
"""
from decimal import Decimal

from django.core.cache import cache
from django.urls import reverse
from rest_framework.test import APIClient

from purchase.models import Supplier
from sales.models import Customer, CustomerGroup
from user.models import GroupAccessProfile
from user.services import mobile_access
from user.tests.test_record_reach import ReachTestCase


class PartyTestCase(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)
        self.retail = CustomerGroup.objects.create(code="RT", description="Retail")
        self.trade = CustomerGroup.objects.create(code="TD", description="Trade")
        Customer.objects.create(name="Ravi Traders", customer_group=self.trade, gstin="36ABCDE1234F1Z5",
                                mobile="9876543210", credit_limit=Decimal("1500"))
        Customer.objects.create(name="Anil Stores", customer_group=self.retail)
        Supplier.objects.create(name="Feed House", supplier_group="Feed")
        Supplier.objects.create(name="Vet Supplies", supplier_group="Medicine")

    def data(self, name, **params):
        response = self.phone.get("/api/v1/reports/%s" % name, params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["data"]

    def names(self, name, **params):
        return [r["name"] for r in self.data(name, **params)["rows"]]


class CustomerListTests(PartyTestCase):
    def test_every_customer_with_totals_name_first(self):
        data = self.data("customer-list")
        self.assertEqual([r["name"] for r in data["rows"]], ["Anil Stores", "Ravi Traders"])
        self.assertEqual(next(iter(data["rows"][1])), "name")
        self.assertEqual(data["totals"]["Listed"], 2)
        self.assertEqual(data["totals"]["With GSTIN"], 1)
        self.assertEqual(data["totals"]["Credit Limit"], "1,500.00")
        self.assertTrue(data["formatted"])
        self.assertEqual(data["labels"]["gstin"], "GSTIN")

    def test_blank_cells_are_left_out(self):
        anil = self.data("customer-list")["rows"][0]
        self.assertNotIn("gstin", anil)
        self.assertNotIn("", anil.values())

    def test_the_web_pages_filters(self):
        self.assertEqual(self.names("customer-list", group=str(self.trade.id)), ["Ravi Traders"])
        self.assertEqual(self.names("customer-list", gst="without"), ["Anil Stores"])
        self.assertEqual(self.names("customer-list", q="98765"), ["Ravi Traders"])
        self.assertEqual(self.names("customer-list", group="not-a-number"), [])

    def test_the_filters_are_described_with_what_was_applied(self):
        filters = {f["name"]: f for f in self.data("customer-list", gst="with")["filters"]}
        self.assertEqual(filters["gst"]["value"], "with")
        self.assertEqual([o["label"] for o in filters["group"]["options"]], ["Retail", "Trade"])

    def test_the_same_rows_as_the_web_page(self):
        web = self.client.get(reverse("customer_list_report"), {"gst": "with"})
        self.assertEqual(web.status_code, 200)
        self.assertEqual(len(web.context["rows"]), len(self.data("customer-list", gst="with")["rows"]))

    def test_a_customer_group_limit_applies(self):
        GroupAccessProfile.objects.filter(group=self.role).delete()
        profile = GroupAccessProfile.objects.create(group=self.role, all_customer_groups=False)
        profile.customer_groups.set([self.retail])
        cache.clear()
        self.assertEqual(self.names("customer-list"), ["Anil Stores"])


class SupplierListTests(PartyTestCase):
    def test_listed_and_filtered_by_group(self):
        self.assertEqual(self.names("supplier-list"), ["Feed House", "Vet Supplies"])
        self.assertEqual(self.names("supplier-list", group="Feed"), ["Feed House"])
        groups = {f["name"]: f for f in self.data("supplier-list")["filters"]}["group"]["options"]
        self.assertEqual([g["value"] for g in groups], ["Feed", "Medicine"])


class WiringTests(PartyTestCase):
    def test_they_are_phone_reports_not_browser_pages(self):
        for tab in ("customer_list_report", "supplier_list_report"):
            self.assertIn(tab, mobile_access.REPORT_TAB_LIST, tab)
            self.assertNotIn(tab, mobile_access.WEB_SCREEN_TABS, tab)
