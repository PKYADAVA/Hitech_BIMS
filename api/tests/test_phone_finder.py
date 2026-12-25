"""The phone's Farm Distance Finder answers as the web Finder does, under the same rights, and writes nothing."""
from __future__ import annotations

from unittest import mock

from django.contrib.auth.models import Group, User
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from broiler.distance_models import FarmPickupPoint
from broiler.models import Branch, BroilerFarm, Farmer, FarmRoute, FarmRouteStop, Region, Supervisor
from user.models import GroupTabPermission

BASE = "/api/v1/broiler/finder/"
ORIGIN = {"latitude": 26.40, "longitude": 82.50}


@override_settings(ROUTING={"PROVIDER": "straight"}, GEOCODING={"PROVIDER": "off"})
class PhoneFinderTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("finder-admin", "a@example.com", "x")
        self.branch = Branch.objects.create(branch_name="North", region=Region.objects.create(description="East"),
                                            prefix="NTH", latitude=26.40, longitude=82.50)
        self.other = Branch.objects.create(branch_name="South", region=self.branch.region, prefix="STH")
        self.farmer = Farmer.objects.create(farmer_name="S. Yadav")
        self.supervisor = Supervisor.objects.create(name="Ravi", branch=self.branch)
        self.near = self._farm("F1", "Alpha", 26.45, 82.55)
        self.far = self._farm("F2", "Bravo", 26.90, 82.90)
        self.no_gps = self._farm("F3", "Charlie", None, None)
        self.point = FarmPickupPoint.objects.create(name="Gate 2", latitude=26.5, longitude=82.6,
                                                    address="Road", created_by=self.admin)
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def _farm(self, code, name, lat, lng):
        return BroilerFarm.objects.create(farm_code=code, farm_name=name, branch=self.branch,
                                          supervisor=self.supervisor, farm_latitude=lat, farmer=self.farmer,
                                          farm_longitude=lng)

    def web(self):
        self.client.force_login(self.admin)      # the website's own session, for the comparison

    # -- the same answers as the website ---------------------------------------

    def test_options_offer_the_offices_that_have_a_position_and_the_map(self):
        options = self.client.get(BASE + "options").json()["data"]
        self.assertEqual(["North"], [o["name"] for o in options["offices"]])      # South has no pin
        self.assertEqual((26.40, 82.50), (options["offices"][0]["latitude"], options["offices"][0]["longitude"]))
        self.assertIn("url", options["tiles"])
        self.assertEqual(4, len(options["coverage"]))
        self.assertTrue(options["can"]["planner"])

    def test_farms_and_points_are_the_web_lists(self):
        farms = self.client.get(BASE + "farms").json()["data"]
        points = self.client.get(BASE + "points").json()["data"]
        self.web()
        self.assertEqual(self.client.get(reverse("farm_distance_farms")).json(), farms)
        self.assertEqual(self.client.get(reverse("farm_distance_point_list")).json(), points)
        self.assertEqual(["Alpha", "Bravo"], [f["name"] for f in farms["farms"]])
        self.assertEqual(["Charlie"], [f["name"] for f in farms["gps_missing"]])
        self.assertEqual(["Gate 2"], [p["name"] for p in points["points"]])

    def test_one_farm_is_measured_as_the_web_measures_it(self):
        body = {"origin": ORIGIN, "farm_id": self.near.id}
        mine = self.client.post(BASE + "calculate", body, format="json")
        self.assertEqual(200, mine.status_code, mine.content)
        self.web()
        theirs = self.client.post(reverse("farm_distance_calculate"), body, format="json")
        self.assertEqual(200, theirs.status_code, theirs.content)
        a, b = mine.json()["data"], theirs.json()
        for key in ("distance_km", "minutes", "straight_km", "basis", "provider"):
            self.assertEqual(b[key], a[key], key)
        self.assertEqual("Alpha", a["farm"]["name"])
        self.assertEqual("straight", a["basis"])         # the router is off in this test: an estimate, and it says so

    def test_several_farms_come_back_nearest_first(self):
        body = {"origin": ORIGIN, "farm_ids": [self.far.id, self.near.id]}
        answer = self.client.post(BASE + "compare", body, format="json").json()["data"]
        self.assertEqual(["Alpha", "Bravo"], [r["name"] for r in answer["rows"]])
        self.assertEqual(self.near.id, answer["summary"]["nearest"])

    def test_a_refusal_reaches_the_phone_as_a_sentence(self):
        reply = self.client.post(BASE + "calculate", {"origin": ORIGIN, "farm_id": self.no_gps.id}, format="json")
        self.assertEqual(422, reply.status_code)
        self.assertIn("GPS", reply.json()["error"]["message"])
        reply = self.client.post(BASE + "calculate", {"origin": {}, "farm_id": self.near.id}, format="json")
        self.assertEqual(400, reply.status_code)
        self.assertIn("pickup point", reply.json()["error"]["message"])

    def test_an_address_lookup_that_is_off_says_so_and_a_working_one_is_the_webs(self):
        off = self.client.post(BASE + "search", {"q": "Tanda"}, format="json")
        self.assertEqual(503, off.status_code)
        self.assertTrue(off.json()["error"]["message"])
        found = [{"label": "Tanda, Ambedkar Nagar", "latitude": 26.55, "longitude": 82.65}]
        with mock.patch("broiler.services.geocoding.search", return_value=found):
            ok = self.client.post(BASE + "search", {"q": "Tanda"}, format="json")
        self.assertEqual(found, ok.json()["data"]["results"])

    # -- an estimate has no travel time ---------------------------------------------

    def test_a_straight_line_estimate_never_carries_a_travel_time(self):
        """The ruler knows distance only; any minutes would be an invented ETA."""
        single = self.client.post(BASE + "calculate", {"origin": ORIGIN, "farm_id": self.near.id}, format="json").json()["data"]
        self.assertEqual("straight", single["basis"])
        self.assertIsNone(single["minutes"])
        self.assertTrue(single["distance_km"] > 0)                      # the labelled estimate distance stays
        many = self.client.post(BASE + "compare", {"origin": ORIGIN, "farm_ids": [self.near.id, self.far.id]},
                                format="json").json()["data"]
        self.assertEqual("straight", many["basis"])
        self.assertTrue(many["estimate_reason"] or many["basis"] == "straight")
        self.assertEqual([None, None], [r["minutes"] for r in many["rows"]])
        self.assertIsNone(many["summary"]["average_minutes"])
        self.assertTrue(many["summary"]["average_km"] > 0)
        self.web()
        matrix = self.client.post(reverse("farm_distance_matrix"),
                                  {"origins": [dict(ORIGIN, label="P")], "farm_ids": [self.near.id, self.far.id]},
                                  format="json").json()
        self.assertEqual([[None, None]], matrix["minutes"])
        export = self.client.post(reverse("farm_distance_export"),
                                  {"kind": "matrix", "format": "xlsx", "origins": [dict(ORIGIN, label="P")],
                                   "farm_ids": [self.near.id]}, format="json")
        self.assertEqual(200, export.status_code, export.content[:200])

    def test_a_road_answer_keeps_its_travel_time(self):
        from broiler.services import farm_distance
        road = {"distance_km": [[12.0, 40.0]], "minutes": [[20, 55]], "straight_km": [[8.0, 30.0]], "basis": "road",
                "provider": "osrm", "calculated_at": "2026-12-25T10:00:00+00:00", "estimate_reason": "",
                "origin_snaps": [], "destination_snaps": [], "invalid_destinations": {}}
        with mock.patch.object(farm_distance, "table", return_value=road):
            many = self.client.post(BASE + "compare", {"origin": ORIGIN, "farm_ids": [self.near.id, self.far.id]},
                                    format="json").json()["data"]
        self.assertEqual("road", many["basis"])
        self.assertEqual([20, 55], sorted(r["minutes"] for r in many["rows"]))
        self.assertEqual(38, many["summary"]["average_minutes"])

    # -- it writes nothing ---------------------------------------------------------

    def test_nothing_is_written_or_saved(self):
        def counts():
            return (BroilerFarm.objects.count(), FarmPickupPoint.objects.count(), FarmRoute.objects.count(),
                    FarmRouteStop.objects.count(),
                    sorted(map(repr, BroilerFarm.objects.values_list("farm_latitude", "farm_longitude"))))
        before = counts()
        for path, body in (("calculate", {"origin": ORIGIN, "farm_id": self.near.id}),
                           ("compare", {"origin": ORIGIN, "farm_ids": [self.near.id, self.far.id]})):
            self.client.post(BASE + path, body, format="json")
        self.client.get(BASE + "farms")
        self.client.get(BASE + "points")
        self.assertEqual(before, counts())

    def test_the_points_cannot_be_changed_from_here(self):
        for method in (self.client.put, self.client.patch, self.client.delete):
            self.assertEqual(405, method(BASE + "points", {"name": "x"}, format="json").status_code)
        self.assertEqual(404, self.client.post(BASE + "points/create", {}, format="json").status_code)

    # -- rights and scope ----------------------------------------------------------

    def test_view_right_on_the_finder_is_what_opens_it(self):
        group = Group.objects.create(name="Finder viewers")
        GroupTabPermission.objects.create(group=group, tab_code="farm_distance_finder", can_view=True)
        viewer = User.objects.create_user("finder-viewer", password="x")
        viewer.groups.add(group)
        self.client.force_authenticate(viewer)
        self.assertEqual(200, self.client.get(BASE + "options").status_code)
        self.assertFalse(self.client.get(BASE + "options").json()["data"]["can"]["planner"])

    def test_no_right_to_the_page_no_access(self):
        group = Group.objects.create(name="Something else")
        GroupTabPermission.objects.create(group=group, tab_code="items", can_view=True)
        other = User.objects.create_user("finder-other", password="x")
        other.groups.add(group)
        self.client.force_authenticate(other)
        for path in ("options", "farms", "points"):
            self.assertEqual(403, self.client.get(BASE + path).status_code, path)
        for path in ("calculate", "compare", "search", "reverse"):
            self.assertEqual(403, self.client.post(BASE + path, {}, format="json").status_code, path)

    def test_somebody_who_is_not_signed_in_gets_nothing(self):
        anonymous = APIClient()
        self.assertIn(anonymous.get(BASE + "farms").status_code, (401, 403))
        self.assertIn(anonymous.post(BASE + "calculate", {}, format="json").status_code, (401, 403))

    def test_a_login_only_measures_farms_it_may_see(self):
        group = Group.objects.create(name="Finder south")
        GroupTabPermission.objects.create(group=group, tab_code="farm_distance_finder", can_view=True)
        user = User.objects.create_user("finder-scoped", password="x")
        user.groups.add(group)
        self.client.force_authenticate(user)
        with mock.patch("broiler.views_farm_distance.farms_for", side_effect=lambda u, qs: qs.none()):
            farms = self.client.get(BASE + "farms").json()["data"]
            self.assertEqual([], farms["farms"])
            reply = self.client.post(BASE + "calculate", {"origin": ORIGIN, "farm_id": self.near.id}, format="json")
        self.assertEqual(403, reply.status_code)
