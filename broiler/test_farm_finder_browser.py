"""The Farm Distance Finder on a phone-sized screen, in a real browser.

Phase 6 found these on a real handset: an address lookup that was down raised the
"could not save" toast, a swapped pin dragged the map over the Arctic, and a few
messages blamed the wrong thing. The pure rules are in static/js/__tests__; this
drives the pages themselves. Nothing here leaves this machine: the address service
is switched off, and the browser's location is a script.

Skipped automatically when Playwright or its Chromium build is absent.
"""
import json
import os
import re
import unittest

from django.contrib.auth import get_user_model
from django.contrib.sessions.backends.db import SessionStore
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings

from broiler.models import Branch, BroilerFarm, Farmer, Region, Supervisor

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


# A phone: narrow, touch, and a location the test controls.
PHONE = {"width": 412, "height": 915}

GPS_ERROR = """([code, permission]) => {
  Object.defineProperty(navigator, 'geolocation', {configurable: true, value: {
    getCurrentPosition: (ok, fail) => setTimeout(() => fail({code: code, message: 'x', PERMISSION_DENIED: 1, POSITION_UNAVAILABLE: 2, TIMEOUT: 3}), 10)
  }});
  Object.defineProperty(navigator, 'permissions', {configurable: true, value: {
    query: () => Promise.resolve({state: permission})
  }});
}"""

# Zoom of the map as the tiles it asked for say it is: the Esri address is .../tile/{z}/{y}/{x}.
TILE_ZOOM = """() => {
  const zooms = Array.from(document.querySelectorAll('#fd-map img.leaflet-tile'))
    .map(i => (i.src.match(/\\/tile\\/(\\d+)\\//) || [])[1]).filter(Boolean).map(Number);
  return zooms.length ? Math.max(...zooms) : null;
}"""


@unittest.skipUnless(_chromium_available(), "Playwright chromium not installed")
@override_settings(GEOCODING={"PROVIDER": "off"}, ROUTING={"PROVIDER": "straight"})
class PhoneBrowserCase(StaticLiveServerTestCase):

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

    def make_farm(self, name, lat, lng):
        return BroilerFarm.objects.create(
            branch=self.branch, supervisor=self.supervisor, farmer=self.farmer,
            region=self.region, line="L1", farm_name=name, farm_capacity=5000,
            farm_latitude=lat, farm_longitude=lng)

    def setUp(self):
        self.region = Region.objects.create(description="East")
        self.branch = Branch.objects.create(branch_name="Akbarpur", region=self.region, prefix="AKB")
        self.supervisor = Supervisor.objects.create(branch=self.branch, name="R. Verma")
        self.farmer = Farmer.objects.create(farmer_name="S. Yadav")
        self.near = self.make_farm("Near", 26.44, 82.53)
        self.far = self.make_farm("Far", 26.60, 82.90)

        admin = get_user_model().objects.create_superuser("fdphone", "f@x.com", "Str0ngPass!")
        store = SessionStore()
        store["_auth_user_id"] = str(admin.pk)
        store["_auth_user_backend"] = "django.contrib.auth.backends.ModelBackend"
        store["_auth_user_hash"] = admin.get_session_auth_hash()
        store.create()
        self.ctx = self._browser.new_context(viewport=PHONE, has_touch=True, is_mobile=True)
        self.ctx.add_cookies([{"name": "sessionid", "value": store.session_key,
                               "url": self.live_server_url}])
        self.page = self.ctx.new_page()
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))

    def tearDown(self):
        self.ctx.close()

    # -- helpers ------------------------------------------------------------

    def open_finder(self):
        self.page.goto(self.live_server_url + "/farm-distance-finder/", wait_until="networkidle")
        self.page.wait_for_selector("#fd-map .leaflet-tile-pane", state="attached", timeout=15000)
        self.page.wait_for_timeout(600)               # the opening fit and its zoom animation

    def pick_a_point(self):
        """Press Select on Map, then tap the middle of the map."""
        self.page.click("#fd-on-map")
        self.page.locator("#fd-map").scroll_into_view_if_needed()
        box = self.page.locator("#fd-map").bounding_box()
        # Off-centre, so the tap lands on bare map and not on a farm pin.
        self.page.mouse.click(box["x"] + box["width"] * 0.15, box["y"] + box["height"] * 0.15)

    def alert_text(self):
        self.page.wait_for_selector("#fd-alert:not(.d-none)", timeout=8000)
        return self.page.locator("#fd-alert").inner_text()


@unittest.skipUnless(_chromium_available(), "Playwright chromium not installed")
@override_settings(GEOCODING={"PROVIDER": "off"}, ROUTING={"PROVIDER": "straight"})
class FarmFinderPhoneTests(PhoneBrowserCase):
    """The Finder page."""

    # -- D1: the lookup is down ---------------------------------------------

    def test_a_down_address_lookup_says_so_and_never_claims_a_failed_save(self):
        seen = []
        self.page.on("request", lambda r: seen.append(r) if "/farm-distance-finder/reverse/" in r.url else None)
        self.open_finder()
        self.pick_a_point()
        text = self.alert_text()
        self.page.wait_for_timeout(800)               # long enough for a save toast to appear

        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0].method, "POST")
        self.assertEqual(seen[0].headers.get("x-bims-own-errors"), "1")
        self.assertIn("Address lookup is unavailable", text)
        self.assertIn("pickup point is still set", text)
        self.assertNotIn("not found", text.lower())
        page_text = self.page.locator("body").inner_text().lower()
        self.assertNotIn("could not save", page_text)
        self.assertNotIn("press save to try again", page_text)
        # The point itself survives: the lookup was only for its address.
        self.assertIn("Point on map", self.page.locator("#fd-pickup").inner_text())
        self.assertEqual(self.errors, [])

    def test_a_lost_connection_reads_as_a_sentence(self):
        self.page.route("**/farm-distance-finder/reverse/", lambda route: route.abort())
        self.open_finder()
        self.pick_a_point()
        text = self.alert_text()
        self.assertIn("Could not reach the server", text)
        self.assertNotIn("Failed to fetch", text)
        self.assertNotIn("could not save", self.page.locator("body").inner_text().lower())
        self.assertEqual(self.errors, [])

    # -- GPS ----------------------------------------------------------------

    def test_gps_denied_names_both_a_blocked_site_and_location_off(self):
        self.page.add_init_script(script=f"({GPS_ERROR})({json.dumps([1, 'denied'])})")
        self.open_finder()
        self.page.click("#fd-gps")
        text = self.alert_text()
        self.assertIn("blocked", text)
        self.assertIn("switched off on this device", text)

    def test_gps_allowed_but_refused_says_the_devices_location_is_off(self):
        self.page.add_init_script(script=f"({GPS_ERROR})({json.dumps([1, 'granted'])})")
        self.open_finder()
        self.page.click("#fd-gps")
        text = self.alert_text()
        self.assertIn("Location is switched off on this device", text)
        self.assertNotIn("blocked", text)

    def test_a_gps_timeout_is_still_a_timeout(self):
        self.page.add_init_script(script=f"({GPS_ERROR})({json.dumps([3, 'granted'])})")
        self.open_finder()
        self.page.click("#fd-gps")
        self.assertIn("took too long", self.alert_text())

    # -- D2: a bad pin must not decide where the map looks -------------------

    def test_a_swapped_pin_does_not_pull_the_map_over_the_arctic(self):
        self.make_farm("Swapped", 82.9, 26.6)         # latitude and longitude the wrong way round
        self.open_finder()
        zoom = self.page.evaluate(TILE_ZOOM)
        self.assertIsNotNone(zoom, "the map drew no tiles")
        # Framing latitudes 26-83 would need zoom 2 or 3; two farms 0.4 degrees apart sit near 10.
        self.assertGreaterEqual(zoom, 8)
        # And the page says which farm was left out of the view, instead of hiding it.
        self.assertIn("Swapped", self.page.locator("#fd-missing").inner_text())

    def test_a_saved_position_is_never_rewritten_by_looking_at_it(self):
        swapped = self.make_farm("Swapped", 82.9, 26.6)
        self.open_finder()
        swapped.refresh_from_db()
        self.assertEqual((swapped.farm_latitude, swapped.farm_longitude), (82.9, 26.6))

    def test_one_valid_farm_and_a_bad_one_centres_on_the_valid_one(self):
        self.near.delete()
        self.far.delete()
        valid = self.make_farm("Only", 26.44, 82.53)
        self.make_farm("Swapped", 82.9, 26.6)
        self.open_finder()
        self.assertGreaterEqual(self.page.evaluate(TILE_ZOOM), 8)
        self.assertTrue(valid.pk)

    def test_no_farm_with_a_usable_position_keeps_the_opening_view(self):
        self.near.delete()
        self.far.delete()
        self.make_farm("Swapped", 82.9, 26.6)
        self.open_finder()
        self.assertGreaterEqual(self.page.evaluate(TILE_ZOOM), 6)
        self.assertEqual(self.errors, [])

    # -- "Nearest" claims a verified position --------------------------------

    def measure_everything(self, statuses):
        """Press 'show distances to all farms', with the server's snap verdicts replaced."""
        def adjust(route):
            response = route.fetch()
            body = response.json()
            for row in body["rows"]:
                row["snap_status"] = statuses.get(row["name"], row["snap_status"])
            route.fulfill(response=response, body=json.dumps(body),
                          headers={**response.headers, "content-type": "application/json"})

        self.seen_compare = []
        self.page.on("response", lambda r: self.seen_compare.append((r.status, r.url))
                     if "/compare/" in r.url else None)
        self.page.route("**/farm-distance-finder/compare/", adjust)
        self.open_finder()
        self.pick_a_point()
        self.page.wait_for_selector("#fd-pickup .fw-semibold", timeout=8000)
        self.page.wait_for_selector("#fd-alert:not(.d-none)", timeout=8000)    # the lookup has answered
        self.page.click('.fd-tabs button[data-view="compare"]')
        self.page.check("#fd-show-inactive")        # the test farms have no open flock
        self.page.click("#fd-all")
        self.page.click("#fd-compare")
        try:
            self.page.wait_for_selector("#fd-rows tr td .badge", state="attached", timeout=15000)
        except Exception:
            self.fail("no badge; table: " + self.page.locator("#fd-rows").inner_text()[:400]
                      + " | alert: " + self.page.locator("#fd-alert").inner_text()
                      + " | compare: " + repr(self.seen_compare) + " | errors: " + repr(self.errors))
        return self.page.locator("#fd-rows").inner_text()

    def test_nearest_is_not_given_to_a_position_that_needs_checking(self):
        # Whichever farm the road figures put first is flagged; the other is sound.
        text = self.measure_everything({"Near": "review", "Far": "ok"})
        far_row = self.page.locator("#fd-rows tr", has_text="Far").first
        near_row = self.page.locator("#fd-rows tr", has_text="Near").first
        self.assertIn("Nearest", far_row.inner_text())
        self.assertNotIn("Nearest", near_row.inner_text())
        self.assertIn("Check position", near_row.inner_text())
        self.assertNotIn("unverified", text)

    def test_when_every_figure_is_unverified_the_badge_says_so(self):
        text = self.measure_everything({"Near": "review", "Far": "review"})
        self.assertIn("Nearest (unverified)", text)
        self.assertTrue(re.search(r"Nearest\s*\(unverified\)", text))


GPS_FIX = """() => {
  Object.defineProperty(navigator, 'geolocation', {configurable: true, value: {
    getCurrentPosition: (ok) => setTimeout(() => ok({coords: {latitude: 26.43, longitude: 82.52, accuracy: 8}}), 10)
  }});
}"""


@unittest.skipUnless(_chromium_available(), "Playwright chromium not installed")
@override_settings(ROUTING={"PROVIDER": "straight"})
class RoutePlannerPhoneTests(PhoneBrowserCase):
    """The Route Planner's own wording, on the same phone."""

    def plan(self, adjust=None):
        if adjust:
            self.page.route("**/farm-map-planner/calculate/", adjust)
        self.page.add_init_script(script=f"({GPS_FIX})()")
        self.page.goto(self.live_server_url + "/farm-map-planner/", wait_until="networkidle")
        self.page.wait_for_selector(".fmp-check", state="attached", timeout=15000)
        self.page.click("#fmp-my-location")
        self.page.wait_for_function(
            "document.getElementById('fmp-start-label').textContent.indexOf('My Location') !== -1")
        self.page.evaluate("document.getElementById('fmp-all').click()")
        self.page.evaluate("document.getElementById('fmp-calculate').click()")
        self.page.wait_for_selector("#fmp-basis-note", state="attached", timeout=15000)
        return self.page.locator("#fmp-basis-note").inner_text()

    def test_straight_line_fallback_never_calls_itself_road(self):
        said = self.plan()
        self.assertIn("straight-line estimates", said)
        self.assertIn("not road distances", said)
        self.assertNotIn("are road distances", said)

    def test_a_road_answer_is_called_road_distances(self):
        def as_road(route):
            response = route.fetch()
            body = response.json()
            body.update({"estimated": False, "basis": "road", "provider": "osrm"})
            route.fulfill(response=response, body=json.dumps(body),
                          headers={**response.headers, "content-type": "application/json"})

        said = self.plan(as_road)
        self.assertIn("road distances (osrm)", said)
        self.assertNotIn("straight-line", said)

    def test_a_planner_calculation_that_fails_does_not_claim_a_failed_save(self):
        self.page.route("**/farm-map-planner/calculate/", lambda route: route.fulfill(
            status=503, content_type="application/json",
            body=json.dumps({"error": "The route service is not answering."})))
        self.page.add_init_script(script=f"({GPS_FIX})()")
        self.page.goto(self.live_server_url + "/farm-map-planner/", wait_until="networkidle")
        self.page.wait_for_selector(".fmp-check", state="attached", timeout=15000)
        self.page.evaluate("document.getElementById('fmp-all').click()")
        self.page.evaluate("document.getElementById('fmp-calculate').click()")
        self.page.wait_for_timeout(1200)
        page_text = self.page.locator("body").inner_text().lower()
        self.assertIn("route service is not answering", page_text)
        self.assertNotIn("could not save", page_text)

    def test_planner_gps_blocked_vs_device_location_off(self):
        for state, wanted, unwanted in (("denied", "blocked", "took too long"),
                                        ("granted", "switched off on this device", "blocked")):
            with self.subTest(state):
                page = self.ctx.new_page()
                page.add_init_script(script=f"({GPS_ERROR})({json.dumps([1, state])})")
                page.goto(self.live_server_url + "/farm-map-planner/", wait_until="networkidle")
                page.wait_for_selector("#fmp-my-location", timeout=15000)
                page.click("#fmp-my-location")
                page.wait_for_selector(".alert:has-text('Location')", timeout=8000)
                text = page.locator(".alert:has-text('Location')").first.inner_text()
                self.assertIn(wanted, text)
                self.assertNotIn(unwanted, text)
                page.close()


DELAYED_FIX = """() => {
  window.__arrive = null;
  Object.defineProperty(navigator, 'geolocation', {configurable: true, value: {
    getCurrentPosition: (ok) => { window.__arrive = () => ok({coords: {latitude: 26.43, longitude: 82.52, accuracy: 8}}); }
  }});
}"""


@unittest.skipUnless(_chromium_available(), "Playwright chromium not installed")
@override_settings(GEOCODING={"PROVIDER": "off"}, ROUTING={"PROVIDER": "straight"})
class ClearTests(PhoneBrowserCase):
    """Clear on the full Finder and on the dashboard card: it puts the screen back as it
    opened and touches nothing that is stored."""

    def setUp(self):
        super().setUp()
        from broiler.models import FarmPickupPoint
        self.user = get_user_model().objects.get(username="fdphone")
        self.branch.latitude, self.branch.longitude = 26.43, 82.53
        self.branch.save()
        self.saved_point = FarmPickupPoint.objects.create(
            name="Gate 2", latitude=26.50, longitude=82.60, address="Road", created_by=self.user)

    # -- helpers ------------------------------------------------------------

    def stored(self):
        """Everything Clear must leave alone, as plain values."""
        from broiler.models import FarmPickupPoint, FarmRoute, FarmRouteStop
        return {
            "farms": sorted(BroilerFarm.objects.values_list("farm_name", "farm_latitude", "farm_longitude")),
            "points": sorted(FarmPickupPoint.objects.values_list("name", "latitude", "longitude", "address")),
            "routes": FarmRoute.objects.count(), "stops": FarmRouteStop.objects.count(),
        }

    def choose(self, selector, value):
        """Choose in a searchable list the way the page's own script reads it."""
        self.page.evaluate(
            "([s, v]) => { const e = document.querySelector(s); e.value = v;"
            " e.dispatchEvent(new Event('change', {bubbles: true})); }", [selector, value])

    def choose_second(self, selector):
        self.choose(selector, self.page.evaluate(
            "s => document.querySelector(s).options[1].value", selector))

    def clear(self):
        self.page.locator("#fd-reset").click()
        self.page.wait_for_timeout(150)

    def clear_is_off(self):
        return self.page.locator("#fd-reset").is_disabled()

    def pickup_text(self):
        return self.page.locator("#fd-pickup").inner_text()

    def pick_and_wait(self):
        self.pick_a_point()
        self.page.wait_for_selector("#fd-pickup .fw-semibold", timeout=8000)

    def route_lines(self):
        return self.page.locator("#fd-map .leaflet-overlay-pane path").count()

    def watch_dialogs(self, accept=True):
        seen = []

        def on_dialog(dialog):
            seen.append(dialog.message)
            dialog.accept() if accept else dialog.dismiss()
        self.page.on("dialog", on_dialog)
        return seen

    def tick_farms_and_compare(self):
        self.page.click('.fd-tabs button[data-view="compare"]')
        self.page.check("#fd-show-inactive")           # the test farms have no open flock
        self.page.click("#fd-all")
        self.page.click("#fd-compare")
        self.page.wait_for_selector("#fd-rows tr td.text-end", timeout=15000)

    # -- the full Finder ----------------------------------------------------

    def test_the_button_is_in_the_map_toolbar_and_off_until_there_is_something_to_clear(self):
        self.open_finder()
        self.assertIn("Clear", self.page.locator("#fd-reset").inner_text())
        self.assertTrue(self.clear_is_off())
        self.pick_and_wait()
        self.assertFalse(self.clear_is_off())
        self.clear()
        self.assertTrue(self.clear_is_off())
        self.assertIn("No pickup point chosen yet", self.pickup_text())
        self.assertEqual(self.errors, [])

    def test_the_button_can_be_pressed_on_a_phone_without_scrolling_sideways(self):
        self.open_finder()
        self.page.locator("#fd-reset").scroll_into_view_if_needed()
        box = self.page.locator("#fd-reset").bounding_box()
        self.assertGreaterEqual(box["x"], 0)
        self.assertLessEqual(box["x"] + box["width"], PHONE["width"])
        self.assertGreaterEqual(box["height"], 24)
        self.assertFalse(self.page.evaluate(
            "document.documentElement.scrollWidth > document.documentElement.clientWidth"))

    def test_clear_after_a_completed_single_farm_search(self):
        self.open_finder()
        self.pick_and_wait()
        self.page.check("#fd-show-inactive")
        self.choose_second("#fd-farm")
        self.page.click("#fd-calculate")
        self.page.wait_for_selector("#fd-result .fd-headline", timeout=15000)
        self.assertGreater(self.route_lines(), 0)
        before = self.stored()
        self.clear()
        self.assertEqual(self.page.locator("#fd-result").inner_text().strip(), "")
        self.assertEqual(self.page.input_value("#fd-farm"), "")
        self.assertEqual(self.route_lines(), 0)
        self.assertIn("No pickup point chosen yet", self.pickup_text())
        self.assertFalse(self.page.is_checked("#fd-show-inactive"))
        self.assertTrue(self.clear_is_off())
        self.assertEqual(self.stored(), before)
        self.assertEqual(self.errors, [])

    def test_clear_after_ticking_several_farms_and_comparing(self):
        self.open_finder()
        self.pick_and_wait()
        self.tick_farms_and_compare()
        self.assertEqual(self.page.inner_text("#fd-picked"), "2")
        dialogs = self.watch_dialogs()
        before = self.stored()
        self.clear()
        self.assertEqual(dialogs, [])                  # two ticks are easy to redo: no question asked
        self.assertEqual(self.page.inner_text("#fd-picked"), "0")
        self.assertEqual(self.page.locator("#fd-picker input:checked").count(), 0)
        self.assertIn("Choose a pickup point", self.page.locator("#fd-rows").inner_text())
        self.assertEqual(self.page.locator("#fd-stats").inner_text().count("—"), 4)
        self.assertEqual(self.stored(), before)
        # No stale figures anywhere: the table, the stats and the map all say there is nothing.
        self.assertNotIn(" km", self.page.locator("#fd-rows").inner_text())
        self.assertEqual(self.errors, [])

    def test_clear_after_a_gps_pickup(self):
        self.page.add_init_script(script=f"({GPS_FIX})()")
        self.open_finder()
        self.page.click("#fd-gps")
        self.page.wait_for_function("document.getElementById('fd-pickup').textContent.indexOf('My Location') !== -1")
        self.assertFalse(self.clear_is_off())
        self.clear()
        self.assertIn("No pickup point chosen yet", self.pickup_text())
        self.assertFalse(self.page.locator("#fd-alert").is_visible())
        self.assertTrue(self.clear_is_off())
        self.assertEqual(self.errors, [])

    def test_clear_after_typing_coordinates_asks_first_and_keeps_them_if_you_say_no(self):
        self.open_finder()
        self.pick_and_wait()
        self.page.click("#fd-edit")
        self.page.fill("#fd-edit-lat", "26.50")
        self.page.fill("#fd-edit-lng", "82.55")
        dialogs = self.watch_dialogs(accept=False)
        self.clear()
        self.assertEqual(len(dialogs), 1)
        self.assertIn("coordinates you typed", dialogs[0])
        self.assertIn("not touched", dialogs[0])
        self.assertEqual(self.page.input_value("#fd-edit-lat"), "26.50")      # nothing was lost
        self.assertIn("Point on map", self.pickup_text())

    def test_clear_after_typing_coordinates_clears_them_when_you_say_yes(self):
        self.open_finder()
        self.pick_and_wait()
        self.page.click("#fd-edit")
        self.page.fill("#fd-edit-lat", "26.50")
        self.page.fill("#fd-edit-lng", "82.55")
        dialogs = self.watch_dialogs(accept=True)
        before = self.stored()
        self.clear()
        self.assertEqual(len(dialogs), 1)
        self.assertEqual(self.page.input_value("#fd-edit-lat"), "")
        self.assertEqual(self.page.input_value("#fd-edit-lng"), "")
        self.assertFalse(self.page.locator("#fd-pickup-edit").is_visible())
        self.assertIn("No pickup point chosen yet", self.pickup_text())
        self.assertEqual(self.stored(), before)

    def test_coordinates_that_were_applied_are_not_asked_about(self):
        self.open_finder()
        self.pick_and_wait()
        self.page.click("#fd-edit")
        self.page.fill("#fd-edit-lat", "26.50")
        self.page.fill("#fd-edit-lng", "82.55")
        self.page.click("#fd-edit-apply")
        self.assertIn("26.5", self.pickup_text())
        dialogs = self.watch_dialogs()
        self.clear()
        self.assertEqual(dialogs, [])
        self.assertIn("No pickup point chosen yet", self.pickup_text())

    def test_a_long_hand_ticked_list_is_asked_about(self):
        for n in range(10):
            self.make_farm(f"Extra {n}", 26.45 + n / 100, 82.55)
        self.open_finder()
        self.pick_and_wait()
        self.page.click('.fd-tabs button[data-view="compare"]')
        self.page.check("#fd-show-inactive")
        self.page.click("#fd-all")
        self.assertEqual(self.page.inner_text("#fd-picked"), "12")
        dialogs = self.watch_dialogs(accept=False)
        self.clear()
        self.assertEqual(len(dialogs), 1)
        self.assertIn("12 ticked farms", dialogs[0])
        self.assertEqual(self.page.inner_text("#fd-picked"), "12")

    def test_clear_resets_the_typed_address_and_the_converter_and_the_filters(self):
        self.open_finder()
        self.page.click("#fd-by-address")
        self.page.fill("#fd-search", "Tanda")
        self.assertFalse(self.clear_is_off())            # typing alone is enough
        self.page.click('.fd-tabs button[data-view="converter"]')
        self.page.fill("#fd-coords", "26.435822, 82.524681")
        self.page.click("#fd-convert")
        self.assertIn("Decimal degrees", self.page.locator("#fd-converted").inner_text())
        self.page.click('.fd-tabs button[data-view="compare"]')
        self.choose_second("#fd-branch")
        self.page.fill("#fd-farm-search", "Near")
        self.clear()
        self.assertEqual(self.page.input_value("#fd-search"), "")
        self.assertEqual(self.page.input_value("#fd-coords"), "")
        self.assertEqual(self.page.locator("#fd-converted").inner_text().strip(), "")
        self.assertEqual(self.page.input_value("#fd-branch"), "")
        self.assertEqual(self.page.input_value("#fd-farm-search"), "")
        self.assertFalse(self.page.locator("#fd-search-box").is_visible())
        self.assertTrue(self.clear_is_off())

    def test_the_map_goes_back_to_the_opening_view(self):
        self.open_finder()
        opening = self.page.evaluate(TILE_ZOOM)
        self.pick_and_wait()
        self.page.evaluate("document.querySelector('#fd-map .leaflet-control-zoom-in').click()")
        self.page.evaluate("document.querySelector('#fd-map .leaflet-control-zoom-in').click()")
        self.page.wait_for_timeout(500)
        self.assertGreater(self.page.evaluate(TILE_ZOOM), opening)
        self.clear()
        self.page.wait_for_timeout(700)
        self.assertEqual(self.page.evaluate(TILE_ZOOM), opening)

    def test_an_address_list_still_on_its_way_does_not_come_back_after_clear(self):
        held = []
        self.page.route("**/farm-distance-finder/search/", lambda route: held.append(route))
        self.open_finder()
        self.page.click("#fd-by-address")
        self.page.fill("#fd-search", "Tanda")
        self.page.click("#fd-search-go")
        self.page.wait_for_timeout(300)
        self.assertEqual(len(held), 1)
        self.clear()
        held[0].fulfill(status=200, content_type="application/json", body=json.dumps(
            {"results": [{"label": "Tanda, Ambedkar Nagar", "latitude": 26.55, "longitude": 82.65}]}))
        self.page.wait_for_timeout(400)
        self.assertEqual(self.page.locator("#fd-search-results").inner_text().strip(), "")
        self.assertIn("No pickup point chosen yet", self.pickup_text())
        self.assertEqual(self.errors, [])

    def test_a_gps_fix_still_on_its_way_does_not_come_back_after_clear(self):
        self.page.add_init_script(script=f"({DELAYED_FIX})()")
        self.open_finder()
        self.page.click("#fd-gps")
        self.page.click("#fd-by-address")
        self.page.fill("#fd-search", "x")                 # gives Clear something to do while the device is looking
        self.clear()
        self.page.evaluate("window.__arrive()")
        self.page.wait_for_timeout(400)
        self.assertIn("No pickup point chosen yet", self.pickup_text())

    def test_saved_points_and_the_recently_used_list_survive_clear(self):
        self.open_finder()
        self.pick_and_wait()
        self.alert_text()                              # the address lookup has answered, so the point is remembered
        self.clear()
        options = self.page.locator("#fd-places option").all_inner_texts()
        self.assertIn("Gate 2", options)
        self.assertIn("Point on map", options)        # recently used is history, not a search
        self.assertEqual(self.page.input_value("#fd-places"), "")

    def test_the_finder_does_not_open_with_a_result_left_over_from_the_widget_or_a_clear(self):
        self.open_finder()
        self.pick_and_wait()
        self.clear()
        self.page.reload(wait_until="networkidle")
        self.page.wait_for_selector("#fd-map .leaflet-tile-pane", state="attached", timeout=15000)
        self.assertIn("No pickup point chosen yet", self.pickup_text())
        self.assertTrue(self.clear_is_off())

    # -- the dashboard card ---------------------------------------------------

    def open_dashboard(self):
        # The card lists only farms with a running batch, so the near farm is given one.
        from datetime import date, timedelta
        from broiler.models import BroilerBatch
        BroilerBatch.objects.create(broiler_farm=self.near, batch_name="NEAR-1",
                                    start_date=date.today() - timedelta(days=10))
        self.page.goto(self.live_server_url + "/dashboard/", wait_until="networkidle")
        self.page.wait_for_selector("#fdw-map .leaflet-tile-pane", state="attached", timeout=20000)
        self.page.wait_for_function("document.getElementById('fdw-farm').options.length > 1", timeout=15000)

    def test_the_dashboard_card_has_clear_in_its_header_and_it_works(self):
        self.open_dashboard()
        clear = self.page.locator("#fdw-clear")
        self.assertTrue(clear.is_disabled())
        self.assertEqual(clear.evaluate("n => n.closest('.card-header') !== null"), True)
        self.choose("#fdw-from", f"office:{self.branch.pk}")
        self.choose_second("#fdw-farm")
        self.page.click("#fdw-go")
        self.page.wait_for_function("document.getElementById('fdw-result').textContent.indexOf(' km') !== -1", timeout=15000)
        self.assertFalse(clear.is_disabled())
        before = self.stored()
        clear.click()
        self.page.wait_for_timeout(200)
        self.assertEqual(self.page.locator("#fdw-result").inner_text().strip(), "")
        self.assertEqual(self.page.input_value("#fdw-from"), "gps")
        self.assertEqual(self.page.input_value("#fdw-farm"), "")
        self.assertTrue(clear.is_disabled())
        self.assertEqual(self.stored(), before)
        self.assertEqual(self.errors, [])

    def test_the_dashboard_card_and_the_finder_start_empty_after_a_clear(self):
        self.open_dashboard()
        self.choose("#fdw-from", f"office:{self.branch.pk}")
        self.page.locator("#fdw-clear").click()
        self.open_finder()
        self.assertIn("No pickup point chosen yet", self.pickup_text())
        self.assertEqual(self.page.locator("#fd-result").inner_text().strip(), "")

    def test_the_map_runs_to_the_bottom_of_a_card_that_a_taller_card_stretches(self):
        self.page.set_viewport_size({"width": 1500, "height": 900})
        self.open_dashboard()
        # Beside a taller card the Finder card is stretched; give it that much room.
        self.page.evaluate("document.getElementById('fdw').parentNode.style.height = '760px'")
        self.page.wait_for_timeout(500)
        gap = self.page.evaluate("""() => {
          const card = document.getElementById('fdw').getBoundingClientRect();
          const map = document.getElementById('fdw-map').getBoundingClientRect();
          const column = document.querySelector('#fdw .fdw-mapcol').getBoundingClientRect();
          const left = document.querySelector('#fdw .fdw-grid > div').getBoundingClientRect();
          return {below_map: card.bottom - map.bottom, column_vs_left: Math.abs(column.bottom - left.bottom),
                  card: card.height};
        }""")
        self.assertGreater(gap["card"], 700)
        self.assertLess(gap["below_map"], 24)          # the card's own padding and border, not a blank band
        self.assertLess(gap["column_vs_left"], 2)      # the map column ends where the control column ends
