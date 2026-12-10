"""The website's Delivery Challan form: the Stock Point it is given is kept, and
its totals stand under their own columns."""
import json
import os
import unittest

from django.contrib.auth import get_user_model
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import TestCase
from django.utils import timezone

from broiler.test_duplicate_alert_ui import SET, _chromium_available, sync_playwright
from inventory.models import Item, ItemCategory, Warehouse
from sales.models import Customer

from .models import DeliveryChallan
from .views import DeliveryChallanAPI


def _records(test):
    test.store = Warehouse.objects.create(name="Chick Store")
    test.customer = Customer.objects.create(
        name="Metro Poultry", contact_type="Customer", address="Bazar")
    test.item = Item.objects.create(
        description="Chicks", category=ItemCategory.objects.create(name="Chicks"),
        valuation_method="Weighted Average", standard_cost_per_unit=40,
        usage="Consumed", source="Purchased", type="Raw Material",
        item_account="Expense")


class ChangeRequestTests(TestCase):
    def setUp(self):
        _records(self)
        self.challan = DeliveryChallan.objects.create(
            date=timezone.localdate(), customer=self.customer, warehouse=self.store)
        self.data = {"date": timezone.localdate().isoformat(), "customer": self.customer.id,
                     "transport_mode": "Road",
                     "items": [{"item": self.item.id, "quantity": "5"}]}

    def test_a_change_that_says_nothing_about_the_stock_point_keeps_it(self):
        DeliveryChallanAPI()._save(json.loads(json.dumps(self.data)), self.challan.id)
        self.challan.refresh_from_db()
        self.assertEqual(self.challan.warehouse, self.store)

    def test_a_blank_stock_point_still_clears_it(self):
        DeliveryChallanAPI()._save(dict(self.data, warehouse=""), self.challan.id)
        self.challan.refresh_from_db()
        self.assertIsNone(self.challan.warehouse)


@unittest.skipUnless(_chromium_available(), "Playwright Chromium is not installed")
class StockPointFormTests(StaticLiveServerTestCase):

    @classmethod
    def setUpClass(cls):
        cls._async_unsafe = os.environ.get("DJANGO_ALLOW_ASYNC_UNSAFE")
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "1"
        super().setUpClass()
        cls._pw = sync_playwright().start()
        cls._browser = cls._pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls._browser.close()
        cls._pw.stop()
        super().tearDownClass()
        if cls._async_unsafe is None:
            os.environ.pop("DJANGO_ALLOW_ASYNC_UNSAFE", None)
        else:
            os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = cls._async_unsafe

    def setUp(self):
        _records(self)
        admin = get_user_model().objects.create_superuser("stockui", "s@x.com", "Str0ngPass!")
        store = SessionStore()
        store["_auth_user_id"] = str(admin.pk)
        store["_auth_user_backend"] = "django.contrib.auth.backends.ModelBackend"
        store["_auth_user_hash"] = admin.get_session_auth_hash()
        store.create()
        self.ctx = self._browser.new_context(viewport={"width": 1500, "height": 950})
        self.ctx.add_cookies([{"name": "sessionid", "value": store.session_key,
                               "url": self.live_server_url}])
        self.page = self.ctx.new_page()

    def tearDown(self):
        self.ctx.close()

    def save(self):
        self.page.click("#challan-form button[type=submit]")
        self.page.wait_for_url("**/delivery-challan/", timeout=30000)

    def test_each_total_stands_under_its_own_column(self):
        p = self.page
        p.goto(self.live_server_url + "/delivery-challan/add/", wait_until="networkidle")
        left = "([s]) => document.querySelector(s).getBoundingClientRect().left"
        for total, column in (("#total_units", 7), ("#total_qty", 8), ("#total_amount", 13)):
            header = f"#item-table thead th:nth-child({column})"
            self.assertEqual(p.evaluate(left, [total]), p.evaluate(left, [header]), total)

    def test_the_stock_point_is_saved_and_survives_an_edit(self):
        p = self.page
        p.goto(self.live_server_url + "/delivery-challan/add/", wait_until="networkidle")
        p.evaluate(SET, ["#warehouse", str(self.store.id)])
        p.evaluate(SET, ["#customer", str(self.customer.id)])
        p.evaluate(SET, ["#item-table tbody tr .item", str(self.item.id)])
        p.wait_for_load_state("networkidle")
        self.save()
        challan = DeliveryChallan.objects.get()
        self.assertEqual(challan.warehouse, self.store)

        p.goto(self.live_server_url + f"/delivery-challan/{challan.id}/edit/",
               wait_until="networkidle")
        self.assertEqual(p.input_value("#warehouse"), str(self.store.id))
        self.save()
        challan.refresh_from_db()
        self.assertEqual(challan.warehouse, self.store)
