"""Farm Distance Finder.

Nothing here touches the network: roads come from a fake provider or the
straight-line one, and the address service is patched out.
"""
import io
import json
from datetime import datetime, timedelta, timezone
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from broiler.models import (Branch, BroilerFarm, Farmer, FarmPickupPoint, Region,
                            RoutingUserUsage, Supervisor)
from broiler.services import farm_distance, geocoding
from broiler.services import routing_control as control
from broiler.services.route_planner import plan_route
from broiler.services.routing import (BaseProvider, GoogleProvider, OSRMProvider,
                                      RouteService, RoutingError, StraightLineProvider)
from user.models import (GroupAccessProfile, GroupTabPermission,
                         UserDashboardWidget, UserProfile)

TAB = "farm_distance_finder"
ORIGIN = {"latitude": 26.43, "longitude": 82.52, "label": "Akbarpur"}


class FakeRoads(BaseProvider):
    """Road distance = 100 km per degree of latitude plus longitude."""

    name = "fake"
    table_points = 6

    def __init__(self):
        self.batches = []

    def table(self, origins, destinations):
        self.batches.append(len(destinations))
        km = [[round(100 * (abs(o[0] - d[0]) + abs(o[1] - d[1])), 2) for d in destinations]
              for o in origins]
        return km, [[int(v * 2) for v in row] for row in km]


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.region = Region.objects.create(description="East")
        self.branch = Branch.objects.create(branch_name="Akbarpur", region=self.region,
                                            prefix="AKB")
        self.other = Branch.objects.create(branch_name="Bahraich", region=self.region,
                                           prefix="BHR")
        self.farmer = Farmer.objects.create(farmer_name="S. Yadav")
        self.near = self.farm("Near", self.branch, 26.44, 82.53)
        self.far = self.farm("Far", self.branch, 26.60, 82.90)
        self.theirs = self.farm("Theirs", self.other, 27.00, 81.50)
        self.unpinned = self.farm("Unpinned", self.branch, None, None)

    def farm(self, name, branch, lat, lng):
        sup, _ = Supervisor.objects.get_or_create(branch=branch, name=f"{branch.branch_name} sup")
        return BroilerFarm.objects.create(
            branch=branch, supervisor=sup, farmer=self.farmer, region=self.region,
            line="L1", farm_name=name, farm_capacity=5000,
            farm_latitude=lat, farm_longitude=lng)

    def admin(self):
        user = get_user_model().objects.create_superuser("fd_admin", "a@x.com", "Str0ngPass!")
        self.client.force_login(user)
        return user

    def member(self, name, branches=None, **rights):
        user = get_user_model().objects.create_user(name, f"{name}@x.com", "Str0ngPass!")
        group = Group.objects.create(name=name)
        user.groups.add(group)
        access = GroupAccessProfile.objects.create(group=group, all_branches=branches is None)
        if branches:
            access.branches.add(*branches)
        GroupTabPermission.objects.create(group=group, tab_code=TAB,
                                          **{f"can_{r}": True for r in rights})
        self.client.force_login(user)
        return user

    def post(self, name, body, *args):
        return self.client.post(reverse(name, args=args), data=json.dumps(body),
                                content_type="application/json")


class FarmListTests(Base):
    def test_unpinned_farms_are_listed_apart_and_given_no_position(self):
        self.admin()
        data = self.client.get(reverse("farm_distance_farms")).json()
        self.assertEqual([f["name"] for f in data["gps_missing"]], ["Unpinned"])
        self.assertIsNone(data["gps_missing"][0]["latitude"])
        self.assertNotIn("Unpinned", [f["name"] for f in data["farms"]])

    def test_a_branch_limited_login_sees_only_its_own_farms(self):
        self.member("clerk", [self.branch], view=True)
        data = self.client.get(reverse("farm_distance_farms")).json()
        self.assertEqual(sorted(f["name"] for f in data["farms"]), ["Far", "Near"])

    def test_the_page_renders_with_its_tools(self):
        self.admin()
        for view in ("", "?view=map", "?view=geofence", "?view=converter", "?view=nonsense"):
            response = self.client.get(reverse("farm_distance_finder") + view)
            self.assertContains(response, 'id="fd-map"')

    def test_it_sits_in_the_broiler_route_planner_sub_nav(self):
        self.admin()
        link = f'href="{reverse("farm_distance_finder")}"'
        for page in ("farm_map_planner", "route_history", "farm_distance_finder"):
            html = self.client.get(reverse(page)).content.decode()
            self.assertIn('class="module-subnav"', html)
            self.assertIn(link, html)
        # Under Broiler the tools have one submenu of their own, not a place in Reports.
        html = self.client.get(reverse("dashboard")).content.decode()
        start = html.index('id="broilerUtilitiesDd"')
        submenu = html[start:html.index("</ul>", start)]
        for name in ("my_route_today", "farm_map_planner", "farm_distance_finder",
                     "route_history", "route_reports", "visit_analytics"):
            self.assertIn(f'href="{reverse(name)}"', submenu)
        self.assertIn("Tools &amp; Utilities", html)
        self.assertNotIn("broilerFarmRoutePlannerDd", html)
        self.assertNotIn('id="toolsDd"', html)

    def test_the_breadcrumb_names_the_menu_it_sits_in(self):
        self.admin()
        for page in ("farm_distance_finder", "farm_map_planner", "route_history"):
            html = self.client.get(reverse(page)).content.decode()
            self.assertIn("Tools &amp; Utilities", html, page)

    def test_the_planner_and_saved_routes_are_not_repeated_on_the_page(self):
        self.admin()
        response = self.client.get(reverse("farm_distance_finder"))
        self.assertNotContains(response, 'data-view="planner"')
        self.assertNotContains(response, "Saved Routes")
        # What the pickup point and ticked farms are handed over with.
        self.assertContains(response, 'id="fd-open-planner"')

    def test_a_login_without_the_tab_is_refused(self):
        user = self.member("outsider", view=True)
        GroupTabPermission.objects.filter(group__user=user).update(tab_code="farm_map_planner")
        self.assertNotEqual(self.client.get(reverse("farm_distance_farms")).status_code, 200)
        self.assertNotEqual(self.post("farm_distance_compare",
                                      {"origin": ORIGIN, "farm_ids": [self.near.id]}).status_code, 200)


@override_settings(ROUTING={"PROVIDER": "straight"})
class CalculationTests(Base):
    def test_a_view_only_login_may_calculate(self):
        """These are POSTs that only read, so View is enough."""
        self.member("viewer", view=True)
        for name, body in (
                ("farm_distance_calculate", {"origin": ORIGIN, "farm_id": self.near.id}),
                ("farm_distance_compare", {"origin": ORIGIN, "farm_ids": [self.near.id]}),
                ("farm_distance_matrix", {"origins": [ORIGIN], "farm_ids": [self.near.id]})):
            with self.subTest(name=name):
                self.assertEqual(self.post(name, body).status_code, 200)

    def test_a_straight_line_answer_says_so(self):
        self.admin()
        data = self.post("farm_distance_calculate",
                         {"origin": ORIGIN, "farm_id": self.near.id}).json()
        self.assertEqual(data["basis"], "straight")
        self.assertLess(data["straight_km"], data["distance_km"])

    def test_another_branch_s_farm_cannot_be_measured_by_id(self):
        self.member("clerk2", [self.branch], view=True)
        for name, body in (
                ("farm_distance_calculate", {"origin": ORIGIN, "farm_id": self.theirs.id}),
                ("farm_distance_compare", {"origin": ORIGIN, "farm_ids": [self.theirs.id]}),
                ("farm_distance_matrix", {"origins": [ORIGIN], "farm_ids": [self.theirs.id]})):
            with self.subTest(name=name):
                self.assertEqual(self.post(name, body).status_code, 403)

    def test_a_farm_with_no_pin_is_refused_by_name(self):
        self.admin()
        response = self.post("farm_distance_calculate",
                             {"origin": ORIGIN, "farm_id": self.unpinned.id})
        self.assertEqual(response.status_code, 422)
        self.assertIn("Unpinned", response.json()["error"])

    def test_bad_pickup_points_are_refused(self):
        self.admin()
        for origin in ({}, {"latitude": 0, "longitude": 0}, {"latitude": 91, "longitude": 10},
                       {"latitude": "x", "longitude": "y"}):
            with self.subTest(origin=origin):
                response = self.post("farm_distance_calculate",
                                     {"origin": origin, "farm_id": self.near.id})
                self.assertEqual(response.status_code, 400)

    def test_compare_puts_the_nearest_first_and_averages(self):
        self.admin()
        data = self.post("farm_distance_compare",
                         {"origin": ORIGIN, "farm_ids": [self.far.id, self.near.id]}).json()
        self.assertEqual([r["name"] for r in data["rows"]], ["Near", "Far"])
        self.assertEqual(data["summary"]["nearest"], self.near.id)
        self.assertEqual(data["summary"]["farthest"], self.far.id)


class RoadTableTests(Base):
    def test_a_long_list_is_asked_for_in_batches_and_reassembled(self):
        roads = FakeRoads()
        points = [(26.4 + i / 100, 82.5) for i in range(12)]
        with mock.patch.object(farm_distance, "get_provider", return_value=roads):
            answer = farm_distance.table([(26.4, 82.5)], points)
        self.assertEqual(roads.batches, [5, 5, 2])
        self.assertEqual(answer["distance_km"][0], [float(i) for i in range(12)])
        self.assertEqual(answer["basis"], "road")

    def test_an_unreachable_farm_is_none_not_nought(self):
        class Island(FakeRoads):
            def table(self, origins, destinations):
                return [[None] * len(destinations)], [[None] * len(destinations)]

        self.admin()
        with mock.patch.object(farm_distance, "get_provider", return_value=Island()):
            data = self.post("farm_distance_compare",
                             {"origin": ORIGIN, "farm_ids": [self.near.id]}).json()
        self.assertIsNone(data["rows"][0]["distance_km"])
        self.assertIsNone(data["summary"])

    def test_a_failed_provider_is_an_estimate_and_is_not_remembered(self):
        class Down(FakeRoads):
            def table(self, origins, destinations):
                raise RoutingError("down")

        points = [(26.44, 82.53)]
        with mock.patch.object(farm_distance, "get_provider", return_value=Down()):
            first = farm_distance.table([(26.43, 82.52)], points)
        with mock.patch.object(farm_distance, "get_provider", return_value=FakeRoads()):
            second = farm_distance.table([(26.43, 82.52)], points)
        self.assertEqual((first["basis"], second["basis"]), ("straight", "road"))

    @override_settings(ROUTING={"PROVIDER": "osrm", "ALLOW_STRAIGHT_LINE_FALLBACK": False})
    def test_with_estimates_switched_off_a_failure_is_an_error(self):
        self.admin()
        with mock.patch.object(OSRMProvider, "table_detail", side_effect=RoutingError("down")):
            response = self.post("farm_distance_compare",
                                 {"origin": ORIGIN, "farm_ids": [self.near.id]})
        self.assertEqual(response.status_code, 503)


class ProviderChoiceTests(TestCase):
    def test_only_choices_the_provider_can_honour_are_offered(self):
        with override_settings(ROUTING={"PROVIDER": "osrm"}):
            self.assertEqual([k for k, _l in farm_distance.preferences()], ["fastest"])
        with override_settings(ROUTING={"PROVIDER": "google", "API_KEY": "k", "DAILY_LIMIT": 100}):
            self.assertNotIn("shortest", [k for k, _l in farm_distance.preferences()])
        with override_settings(ROUTING={"PROVIDER": "straight"}):
            self.assertEqual(farm_distance.preferences(), [])

    def test_a_choice_not_offered_is_refused_not_ignored(self):
        with self.assertRaises(RoutingError):
            OSRMProvider().route_with([(26.4, 82.5), (26.5, 82.6)], "avoid_tolls")

    def test_google_is_asked_to_avoid_tolls(self):
        reply = {"status": "OK", "routes": [{"summary": "NH 27", "overview_polyline": {"points": ""},
                 "legs": [{"distance": {"value": 1000}, "duration": {"value": 60}}]}]}
        with mock.patch.object(GoogleProvider, "_get", return_value=reply) as get:
            result = GoogleProvider("k").route_with([(26.4, 82.5), (26.5, 82.6)], "avoid_tolls")
        self.assertEqual(get.call_args.args[1]["avoid"], "tolls")
        self.assertEqual(result.summary, "NH 27")

    def test_osrm_table_asks_only_origins_to_destinations(self):
        reply = {"code": "Ok", "distances": [[1500, None]], "durations": [[120, None]]}
        with mock.patch.object(OSRMProvider, "_get", return_value=reply) as get:
            km, minutes = OSRMProvider().table([(26.4, 82.5)], [(26.5, 82.6), (26.6, 82.7)])
        self.assertEqual((km, minutes), ([[1.5, None]], [[2, None]]))
        self.assertEqual(get.call_args.args[1]["sources"], "0")
        self.assertEqual(get.call_args.args[1]["destinations"], "1;2")


class AddressTests(Base):
    def setUp(self):
        super().setUp()
        self.admin()

    def test_search_returns_places(self):
        found = [{"display_name": "Tanda, Ambedkar Nagar", "lat": "26.55", "lon": "82.65"}]
        with mock.patch.object(geocoding, "_nominatim", return_value=found):
            data = self.post("farm_distance_search", {"q": "Tanda"}).json()
        self.assertEqual(data["results"][0]["latitude"], 26.55)

    def test_two_letters_are_not_sent_anywhere(self):
        with mock.patch.object(geocoding, "_nominatim") as ask:
            response = self.post("farm_distance_search", {"q": "Ta"})
        self.assertEqual(response.status_code, 503)
        ask.assert_not_called()

    @override_settings(GEOCODING={"PROVIDER": "off"})
    def test_search_can_be_switched_off(self):
        response = self.post("farm_distance_reverse", ORIGIN)
        self.assertEqual(response.status_code, 503)

    # The limit counts requests per login in one clock minute: the counter row is keyed by
    # control.minute_start() (the time with seconds cut off). A test that sends its 41 requests
    # in real time fails whenever they straddle a minute boundary, so the clock the counter reads
    # is fixed here and the minute is moved by hand.
    MINUTE_A = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
    MINUTE_B = MINUTE_A + timedelta(minutes=1)

    def search_codes(self, minute, count):
        """Status codes of ``count`` address searches made inside one logical ``minute``."""
        with mock.patch.object(geocoding, "search", return_value=[]), \
                mock.patch.object(control, "minute_start", return_value=minute):
            return [self.post("farm_distance_search", {"q": "Tanda"}).status_code
                    for _ in range(count)]

    def limited(self):
        return override_settings(ROUTING=dict(settings.ROUTING, USER_REQUESTS_PER_MINUTE=40))

    def test_calls_are_limited_per_login(self):
        with self.limited():
            codes = self.search_codes(self.MINUTE_A, 41)
        self.assertIn(429, codes)
        self.assertEqual([200] * 40, codes[:40], "requests 1 to 40 are accepted")
        self.assertEqual(429, codes[40], "request 41 in the same minute is refused")
        row = RoutingUserUsage.objects.get(window="minute", start=self.MINUTE_A)
        self.assertEqual((40, 1), (row.requests, row.denied))

    def test_the_limit_starts_again_in_the_next_minute(self):
        with self.limited():
            first = self.search_codes(self.MINUTE_A, 41)
            second = self.search_codes(self.MINUTE_B, 41)
        self.assertEqual(429, first[40])
        self.assertEqual([200] * 40, second[:40], "a new minute is a new count")
        self.assertEqual(429, second[40])
        self.assertEqual(2, RoutingUserUsage.objects.filter(window="minute").count())

    def test_requests_either_side_of_a_minute_boundary_are_counted_apart(self):
        # The real-time failure, made repeatable: 20 requests just before the boundary and
        # 21 just after it never reach 41 in either minute, so none is refused.
        with self.limited():
            before = self.search_codes(self.MINUTE_A, 20)
            after = self.search_codes(self.MINUTE_B, 21)
        self.assertEqual([200] * 41, before + after)
        counts = dict(RoutingUserUsage.objects.filter(window="minute")
                      .values_list("start", "requests"))
        self.assertEqual({self.MINUTE_A: 20, self.MINUTE_B: 21}, counts)


class PickupPointTests(Base):
    BODY = {"name": "Hatchery gate", "latitude": 26.4, "longitude": 82.5}

    def test_saving_needs_add(self):
        self.member("viewer", view=True)
        self.assertEqual(self.post("farm_distance_point_create", self.BODY).status_code, 403)
        self.assertFalse(FarmPickupPoint.objects.exists())

    def test_a_point_is_saved_listed_renamed_and_deleted_by_its_owner(self):
        self.member("owner", view=True, add=True, edit=True, delete=True)
        point = self.post("farm_distance_point_create", self.BODY).json()
        self.assertEqual(self.post("farm_distance_point_create", self.BODY).status_code, 400)
        self.post("farm_distance_point_edit", {"name": "Gate 2"}, point["id"])
        listed = self.client.get(reverse("farm_distance_point_list")).json()["points"]
        self.assertEqual([(p["name"], p["latitude"]) for p in listed], [("Gate 2", 26.4)])
        self.assertEqual(self.post("farm_distance_point_delete", {}, point["id"]).status_code, 200)

    def test_nobody_else_can_see_or_delete_it(self):
        self.member("first", view=True, add=True)
        point = self.post("farm_distance_point_create", self.BODY).json()
        self.member("second", view=True, add=True, edit=True, delete=True)
        self.assertEqual(self.client.get(reverse("farm_distance_point_list")).json()["points"], [])
        self.assertEqual(self.post("farm_distance_point_delete", {}, point["id"]).status_code, 404)


@override_settings(ROUTING={"PROVIDER": "straight"})
class ExportTests(Base):
    def test_export_needs_print(self):
        self.member("viewer", view=True)
        response = self.post("farm_distance_export",
                             {"origin": ORIGIN, "farm_ids": [self.near.id]})
        self.assertEqual(response.status_code, 403)

    def test_excel_says_estimate_and_runs_no_formula(self):
        from openpyxl import load_workbook

        self.admin()
        BroilerFarm.objects.filter(id=self.near.id).update(farm_name="=HYPERLINK(1)")
        response = self.post("farm_distance_export", {
            "format": "xlsx", "origin": ORIGIN, "farm_ids": [self.near.id]})
        self.assertEqual(response.status_code, 200)
        sheet = load_workbook(io.BytesIO(response.content)).active
        self.assertIn("ESTIMATE", sheet["A2"].value)
        self.assertEqual(sheet["D4"].value, "Estimated Distance (km)")
        self.assertEqual(sheet["A5"].data_type, "s")

    def test_pdf_for_a_wide_matrix(self):
        self.admin()
        extra = [self.farm(f"F{i}", self.branch, 26.5 + i / 100, 82.5) for i in range(12)]
        response = self.post("farm_distance_export", {
            "format": "pdf", "kind": "matrix", "origins": [ORIGIN],
            "farm_ids": [f.id for f in extra]})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"%PDF"))


@override_settings(ROUTING={"PROVIDER": "straight"})
class PlannerAdditionsTests(Base):
    def test_a_hand_arranged_order_is_measured_as_given(self):
        plan = plan_route(start=("S", 26.43, 82.52), farms=[self.far, self.near],
                          keep_order=True)
        self.assertEqual([s["label"] for s in plan["stops"]], ["S", "Far", "Near", "S"])
        self.assertAlmostEqual(plan["distance_km"],
                               sum(s["leg_distance_km"] for s in plan["stops"]), 1)

    def test_a_one_way_arranged_round_ends_at_its_last_farm(self):
        plan = plan_route(start=("S", 26.43, 82.52), farms=[self.far, self.near],
                          keep_order=True, roundtrip=False)
        self.assertEqual([s["label"] for s in plan["stops"]], ["S", "Far", "Near"])

    def test_the_endpoint_passes_the_arrangement_through(self):
        self.admin()
        data = self.post("farm_route_calculate", {
            "farm_ids": [self.far.id, self.near.id], "keep_order": True, "roundtrip": False,
            "start_latitude": 26.43, "start_longitude": 82.52}).json()
        self.assertEqual([s["label"] for s in data["stops"]][1:], ["Far", "Near"])

    def test_osrm_does_not_pin_the_last_ticked_farm_as_the_end(self):
        with mock.patch.object(OSRMProvider, "_get") as get:
            with self.assertRaises(RoutingError):
                OSRMProvider().trip([(26.4, 82.5), (26.5, 82.6)], roundtrip=False)
        get.assert_not_called()

    def test_one_way_optimising_still_picks_the_near_farm_first(self):
        result = RouteService(provider=StraightLineProvider()).calculate(
            [(26.43, 82.52), (26.60, 82.90), (26.44, 82.53)], optimise=True, roundtrip=False)
        self.assertEqual(result.order, [0, 2, 1])


class DashboardTests(Base):
    def test_the_widget_shows_to_those_with_the_tab(self):
        self.admin()
        html = self.client.get(reverse("dashboard")).content.decode()
        self.assertIn('id="fdw"', html)

    def test_the_widget_is_withheld_without_it(self):
        user = self.member("nodist", view=True)
        GroupTabPermission.objects.filter(group__user=user).update(tab_code="farm_map_planner")
        html = self.client.get(reverse("dashboard")).content.decode()
        self.assertNotIn('id="fdw"', html)
        self.assertNotIn(reverse("farm_distance_finder"), html)

    def test_the_widget_comes_before_the_cards_by_default(self):
        self.admin()
        context = self.client.get(reverse("dashboard")).context
        self.assertLessEqual(context["farm_distance_order"], context["dash_widgets_order"])
        html = self.client.get(reverse("dashboard")).content.decode()
        self.assertLess(html.index('id="fdw"'), html.index('id="dash-widgets"'))

    def test_a_dashboard_set_with_cards_first_keeps_the_widget_after_them(self):
        user = self.admin()
        UserProfile.objects.update_or_create(user=user, defaults={"individual_dashboard": True})
        UserDashboardWidget.objects.create(user=user, widget_key="live_flock", position=0)
        UserDashboardWidget.objects.create(user=user, widget_key="farm_distance", position=5)
        context = self.client.get(reverse("dashboard")).context
        self.assertEqual(context["farm_distance_order"], 5)
        self.assertEqual(context["dash_widgets_order"], 0)


class PlannerDistanceRangeTests(Base):
    """The planner's "From start ... to ... km" controls."""

    @override_settings(ROUTING={"PROVIDER": "straight", "MAX_WAYPOINTS": 7})
    def test_the_page_offers_the_range_and_knows_how_long_a_round_may_be(self):
        self.admin()
        page = self.client.get(reverse("farm_map_planner"))
        for control in ("fmp-min-km", "fmp-max-km", "fmp-by-distance"):
            self.assertContains(page, f'id="{control}"')
        self.assertContains(page, "window.FMP_MAX_STOPS = 7;")
        self.assertContains(page, "broiler/map_tags.js")


class DashboardWidgetPageTests(Base):
    def test_the_widget_is_a_map_with_a_start_point_a_farm_and_a_range(self):
        self.admin()
        html = self.client.get(reverse("dashboard")).content.decode()
        for part in ('id="fdw-map"', 'id="fdw-from"', 'id="fdw-farm"', 'id="fdw-go"',
                     'id="fdw-min"', 'id="fdw-max"', 'id="fdw-near"', 'id="fdw-plan"',
                     'broiler/map_tags.js', 'broiler/farm_geo.js', 'broiler/farm_distance_widget.js',
                     reverse("farm_distance_compare"), reverse("farm_distance_calculate"),
                     reverse("farm_map_planner"), "one way"):
            self.assertIn(part, html)


class AllowanceUsedUpTests(Base):
    """When the day's routing allowance is gone, nothing is asked of the service,
    and every figure that follows says it is a straight-line estimate."""

    def use_up_the_allowance(self):
        from django.utils import timezone
        from broiler.models import RoutingUsage
        RoutingUsage.objects.create(day=timezone.localdate(), provider="osrm", units=5)

    def asked_nothing(self):
        return mock.patch("requests.get", side_effect=AssertionError("service was called"))

    @override_settings(ROUTING={"PROVIDER": "osrm", "DAILY_LIMIT": 5})
    def test_the_finder_answers_with_estimates_and_does_not_call_out(self):
        self.admin()
        self.use_up_the_allowance()
        with self.asked_nothing() as get:
            single = self.post("farm_distance_calculate",
                               {"origin": ORIGIN, "farm_id": self.near.id}).json()
            compare = self.post("farm_distance_compare",
                                {"origin": ORIGIN, "farm_ids": [self.near.id]}).json()
            matrix = self.post("farm_distance_matrix",
                               {"origins": [ORIGIN], "farm_ids": [self.near.id]}).json()
        get.assert_not_called()
        for name, data in (("single", single), ("compare", compare), ("matrix", matrix)):
            with self.subTest(name=name):
                self.assertEqual(data["basis"], "straight")

    @override_settings(ROUTING={"PROVIDER": "osrm", "DAILY_LIMIT": 5})
    def test_the_planner_and_the_export_say_estimate_too(self):
        from openpyxl import load_workbook

        self.admin()
        self.use_up_the_allowance()
        with self.asked_nothing():
            plan = self.post("farm_route_calculate",
                             {"farm_ids": [self.near.id, self.far.id], "origin": ORIGIN}).json()
            for kind, extra in (("compare", {"farm_ids": [self.near.id]}),
                                ("matrix", {"origins": [ORIGIN], "farm_ids": [self.near.id]})):
                response = self.post("farm_distance_export", {
                    "format": "xlsx", "kind": kind, "origin": ORIGIN, **extra})
                self.assertEqual(response.status_code, 200)
                sheet = load_workbook(io.BytesIO(response.content)).active
                with self.subTest(kind=kind):
                    self.assertIn("ESTIMATE", sheet["A2"].value)
        self.assertNotEqual(plan.get("basis"), "road")

    @override_settings(ROUTING={"PROVIDER": "osrm", "DAILY_LIMIT": 5,
                                "ALLOW_STRAIGHT_LINE_FALLBACK": False})
    def test_without_the_fallback_the_finder_refuses_rather_than_guessing(self):
        self.admin()
        self.use_up_the_allowance()
        with self.asked_nothing():
            response = self.post("farm_distance_compare",
                                 {"origin": ORIGIN, "farm_ids": [self.near.id]})
        # 429: the day's allowance, not a fault. The sentence says when it starts again.
        self.assertEqual(response.status_code, 429)
        self.assertIn("allowance", response.json()["error"])


class PhoneFixTests(Base):
    """Phase 6 findings: a down address lookup, and the area the map may frame."""

    def test_a_down_address_lookup_is_a_503_with_the_reason_in_json(self):
        self.admin()
        with override_settings(GEOCODING={"PROVIDER": "off"}):
            response = self.post("farm_distance_reverse", ORIGIN)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertIn("switched off", response.json()["error"])

    def test_a_search_with_the_provider_down_is_a_503_with_the_reason(self):
        self.admin()
        with mock.patch.object(geocoding, "search",
                               side_effect=geocoding.GeocodingError("The address service did not answer.")):
            response = self.post("farm_distance_search", {"q": "Tanda"})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"], "The address service did not answer.")

    def test_the_page_script_sends_the_header_that_stops_the_save_toast(self):
        # The toast is raised by static/js/main.js for any 5xx after a button press
        # unless the request carries this header; the Finder posts through postInit.
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent / "static" / "broiler"
        geo = (root / "farm_geo.js").read_text(encoding="utf-8")
        finder = (root / "farm_distance_finder.js").read_text(encoding="utf-8")
        planner = (root / "farm_map_planner.js").read_text(encoding="utf-8")
        main = (root.parent / "js" / "main.js").read_text(encoding="utf-8")
        self.assertIn("X-Bims-Own-Errors", geo)
        self.assertIn("X-Bims-Own-Errors", main)
        self.assertIn("FarmGeo.postInit", finder)
        self.assertIn("FarmGeo.postInit", planner)

    def test_the_covered_area_comes_from_the_router_setting(self):
        from broiler.services.routing import coverage_box
        with override_settings(ROUTING={"PROVIDER": "straight", "BBOX": "20.5,75.0,30.5,85.5"}):
            self.assertEqual(coverage_box(), [20.5, 75.0, 30.5, 85.5])

    def test_the_finder_and_planner_offer_it_to_the_map(self):
        self.admin()
        finder = self.client.get(reverse("farm_distance_farms")).json()
        planner = self.client.get(reverse("farm_map_data")).json()
        for data in (finder, planner):
            self.assertIn("coverage", data)
            south, west, north, east = data["coverage"]
            self.assertTrue(south < north and west < east)

    def test_a_swapped_pin_is_listed_but_never_rewritten(self):
        swapped = self.farm("Swapped", self.branch, 82.9, 26.6)
        self.admin()
        data = self.client.get(reverse("farm_distance_farms")).json()
        row = next(f for f in data["farms"] if f["name"] == "Swapped")
        south, west, north, east = data["coverage"]
        # Left as saved, outside the covered area: the page decides what to frame.
        self.assertEqual((row["latitude"], row["longitude"]), (82.9, 26.6))
        self.assertFalse(south <= row["latitude"] <= north and west <= row["longitude"] <= east)
        swapped.refresh_from_db()
        self.assertEqual((swapped.farm_latitude, swapped.farm_longitude), (82.9, 26.6))

    def test_a_page_that_is_not_allowed_sends_home_with_a_reason(self):
        self.member("nobody")                                   # no rights on the screen
        response = self.client.get(reverse("farm_distance_finder"), follow=True)
        self.assertEqual(response.redirect_chain[-1][0], reverse("home"))
        text = [str(m) for m in response.context["messages"]]
        self.assertIn("You do not have permission to access that page.", text)


@override_settings(ROUTING={"PROVIDER": "straight"})
class PlannerBasisTests(Base):
    def test_the_plan_says_whether_its_figures_are_estimates(self):
        self.admin()
        body = {"farm_ids": [self.near.id, self.far.id],
                "start_latitude": 26.43, "start_longitude": 82.52}
        plan = self.post("farm_route_calculate", body).json()
        self.assertTrue(plan["estimated"])             # straight-line: never called road
        self.assertNotEqual(plan.get("basis"), "road")
