"""The Layer duplicate alert in a real browser: the single form and the multi-row sheet."""
import os
import unittest
from datetime import date

from django.contrib.sessions.backends.db import SessionStore
from django.contrib.staticfiles.testing import StaticLiveServerTestCase

from layer.models import LayerDailyRecord
from layer.tests.factories import housed_world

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


DAY = date(2026, 3, 10)


@unittest.skipUnless(_chromium_available(), "Playwright chromium not installed")
class LayerDuplicateUiTests(StaticLiveServerTestCase):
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
        self.w = housed_world()
        self.record = LayerDailyRecord.objects.create(
            date=DAY, flock=self.w["flock"], shed=self.w["shed_a"], mortality=3, culls=1)
        admin = self.w["admin"]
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

    SET = """([sel, value]) => {
      const el = document.querySelector(sel);
      el.value = value;
      el.dispatchEvent(new Event('input', {bubbles: true}));
      el.dispatchEvent(new Event('change', {bubbles: true}));
    }"""

    def test_the_single_form_warns_and_asks_before_saving(self):
        p = self.page
        p.goto(self.live_server_url + "/layer/daily-records/add/", wait_until="networkidle")
        p.evaluate(self.SET, ["[name=date]", DAY.isoformat()])
        p.evaluate(self.SET, ["[name=flock]", str(self.w["flock"].id)])
        # Choosing a flock refills the shed list; wait for the option to arrive.
        p.wait_for_function("id => !!document.querySelector(`[name=shed] option[value='${id}']`)",
                            arg=str(self.w["shed_a"].id), timeout=10000)
        p.wait_for_timeout(1500)      # the flock choice refills the list once more
        p.evaluate(self.SET, ["[name=shed]", str(self.w["shed_a"].id)])
        p.wait_for_selector(".dup-alert:not(.d-none)", timeout=8000)
        self.assertIn(self.record.record_no, p.locator(".dup-alert").inner_text())

        asked = []
        saves = []
        p.on("dialog", lambda d: (asked.append(d.message), d.dismiss()))
        # Saving loads a new page. The narration preview also POSTs, in the background.
        p.on("request", lambda r: saves.append(r.url)
             if r.method == "POST" and r.is_navigation_request() else None)
        p.click("#layer-form button[type=submit]")
        box = p.locator(".modal.show")
        box.wait_for(timeout=5000)
        self.assertIn("already recorded", box.inner_text())
        box.locator("button:has-text('Go back')").click()
        p.wait_for_selector(".modal.show", state="detached", timeout=5000)
        self.assertEqual(asked, [], "the browser's own pop-up must not be used")
        self.assertEqual(saves, [])

        # Saying yes sends the form.
        p.click("#layer-form button[type=submit]")
        with p.expect_request(lambda r: r.method == "POST" and r.is_navigation_request()):
            p.locator(".modal.show button:has-text('Save anyway')").click()
        p.wait_for_load_state("networkidle")
        self.assertEqual(len(saves), 1, saves)
        self.assertEqual(self.errors, [])

    def test_the_multi_sheet_flags_the_row(self):
        p = self.page
        p.goto(self.live_server_url + "/layer/multi/daily-record/", wait_until="networkidle")
        p.wait_for_selector("#multi-rows tr.entry", timeout=10000)
        idx = p.locator("#multi-rows tr.entry").first.get_attribute("data-index")
        p.evaluate(self.SET, ["[name=date]", DAY.isoformat()])
        p.evaluate(self.SET, [f"[name=r{idx}-flock]", str(self.w["flock"].id)])
        p.wait_for_function(
            "([n, id]) => !!document.querySelector(`[name='${n}'] option[value='${id}']`)",
            arg=[f"r{idx}-shed", str(self.w["shed_a"].id)], timeout=10000)
        p.wait_for_timeout(1500)
        p.evaluate(self.SET, [f"[name=r{idx}-shed]", str(self.w["shed_a"].id)])
        p.wait_for_selector(".dup-alert:not(.d-none)", timeout=8000)
        self.assertIn("Row 1", p.locator(".dup-alert").inner_text())
        self.assertEqual(self.errors, [])
