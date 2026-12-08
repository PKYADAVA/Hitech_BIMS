"""The duplicate alert on the real Add pages, in a real browser.

The server suite proves the rules; it cannot show that a page asks the question
at the right moment, draws the banner, or lets Save through after a warning.
Skipped automatically when Playwright or its Chromium build is absent.
"""
import os
import unittest
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.utils import timezone

from broiler.models import (BirdSale, Branch, BroilerBatch, BroilerFarm, Farmer,
                            Region, Supervisor)
from inventory.models import Item, ItemCategory, StockTransfer, Warehouse
from sales.models import Customer

try:
    from playwright.sync_api import sync_playwright
except ImportError:                                   # pragma: no cover
    sync_playwright = None


def _chromium_available():
    if sync_playwright is None:
        return False
    try:
        with sync_playwright() as p:
            p.chromium.launch().close()
        return True
    except Exception:
        return False


# Set a control the way a person would leave it: value, then the events a page
# listens for. The native <select> sits behind Select2, so driving it directly
# is the reliable route and is what Select2's own bridge reacts to.
SET = """([sel, value]) => {
  const el = document.querySelector(sel);
  el.value = value;
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
}"""


@unittest.skipUnless(_chromium_available(), "Playwright chromium not installed")
class DuplicateAlertUiTests(StaticLiveServerTestCase):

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
        self.today = timezone.localdate()
        region = Region.objects.create(description="East")
        branch = Branch.objects.create(branch_name="Akbarpur", region=region, prefix="AKB")
        supervisor = Supervisor.objects.create(branch=branch, name="R. Verma")
        farmer = Farmer.objects.create(farmer_name="S. Yadav")
        self.farm = BroilerFarm.objects.create(
            branch=branch, supervisor=supervisor, farmer=farmer, region=region,
            line="L1", farm_name="Green Valley", farm_capacity=9000)
        self.batch = BroilerBatch.objects.create(
            broiler_farm=self.farm, batch_name="B1", start_date=self.today)
        self.customer = Customer.objects.create(name="Metro Poultry", mobile="9000000001")
        self.sale = BirdSale.objects.create(
            date=self.today, sale_type="customer", customer=self.customer,
            farm=self.farm, batch=self.batch, birds=1250,
            net_weight=Decimal("2625.00"), rate=Decimal("102.00"))

        admin = get_user_model().objects.create_superuser("dupui", "d@x.com", "Str0ngPass!")
        store = SessionStore()
        store["_auth_user_id"] = str(admin.pk)
        store["_auth_user_backend"] = "django.contrib.auth.backends.ModelBackend"
        store["_auth_user_hash"] = admin.get_session_auth_hash()
        store.create()
        self.ctx = self._browser.new_context(viewport={"width": 1500, "height": 950})
        self.ctx.add_cookies([{"name": "sessionid", "value": store.session_key,
                               "url": self.live_server_url}])
        self.page = self.ctx.new_page()
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))

    def tearDown(self):
        self.ctx.close()

    def banner_visible(self):
        return self.page.locator(".dup-alert:not(.d-none)").count() == 1

    def fill_sale_row(self, weight):
        p = self.page
        p.wait_for_selector("#row-table tbody tr .date", state="attached", timeout=15000)
        p.evaluate(SET, ["#row-table tbody tr .date", self.today.isoformat()])
        p.evaluate(SET, ["#row-table tbody tr .customer", str(self.customer.id)])
        p.evaluate(SET, ["#row-table tbody tr .farm", str(self.farm.id)])
        p.evaluate(SET, ["#row-table tbody tr .net-weight", weight])

    def test_bird_sale_page_warns_then_asks_before_saving(self):
        p = self.page
        p.goto(self.live_server_url + "/bird-sale/add/", wait_until="networkidle")

        # Choosing the farm fills the batch a moment later, which is checked
        # afresh; Save pressed before that answer would not be asked about.
        with p.expect_response(lambda r: "/duplicate-check/" in r.url
                               and f"batch={self.batch.id}" in r.url):
            self.fill_sale_row("2625")
        p.wait_for_timeout(300)
        p.wait_for_selector(".dup-alert:not(.d-none)", timeout=5000)
        text = p.locator(".dup-alert").inner_text()
        self.assertIn(self.sale.sale_no, text)
        self.assertTrue(p.locator("#row-table tbody tr.dup-row").count() == 1)

        # Saving asks first; declining must stop the save from ever running.
        asked = []
        p.on("dialog", lambda d: (asked.append(d.message), d.dismiss()))
        posts = []
        p.on("request", lambda r: posts.append(r) if r.method == "POST" else None)
        p.click("button[type=submit][data-right=commit], #bird-sale-form button[type=submit]")
        box = p.locator(".modal.show")
        box.wait_for(timeout=5000)
        self.assertIn("already recorded", box.inner_text())
        box.locator("button:has-text('Go back')").click()
        p.wait_for_selector(".modal.show", state="detached", timeout=5000)
        self.assertEqual(posts, [], "declining the warning must not save")
        self.assertEqual(asked, [], "the browser's own pop-up must not be used")

        # Saying yes sends the same save, once.
        p.click("button[type=submit][data-right=commit], #bird-sale-form button[type=submit]")
        with p.expect_request(lambda r: r.method == "POST"):
            p.locator(".modal.show button:has-text('Save anyway')").click()
        # The page moves to the list once the save is answered; leaving before
        # then would cut that move off.
        p.wait_for_url(self.live_server_url + "/bird-sale/", wait_until="networkidle")
        self.assertEqual(len(posts), 1, [r.url for r in posts])
        p.goto(self.live_server_url + "/bird-sale/add/", wait_until="networkidle")

        # A different weight is a different lifting: the warning goes away.
        self.fill_sale_row("2000")
        p.wait_for_selector(".dup-alert.d-none", state="attached", timeout=5000)
        self.assertFalse(self.banner_visible())
        self.assertEqual(self.errors, [])

    def test_a_row_repeated_on_the_same_sheet_is_called_out(self):
        p = self.page
        p.goto(self.live_server_url + "/bird-sale/add/", wait_until="networkidle")
        self.sale.delete()    # nothing on the books: only the sheet repeats itself
        self.fill_sale_row("3000")
        p.click("#row-table tbody tr .add-row-inline")
        p.wait_for_timeout(300)
        p.evaluate("""() => {
          const rows = document.querySelectorAll('#row-table tbody tr');
          const [a, b] = rows;
          for (const c of ['.date', '.customer', '.farm', '.net-weight']) {
            const to = b.querySelector(c);
            to.value = a.querySelector(c).value;
            to.dispatchEvent(new Event('change', {bubbles: true}));
          }
        }""")
        p.wait_for_selector(".dup-alert:not(.d-none)", timeout=5000)
        self.assertIn("repeats row 1", p.locator(".dup-alert").inner_text())

    def test_stock_transfer_page_warns(self):
        item = Item.objects.create(
            description="Pre-starter", category=ItemCategory.objects.create(name="Feed"),
            valuation_method="Weighted Average", standard_cost_per_unit=40,
            usage="Produced", source="Purchased", type="Raw Material", item_account="Expense")
        wh = Warehouse.objects.create(name="Main Store")
        StockTransfer.objects.create(
            date=self.today, item=item, quantity=Decimal("50"),
            from_location_type="warehouse", from_warehouse=wh,
            to_location_type="farm", to_farm=self.farm)
        p = self.page
        p.goto(self.live_server_url + "/stock-transfer/add/", wait_until="networkidle")
        row = "#row-table tbody tr"
        p.wait_for_selector(row + " .date", state="attached", timeout=15000)
        p.evaluate(SET, [row + " .date", self.today.isoformat()])
        p.evaluate(SET, [row + " .item", str(item.id)])
        p.evaluate(SET, [row + " .quantity", "50"])
        p.evaluate(SET, [row + " .from-location", f"warehouse:{wh.id}"])
        p.evaluate(SET, [row + " .to-location", f"farm:{self.farm.id}"])
        p.wait_for_selector(".dup-alert:not(.d-none)", timeout=5000)
        self.assertIn("50", p.locator(".dup-alert").inner_text())

    # -- every wired page ----------------------------------------------------

    PAGES = [
        "/daily-entry/add/", "/daily-entry/single/add/", "/medicine-entry/add/",
        "/bird-sale/add/", "/bird-sale-receipt/add/", "/chicks-placement/add/",
        "/stock-transfer/add/", "/medicine-transfer/add/", "/inventory-adjustment/add/",
        "/stock-issued/add/", "/stock-received/add/",
        "/general-purchase/add/", "/chicks-purchase/add/", "/payment/add/",
        "/debit-note/add/", "/credit-note/add/",
        "/sales-invoice/add/", "/sales-receipt/add/",
        "/customer-debit-note/add/", "/customer-credit-note/add/",
        "/egg-purchase/add/", "/delivery-challan/add/", "/chick-sale/add/",
        "/chick-sale-receipt/add/", "/employee-advance/add/", "/employee-payment/add/",
        "/gc-payment/add/",
    ]

    def test_every_add_page_builds_its_alert_without_a_script_error(self):
        """A wrong anchor element silently disables the alert -- look for the banner."""
        missing = []
        for path in self.PAGES:
            self.errors.clear()
            resp = self.page.goto(self.live_server_url + path, wait_until="domcontentloaded")
            self.page.wait_for_timeout(1200)
            if resp is None or resp.status != 200:
                missing.append(f"{path}: HTTP {resp.status if resp else None}")
                continue
            if self.page.locator(".dup-alert").count() != 1:
                missing.append(f"{path}: no alert banner")
            if self.errors:
                missing.append(f"{path}: JS errors {self.errors}")
        self.assertEqual(missing, [])

    def test_a_typed_dc_no_alone_raises_the_alert(self):
        item = Item.objects.create(
            description="Pre-starter", category=ItemCategory.objects.create(name="Feed"),
            valuation_method="Weighted Average", standard_cost_per_unit=40,
            usage="Produced", source="Purchased", type="Raw Material", item_account="Expense")
        StockTransfer.objects.create(
            date=self.today, item=item, quantity=Decimal("50"), dc_no="DC-9",
            from_location_type="warehouse",
            from_warehouse=Warehouse.objects.create(name="Main Store"),
            to_location_type="farm", to_farm=self.farm)
        p = self.page
        p.goto(self.live_server_url + "/stock-transfer/add/", wait_until="networkidle")
        row = "#row-table tbody tr"
        p.wait_for_selector(row + " .date", state="attached", timeout=15000)
        p.evaluate(SET, [row + " .item", str(item.id)])
        p.evaluate(SET, [row + " .dc-no", "dc-9"])
        p.wait_for_selector(".dup-alert:not(.d-none)", timeout=5000)
        self.assertIn("DC No dc-9 is already used", p.locator(".dup-alert").inner_text())

    def test_a_document_page_flags_a_bill_no_and_names_it(self):
        from purchase.models import GeneralPurchase, Supplier
        supplier = Supplier.objects.create(name="Agro Feeds")
        GeneralPurchase.objects.create(supplier=supplier, date=self.today, bill_no="B-101",
                                       net_amount=Decimal("5000"))
        p = self.page
        p.goto(self.live_server_url + "/general-purchase/add/", wait_until="networkidle")
        p.evaluate(SET, ["#supplier", str(supplier.id)])
        p.evaluate(SET, ["[name=bill_no]", "b-101"])
        p.wait_for_selector(".dup-alert:not(.d-none)", timeout=5000)
        text = p.locator(".dup-alert").inner_text()
        self.assertIn("This entry", text)
        self.assertIn("Bill No b-101 is already used", text)
