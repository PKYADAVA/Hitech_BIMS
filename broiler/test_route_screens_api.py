"""Route History and Route & Visit Reports, as the phone's native screens read them."""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from rest_framework.test import APIClient
from django.test import TestCase

from broiler.models import Branch, BroilerFarm, Farmer, FarmRoute, FarmRouteStop, Region, Supervisor
from user.models import GroupAccessProfile, GroupTabPermission

User = get_user_model()
HISTORY = "/api/v1/broiler/route-history"
REPORTS = "/api/v1/broiler/route-reports"
ANALYTICS = "/api/v1/broiler/visit-analytics"


class RouteScreensApiTests(TestCase):
    def setUp(self):
        region = Region.objects.create(description="East")
        self.mine = Branch.objects.create(branch_name="Akbarpur", region=region, prefix="AKB")
        self.theirs = Branch.objects.create(branch_name="Bahraich", region=region, prefix="BHR")
        farmer = Farmer.objects.create(farmer_name="S. Yadav")
        self.routes = {}
        for branch, name in ((self.mine, "Mine"), (self.theirs, "Theirs")):
            sup = Supervisor.objects.create(branch=branch, name=f"{name} sup")
            farm = BroilerFarm.objects.create(
                branch=branch, supervisor=sup, farmer=farmer, region=region, line="L1",
                farm_name=f"{name} Farm", farm_capacity=5000, farm_latitude=26.4, farm_longitude=82.5)
            route = FarmRoute.objects.create(name=f"{name} round", branch=branch, supervisor=sup,
                                             planned_distance_km=12.5, planned_minutes=95)
            FarmRouteStop.objects.create(route=route, sequence=1, farm=farm, label=farm.farm_name)
            self.routes[name] = route

    def person(self, tabs, branch=None):
        user = User.objects.create_user(f"u{User.objects.count()}", "u@x.com", "Str0ngPass!")
        group = Group.objects.create(name=f"g{Group.objects.count()}")
        user.groups.add(group)
        for tab, rights in tabs.items():
            GroupTabPermission.objects.create(group=group, tab_code=tab, can_view=True, **rights)
        if branch:
            access = GroupAccessProfile.objects.create(group=group, all_branches=False)
            access.branches.add(branch)
        client = APIClient()
        client.force_authenticate(user)
        return client

    def admin(self):
        client = APIClient()
        client.force_authenticate(User.objects.create_superuser("boss", "b@x.com", "Str0ngPass!"))
        return client

    def test_history_lists_the_rounds_with_what_a_card_needs(self):
        data = self.admin().get(HISTORY).json()["data"]
        names = {r["name"] for r in data["routes"]}
        self.assertEqual(names, {"Mine round", "Theirs round"})
        row = next(r for r in data["routes"] if r["name"] == "Mine round")
        self.assertEqual((row["farms"], row["distance_km"], row["branch"]), (1, 12.5, "Akbarpur"))
        self.assertEqual(row["duration"], "1h 35m")
        self.assertIn("planned", [s["value"] for s in data["statuses"]])
        self.assertEqual({b["name"] for b in data["branches"]}, {"Akbarpur", "Bahraich"})

    def test_history_filters_as_the_web_page_does(self):
        client = self.admin()
        mine = client.get(f"{HISTORY}?branch={self.mine.id}").json()["data"]["routes"]
        self.assertEqual([r["name"] for r in mine], ["Mine round"])
        none = client.get(f"{HISTORY}?status=completed").json()["data"]["routes"]
        self.assertEqual(none, [])

    def test_a_branch_limited_person_sees_only_their_rounds(self):
        client = self.person({"route_history": {}}, branch=self.mine)
        data = client.get(HISTORY).json()["data"]
        self.assertEqual([r["name"] for r in data["routes"]], ["Mine round"])
        self.assertEqual([b["name"] for b in data["branches"]], ["Akbarpur"])
        self.assertEqual(client.get(f"{HISTORY}/{self.routes['Theirs'].id}").status_code, 404)

    def test_the_screen_needs_its_own_right(self):
        client = self.person({"route_reports": {}})
        self.assertEqual(client.get(HISTORY).status_code, 403)
        self.assertEqual(client.get(f"{HISTORY}/{self.routes['Mine'].id}").status_code, 403)

    def test_one_round_comes_with_its_stops(self):
        data = self.admin().get(f"{HISTORY}/{self.routes['Mine'].id}").json()["data"]
        self.assertEqual(data["route"]["name"], "Mine round")
        self.assertEqual([s["label"] for s in data["stops"]], ["Mine Farm"])

    def test_copying_a_round_needs_the_right_to_add(self):
        route = self.routes["Mine"]
        viewer = self.person({"route_history": {}})
        self.assertEqual(viewer.post(f"{HISTORY}/{route.id}/duplicate", {}, format="json").status_code, 403)
        adder = self.person({"route_history": {"can_add": True, "can_save": True}})
        self.assertEqual(adder.post(f"{HISTORY}/{route.id}/duplicate", {}, format="json").status_code, 200)
        self.assertEqual(FarmRoute.objects.filter(name="Mine round").count(), 2)

    def test_recalculating_needs_the_right_to_edit(self):
        route = self.routes["Mine"]
        viewer = self.person({"route_history": {}})
        self.assertEqual(viewer.post(f"{HISTORY}/{route.id}/recalculate", {}, format="json").status_code, 403)

    def test_a_viewer_is_told_what_they_may_do(self):
        data = self.person({"route_history": {}}).get(HISTORY).json()["data"]
        self.assertEqual(data["can"], {"duplicate": False, "recalculate": False, "edit": False,
                                       "delete": False, "start": True})

    def test_reports_offer_the_picker_until_one_is_asked_for(self):
        data = self.admin().get(REPORTS).json()["data"]
        self.assertEqual(len(data["reports"]), 9)
        self.assertIsNone(data["report"])

    def test_a_report_comes_with_columns_rows_and_summary(self):
        data = self.admin().get(f"{REPORTS}?report=farm_distance").json()["data"]["report"]
        self.assertEqual(data["key"], "farm_distance")
        self.assertTrue(data["columns"])
        for row in data["rows"]:
            self.assertEqual(len(row), len(data["columns"]))
        self.assertIsInstance(data["summary"], list)

    def test_every_report_builds(self):
        client = self.admin()
        for entry in client.get(REPORTS).json()["data"]["reports"]:
            response = client.get(f"{REPORTS}?report={entry['key']}")
            self.assertEqual(response.status_code, 200, entry["key"])

    def test_reports_need_their_own_right(self):
        client = self.person({"route_history": {}})
        self.assertEqual(client.get(f"{REPORTS}?report=farm_distance").status_code, 403)

    def test_visit_analytics_comes_with_figures_and_choices(self):
        data = self.admin().get(ANALYTICS).json()["data"]
        for key in ("daily", "duration_buckets", "weekday", "supervisor_coverage", "efficiency", "summary"):
            self.assertIn(key, data)
        self.assertEqual(data["summary"]["total_visits"], 0)
        self.assertEqual(data["summary"]["total_farms"], 2)
        self.assertEqual({b["name"] for b in data["branches"]}, {"Akbarpur", "Bahraich"})

    def test_visit_analytics_counts_only_the_farms_in_reach(self):
        client = self.person({"visit_analytics": {}}, branch=self.mine)
        data = client.get(ANALYTICS).json()["data"]
        self.assertEqual(data["summary"]["total_farms"], 1)

    def test_visit_analytics_needs_its_own_right(self):
        self.assertEqual(self.person({"route_history": {}}).get(ANALYTICS).status_code, 403)
