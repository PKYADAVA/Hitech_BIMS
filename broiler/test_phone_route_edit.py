"""Editing and deleting a saved route from the phone: the same rules as the web page."""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from broiler.models import (Branch, BroilerFarm, Farmer, FarmRoute, FarmRouteStop, Region,
                            Supervisor)
from user.models import GroupAccessProfile, GroupTabPermission

User = get_user_model()
HISTORY = "/api/v1/broiler/route-history"
EDIT = {"can_edit": True, "can_update": True}
REMOVE = {"can_delete": True}


@override_settings(ROUTING={"PROVIDER": "straight"})
class PhoneRouteEditTests(TestCase):
    def setUp(self):
        region = Region.objects.create(description="East")
        self.mine = Branch.objects.create(branch_name="Akbarpur", region=region, prefix="AKB",
                                          latitude=26.43, longitude=82.53)
        self.theirs = Branch.objects.create(branch_name="Bahraich", region=region, prefix="BHR",
                                            latitude=27.5, longitude=81.6)
        farmer = Farmer.objects.create(farmer_name="S. Yadav")
        sup = Supervisor.objects.create(branch=self.mine, name="Mine sup")
        other = Supervisor.objects.create(branch=self.theirs, name="Theirs sup")

        def farm(name, branch, supervisor, lat, lng):
            return BroilerFarm.objects.create(
                branch=branch, supervisor=supervisor, farmer=farmer, region=region, line="L1",
                farm_name=name, farm_capacity=5000, farm_latitude=lat, farm_longitude=lng)

        self.a = farm("Farm A", self.mine, sup, 26.40, 82.55)
        self.b = farm("Farm B", self.mine, sup, 26.50, 82.60)
        self.c = farm("Farm C", self.mine, sup, 26.30, 82.40)
        self.far = farm("Far Farm", self.theirs, other, 27.5, 81.7)
        self.route = FarmRoute.objects.create(
            name="Monday round", branch=self.mine, supervisor=sup, planned_distance_km=10,
            planned_minutes=60, start_label="Akbarpur office", start_latitude=26.43,
            start_longitude=82.53, returns_to_start=True, mode="distance",
            distance_basis="straight")
        for n, f in enumerate((self.a, self.b), start=1):
            FarmRouteStop.objects.create(route=self.route, sequence=n, farm=f, label=f.farm_name)
        self.elsewhere = FarmRoute.objects.create(
            name="Bahraich round", branch=self.theirs, supervisor=other, planned_distance_km=5,
            planned_minutes=30, start_label="Bahraich", start_latitude=27.5, start_longitude=81.6)
        FarmRouteStop.objects.create(route=self.elsewhere, sequence=1, farm=self.far,
                                     label=self.far.farm_name)

    def person(self, rights, branch=None):
        user = User.objects.create_user(f"p{User.objects.count()}", "p@x.com", "Str0ngPass!")
        group = Group.objects.create(name=f"g{Group.objects.count()}")
        user.groups.add(group)
        GroupTabPermission.objects.create(group=group, tab_code="route_history", can_view=True,
                                          **rights)
        if branch:
            GroupAccessProfile.objects.create(group=group, all_branches=False).branches.add(branch)
        api = APIClient()
        api.force_authenticate(user)
        return api

    def opened(self, api, route=None):
        return api.get(f"{HISTORY}/{(route or self.route).id}/edit").json()["data"]

    def update(self, api, body, route=None):
        return api.post(f"{HISTORY}/{(route or self.route).id}/update", body, format="json")

    # ---- opening -------------------------------------------------------------

    def test_opening_a_round_gives_its_farms_in_order_and_a_version(self):
        data = self.opened(self.person(EDIT, self.mine))
        self.assertEqual([f["name"] for f in data["farms"]], ["Farm A", "Farm B"])
        self.assertEqual(data["name"], "Monday round")
        self.assertTrue(data["version"])

    def test_a_view_only_login_cannot_open_the_editor(self):
        self.assertEqual(self.person({}).get(f"{HISTORY}/{self.route.id}/edit").status_code, 403)

    def test_the_history_says_what_each_round_allows(self):
        data = self.person({**EDIT, **REMOVE}, self.mine).get(HISTORY).json()["data"]
        self.assertTrue(data["can"]["edit"] and data["can"]["delete"])
        row = data["routes"][0]
        self.assertEqual((row["edit_blocked"], row["delete_blocked"]), ("", ""))
        plain = self.person({}, self.mine).get(HISTORY).json()["data"]
        self.assertFalse(plain["can"]["edit"] or plain["can"]["delete"])

    def test_a_driven_round_is_marked_blocked_in_the_list(self):
        FarmRoute.objects.filter(id=self.route.id).update(status=FarmRoute.STATUS_STARTED)
        row = self.person(EDIT, self.mine).get(HISTORY).json()["data"]["routes"][0]
        self.assertIn("already been started", row["edit_blocked"])
        self.assertIn("already been started", row["delete_blocked"])

    # ---- saving --------------------------------------------------------------

    def test_changing_the_farms_is_measured_again_by_the_server(self):
        api = self.person(EDIT, self.mine)
        data = self.opened(api)
        reply = self.update(api, {"name": "Tuesday round", "date": "2026-12-23",
                                  "farm_ids": [self.c.id, self.b.id, self.a.id],
                                  "version": data["version"]})
        self.assertEqual(reply.status_code, 200, reply.content)
        self.route.refresh_from_db()
        self.assertEqual((self.route.name, self.route.date.isoformat()), ("Tuesday round", "2026-12-23"))
        names = [s.label for s in self.route.stops.order_by("sequence") if s.farm_id]
        self.assertEqual(names, ["Farm C", "Farm B", "Farm A"])
        self.assertGreater(float(self.route.planned_distance_km), 10)   # not the figure it had
        self.assertEqual(reply.json()["data"]["distance_km"], float(self.route.planned_distance_km))

    def test_an_estimate_never_replaces_a_road_route(self):
        FarmRoute.objects.filter(id=self.route.id).update(distance_basis="road")
        api = self.person(EDIT, self.mine)
        data = self.opened(api)
        reply = self.update(api, {"farm_ids": [self.c.id], "version": data["version"]})
        self.assertEqual(reply.status_code, 503)
        self.assertEqual(self.route.stops.count(), 2)          # left exactly as it was

    def test_a_stale_version_is_refused(self):
        api = self.person(EDIT, self.mine)
        version = self.opened(api)["version"]
        FarmRoute.objects.filter(id=self.route.id).update(name="Changed elsewhere")
        self.route.refresh_from_db()
        FarmRoute.objects.get(id=self.route.id).save()      # moves updated_at on
        reply = self.update(api, {"farm_ids": [self.a.id], "version": version})
        self.assertEqual(reply.status_code, 409)

    def test_the_start_point_and_places_cannot_be_changed_from_the_phone(self):
        api = self.person(EDIT, self.mine)
        data = self.opened(api)
        self.update(api, {"farm_ids": [self.a.id], "version": data["version"],
                          "start": {"label": "Mid-ocean", "latitude": 0, "longitude": 0},
                          "start_latitude": 0, "start_longitude": 0,
                          "branch": self.theirs.id, "supervisor": 999, "roundtrip": False,
                          "distance_km": 1, "minutes": 1})
        self.route.refresh_from_db()
        self.assertEqual((self.route.start_label, self.route.start_latitude), ("Akbarpur office", 26.43))
        self.assertEqual(self.route.branch_id, self.mine.id)
        self.assertTrue(self.route.returns_to_start)
        self.assertNotEqual(float(self.route.planned_distance_km), 1)

    def test_a_farm_outside_the_login_scope_is_refused(self):
        api = self.person(EDIT, self.mine)
        data = self.opened(api)
        reply = self.update(api, {"farm_ids": [self.a.id, self.far.id], "version": data["version"]})
        self.assertEqual(reply.status_code, 403)
        self.assertEqual(self.route.stops.count(), 2)

    def test_a_round_of_another_branch_is_not_found(self):
        api = self.person(EDIT, self.mine)
        self.assertEqual(api.get(f"{HISTORY}/{self.elsewhere.id}/edit").status_code, 404)
        reply = self.update(api, {"farm_ids": [self.far.id], "version": "x"}, route=self.elsewhere)
        self.assertEqual(reply.status_code, 404)

    def test_saving_needs_the_edit_right_and_a_list_of_farms(self):
        self.assertEqual(self.update(self.person({}), {"farm_ids": [self.a.id]}).status_code, 403)
        api = self.person(EDIT, self.mine)
        for body in ({}, {"farm_ids": "1,2"}, {"farm_ids": []}, {"farm_ids": [True]},
                     {"farm_ids": ["x"]}, {"farm_ids": [self.a.id], "name": "x" * 400}):
            with self.subTest(body=body):
                body = dict(body, version=self.opened(api)["version"])
                self.assertEqual(self.update(api, body).status_code, 400)

    def test_a_driven_round_cannot_be_edited(self):
        api = self.person(EDIT, self.mine)
        version = self.opened(api)["version"]
        FarmRoute.objects.filter(id=self.route.id).update(status=FarmRoute.STATUS_COMPLETED)
        self.assertEqual(self.update(api, {"farm_ids": [self.a.id], "version": version}).status_code, 400)
        self.assertEqual(api.get(f"{HISTORY}/{self.route.id}/edit").status_code, 400)

    # ---- deleting ------------------------------------------------------------

    def test_a_round_can_be_deleted_with_the_right(self):
        api = self.person(REMOVE, self.mine)
        reply = api.post(f"{HISTORY}/{self.route.id}/delete", {}, format="json")
        self.assertEqual(reply.status_code, 200, reply.content)
        self.assertFalse(FarmRoute.objects.filter(id=self.route.id).exists())

    def test_deleting_needs_the_delete_right(self):
        reply = self.person(EDIT, self.mine).post(f"{HISTORY}/{self.route.id}/delete", {}, format="json")
        self.assertEqual(reply.status_code, 403)
        self.assertTrue(FarmRoute.objects.filter(id=self.route.id).exists())

    def test_another_branchs_round_cannot_be_deleted(self):
        reply = self.person(REMOVE, self.mine).post(f"{HISTORY}/{self.elsewhere.id}/delete", {}, format="json")
        self.assertEqual(reply.status_code, 404)
        self.assertTrue(FarmRoute.objects.filter(id=self.elsewhere.id).exists())

    def test_a_driven_round_cannot_be_deleted(self):
        FarmRoute.objects.filter(id=self.route.id).update(status=FarmRoute.STATUS_STARTED)
        reply = self.person(REMOVE, self.mine).post(f"{HISTORY}/{self.route.id}/delete", {}, format="json")
        self.assertEqual(reply.status_code, 400)
        self.assertTrue(FarmRoute.objects.filter(id=self.route.id).exists())
