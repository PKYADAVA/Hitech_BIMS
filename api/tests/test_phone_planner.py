"""The phone's Map & Route Planner answers as the web planner does, under the same rights."""
from __future__ import annotations

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from broiler.models import (Branch, BroilerBatch, BroilerFarm, Breed, Farmer, FarmRoute, Region,
                            Supervisor)
from user.models import GroupTabPermission

BASE = "/api/v1/broiler/planner/"


class PhonePlannerTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("planner-admin", "a@example.com", "x")
        self.branch = Branch.objects.create(branch_name="North", region=Region.objects.create(description="East"),
                                            prefix="NTH", latitude=26.40, longitude=82.50)
        self.farmer = Farmer.objects.create(farmer_name="S. Yadav")
        self.supervisor = Supervisor.objects.create(name="Ravi", branch=self.branch)
        self.farm = self._farm("F1", "Alpha", 26.45, 82.55)
        self.no_gps = self._farm("F2", "Bravo", None, None)
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def _farm(self, code, name, lat, lng):
        return BroilerFarm.objects.create(farm_code=code, farm_name=name, branch=self.branch,
                                          supervisor=self.supervisor, farm_latitude=lat, farmer=self.farmer,
                                          farm_longitude=lng)

    def test_options_and_farms(self):
        options = self.client.get(BASE + "options").json()["data"]
        self.assertEqual(["North"], [b["name"] for b in options["branches"]])
        self.assertEqual(self.branch.id, options["supervisors"][0]["branch_id"])
        self.assertTrue(options["can"]["save"])

        farms = self.client.get(BASE + "farms").json()["data"]
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("farm_map_data")).json(), farms)
        self.assertEqual(["Alpha"], [f["name"] for f in farms["farms"]])
        self.assertEqual(["Bravo"], [f["name"] for f in farms["gps_missing"]])

    def test_calculate_then_save_and_template(self):
        body = {"farm_ids": [self.farm.id], "branch": self.branch.id, "mode": "distance", "roundtrip": True}
        plan = self.client.post(BASE + "calculate", body, format="json")
        self.assertEqual(200, plan.status_code, plan.content)
        plan = plan.json()["data"]
        self.assertEqual(1, plan["farm_count"])
        self.assertFalse(FarmRoute.objects.exists(), "calculating must not save")

        saved = self.client.post(BASE + "save", {"plan": plan, "branch": self.branch.id}, format="json")
        self.assertEqual(200, saved.status_code, saved.content)
        self.assertEqual(saved.json()["data"]["route_no"], FarmRoute.objects.get().route_no)

        named = self.client.post(BASE + "templates",
                                 {"template_name": "Monday", "plan": plan, "branch": self.branch.id},
                                 format="json")
        self.assertEqual(200, named.status_code, named.content)
        listed = self.client.get(BASE + "templates").json()["data"]["templates"]
        self.assertEqual(["Monday"], [t["name"] for t in listed])
        picked = self.client.get(BASE + f"templates/{listed[0]['id']}").json()["data"]
        self.assertEqual([self.farm.id], picked["farm_ids"])

    def test_a_refusal_reaches_the_phone_as_a_sentence(self):
        reply = self.client.post(BASE + "calculate", {"farm_ids": [self.no_gps.id]}, format="json")
        self.assertEqual(422, reply.status_code)
        self.assertIn("GPS", reply.json()["error"]["message"])

    def test_a_flock_with_a_breed_is_described(self):
        BroilerBatch.objects.create(broiler_farm=self.farm, breed=Breed.objects.create(description="Cobb"),
                                    start_date="2026-12-01")
        batch = self.client.get(BASE + f"farms/{self.farm.id}/batch")
        self.assertEqual(200, batch.status_code, batch.content)
        self.assertEqual("Cobb", batch.json()["data"]["batches"][0]["breed"])

    def test_the_other_tools(self):
        batch = self.client.get(BASE + f"farms/{self.farm.id}/batch")
        self.assertEqual([], batch.json()["data"]["batches"])
        self.assertEqual(200, self.client.get(BASE + "suggest").status_code)
        distances = self.client.get(BASE + "distances", {"lat": 26.4, "lng": 82.5}).json()["data"]
        self.assertIn(str(self.farm.id), distances["distances"])
        self.assertEqual([], self.client.get(BASE + "live").json()["data"]["supervisors"])

    def test_view_only_cannot_save(self):
        group = Group.objects.create(name="Planner viewers")
        GroupTabPermission.objects.create(group=group, tab_code="farm_map_planner", can_view=True)
        viewer = User.objects.create_user("planner-viewer", password="x")
        viewer.groups.add(group)
        self.client.force_authenticate(viewer)
        self.assertFalse(self.client.get(BASE + "options").json()["data"]["can"]["save"])
        self.assertEqual(403, self.client.post(BASE + "save", {}, format="json").status_code)
        self.assertEqual(403, self.client.post(BASE + "templates", {}, format="json").status_code)

    def test_no_right_to_the_page_no_access(self):
        group = Group.objects.create(name="Something else")
        GroupTabPermission.objects.create(group=group, tab_code="items", can_view=True)
        other = User.objects.create_user("planner-other", password="x")
        other.groups.add(group)
        self.client.force_authenticate(other)
        for path in ("options", "farms", "suggest", "live"):
            self.assertEqual(403, self.client.get(BASE + path).status_code, path)
