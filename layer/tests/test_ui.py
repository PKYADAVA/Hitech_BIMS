"""The Layer screens driven in a real browser.

The server tests prove what is rendered and saved; they cannot see the
placement form's dependent dropdowns (JavaScript) or press the workflow
buttons. This walks the whole procure -> receive -> place -> post path the way a
farm clerk would, and fails if the page renders but does nothing.

Skipped automatically when Playwright or Chromium is absent. Set
LAYER_UI_SHOTS to a folder to keep screenshots of each step.
"""
import os
import unittest
from datetime import date

from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.urls import reverse

from layer.models import (LayerBirdTransfer, LayerChickReceipt, LayerDailyRecord, LayerFlock, LayerPlacement,
                          LayerShed, WorkflowDocument)
from layer.tests.factories import make_placement, make_receipt, make_world, post, superuser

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


@unittest.skipUnless(_chromium_available(), "Playwright chromium not installed")
class LayerPlacementFlowTests(StaticLiveServerTestCase):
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
        self.admin = superuser("ui_boss")
        self.w = make_world(capacity=6000)
        self.receipt = post(make_receipt(self.w, qty=10000, free=100, dead=50), self.admin)
        session = SessionStore()
        session[SESSION_KEY] = str(self.admin.pk)
        session[BACKEND_SESSION_KEY] = "django.contrib.auth.backends.ModelBackend"
        session[HASH_SESSION_KEY] = self.admin.get_session_auth_hash()
        session.create()
        self.context = self._browser.new_context(viewport={"width": 1400, "height": 900})
        self.context.add_cookies([{"name": "sessionid", "value": session.session_key,
                                   "url": self.live_server_url}])
        self.page = self.context.new_page()
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))

    def tearDown(self):
        self.context.close()

    def _shot(self, name):
        folder = os.environ.get("LAYER_UI_SHOTS")
        if folder:
            os.makedirs(folder, exist_ok=True)
            self.page.screenshot(path=os.path.join(folder, f"{name}.png"), full_page=True)

    def _url(self, name, *args):
        return self.live_server_url + reverse(name, args=args)

    def test_place_birds_through_the_form_and_post_them(self):
        page = self.page
        page.on("dialog", lambda d: d.accept())

        # The module is reachable from the top navigation.
        page.goto(self._url("layer_dashboard"))
        self.assertTrue(page.locator("#layerDd").is_visible())
        self._shot("1-dashboard")

        # Choosing a flock fills the shed and receipt lists from the server.
        page.goto(self._url("layer_placement_add") + f"?flock={self.w['flock'].pk}")
        # The page arrives with the sheds already listed by name; wait for the list the server fills in after.
        page.wait_for_function(
            "[...document.querySelectorAll('#id_shed option')].some(o => o.textContent.includes('free'))")
        shed_labels = page.locator("#id_shed option").all_inner_texts()
        self.assertTrue(any("Shed A" in t and "6000 free" in t for t in shed_labels), shed_labels)
        page.wait_for_function(
            "[...document.querySelectorAll('#id_receipt option')].some(o => o.textContent.includes('left'))")
        receipt_labels = page.locator("#id_receipt option").all_inner_texts()
        self.assertTrue(any(self.receipt.receipt_no in t and "10050 left" in t for t in receipt_labels),
                        receipt_labels)

        page.select_option("#id_receipt", str(self.receipt.pk))
        page.select_option("#id_shed", str(self.w["shed_a"].pk))
        page.fill("#id_quantity", "6000")
        self._shot("2-placement-form")
        page.click("#layer-form button[type=submit]")
        page.wait_for_url("**/layer/placements/*/")
        self.assertIn("Draft", page.locator(".page-header-title .badge").first.inner_text())

        placement = LayerPlacement.objects.get()
        self.assertEqual((placement.quantity, placement.status), (6000, WorkflowDocument.DRAFT))
        self.assertIn("Placed 6,000 birds of flock", placement.narration)

        # Submit, then post, with the real buttons.
        page.click("button:has-text('Submit')")
        page.wait_for_selector(".page-header-title .badge:has-text('Submitted')")
        page.click("button:has-text('Post')")
        page.wait_for_selector(".page-header-title .badge:has-text('Posted')")
        self._shot("3-posted")

        flock = LayerFlock.objects.get(pk=self.w["flock"].pk)
        self.assertEqual(flock.live_birds(), 6000)
        self.assertEqual(flock.status, LayerFlock.ACTIVE)

        # The flock page, the dashboard and the receipt all agree.
        page.goto(self._url("layer_flock_detail", flock.pk))
        self.assertIn("6,000", page.locator(".fs-3").first.inner_text())
        page.goto(self._url("layer_chick_receipt_detail", self.receipt.pk))
        self.assertIn("Left to place: 4,050", page.locator("text=Left to place").first.inner_text())
        self._shot("4-receipt")
        self.assertEqual(self.errors, [])

    def test_editing_an_old_entry_keeps_its_shed_after_the_birds_have_left_it(self):
        page = self.page
        flock = self.w["flock"]
        post(make_placement(self.w, self.receipt, self.w["shed_a"], 100), self.admin)
        record = post(LayerDailyRecord.objects.create(date=date(2026, 3, 3), flock=flock, shed=self.w["shed_a"],
                                                      mortality=2, culls=0), self.admin)
        post(LayerBirdTransfer.objects.create(date=date(2026, 3, 4), flock=flock, from_shed=self.w["shed_a"],
                                              to_shed=self.w["shed_b"], quantity=98), self.admin)
        page.goto(self._url("layer_daily_record_edit", record.pk))
        # The page script replaces the list with the sheds the flock is in now, Shed B only, plus the entry's own.
        page.wait_for_function(
            "[...document.querySelectorAll('#id_shed option')].some(o => o.textContent.includes('of this flock'))")
        self.assertEqual(page.input_value("#id_shed"), str(self.w["shed_a"].pk))
        self.assertEqual(len(page.locator("#id_shed option").all_inner_texts()), 3)      # blank, B, its own A
        self.assertEqual(self.errors, [])

    def test_editing_an_old_placement_keeps_its_shed_and_receipt(self):
        page = self.page
        LayerShed.objects.filter(pk=self.w["shed_a"].pk).update(capacity=20000)
        placement = post(make_placement(self.w, self.receipt, self.w["shed_a"], 10050), self.admin)
        LayerShed.objects.filter(pk=self.w["shed_a"].pk).update(is_active=False)       # off since, and the receipt used up
        page.goto(self._url("layer_placement_edit", placement.pk))
        page.wait_for_function(
            "[...document.querySelectorAll('#id_shed option')].some(o => o.textContent.includes('free'))")
        page.wait_for_load_state("networkidle")
        self.assertEqual(page.input_value("#id_shed"), str(self.w["shed_a"].pk))
        self.assertEqual(page.input_value("#id_receipt"), str(self.receipt.pk))
        self.assertEqual(self.errors, [])

    def test_a_narrow_window_still_shows_the_lists_action_column_and_dates_sort_as_dates(self):
        page = self.page
        post(make_placement(self.w, self.receipt, self.w["shed_a"], 100), self.admin)
        for day in (date(2026, 3, 9), date(2026, 3, 10), date(2026, 4, 1)):
            post(LayerDailyRecord.objects.create(date=day, flock=self.w["flock"], shed=self.w["shed_a"],
                                                 mortality=1, culls=0), self.admin)
        page.set_viewport_size({"width": 700, "height": 900})
        page.goto(self._url("layer_daily_record_list"))
        page.wait_for_selector(".dataTables_wrapper .dt-buttons")
        cell = page.locator("table.layer-register tbody tr td:last-child").first
        cell.scroll_into_view_if_needed()
        place = """() => { const box = document.querySelector('.layer-scroll'),
            td = document.querySelector('table.layer-register tbody tr td:last-child'),
            a = td.getBoundingClientRect(), b = box.getBoundingClientRect();
            const hit = document.elementFromPoint(a.left + 8, a.top + a.height / 2);
            return [box.scrollWidth > box.clientWidth, a.right <= b.right + 1 && a.left >= b.left - 1,
                    !!hit && td.contains(hit), b.width > 500]; }"""
        # too wide to fit, yet Action is inside the table's box and on top, and the box has the page's full width
        self.assertEqual(page.evaluate(place), [True, True, True, True])
        dates = lambda: page.locator("table.layer-register tbody tr td:nth-child(2)").all_inner_texts()
        page.locator("table.layer-register thead th").nth(1).click()
        self.assertEqual(dates(), ["09-Mar-2026", "10-Mar-2026", "01-Apr-2026"])     # as text, April would come first
        self.assertEqual(self.errors, [])

    def test_over_capacity_post_is_refused_in_the_browser(self):
        page = self.page
        page.on("dialog", lambda d: d.accept())
        draft = LayerPlacement.objects.create(
            date=date(2026, 3, 2), flock=self.w["flock"], kind="receipt", receipt=self.receipt,
            shed=self.w["shed_a"], quantity=7000)               # shed holds 6,000
        page.goto(self._url("layer_placement_detail", draft.pk))
        page.click("button:has-text('Submit')")
        page.wait_for_selector(".page-header-title .badge:has-text('Submitted')")
        page.click("button:has-text('Post')")
        page.wait_for_selector("text=exceed its capacity")
        self._shot("5-capacity-refused")
        draft.refresh_from_db()
        self.assertEqual(draft.status, WorkflowDocument.SUBMITTED)
        self.assertEqual(self.w["flock"].live_birds(), 0)

    def test_production_standard_values_can_be_pasted_saved_and_activated(self):
        page = self.page
        page.on("dialog", lambda d: d.accept())
        from layer.models import LayerProductionStandard
        std = LayerProductionStandard.objects.create(breed=self.w["breed"], name="Guide 2026")
        page.goto(self._url("layer_standard_lines", std.pk))
        page.fill("textarea[name=rows]", "18,5,0.4,43,1450,88,0.7\n19,22,1.9,45,1520,95,0.8")
        page.click("button:has-text('Save values')")
        page.wait_for_selector("text=2 weekly rows saved")
        self._shot("6-standard-lines")
        page.goto(self._url("layer_standard_list"))
        page.click("button[title='Activate']")
        page.wait_for_selector("td .badge:has-text('Active')")
        std.refresh_from_db()
        self.assertEqual(std.status, "active")
        self.assertEqual(self.errors, [])
