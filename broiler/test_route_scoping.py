"""A login limited to one branch meets another branch's farms and rounds at every route and distance address.

Each address of the Map & Route Planner, Route History, templates, reports, the Farm Distance Finder and
the phone's copies of them is called with the other branch's ids and names. An address that works on one
object must answer "not found" or "not yours" and leave the object untouched; an address that lists must
not mention the other branch at all. The word that would give a leak away is "Zeta".
"""
import json
import re

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from broiler.models import (Branch, BroilerBatch, BroilerFarm, Farmer, FarmPickupPoint, FarmRoute,
                            FarmRouteStop, Region, Supervisor)
from user.models import GroupAccessProfile, GroupTabPermission

User = get_user_model()
TABS = ("farm_map_planner", "farm_distance_finder", "route_history", "route_reports", "visit_analytics")
EVERYTHING = dict(can_view=True, can_add=True, can_edit=True, can_update=True, can_delete=True,
                  can_save=True)
REFUSED = (403, 404)
API = "/api/v1/broiler"


@override_settings(ROUTING={"PROVIDER": "straight"})
class CrossBranchTests(TestCase):
    def setUp(self):
        region = Region.objects.create(description="East")
        self.mine = Branch.objects.create(branch_name="Akbarpur", region=region, prefix="AKB",
                                          latitude=26.43, longitude=82.53)
        self.zeta = Branch.objects.create(branch_name="Zeta Branch", region=region, prefix="ZET",
                                          latitude=27.5, longitude=81.6)
        farmer = Farmer.objects.create(farmer_name="S. Yadav")
        sup = Supervisor.objects.create(branch=self.mine, name="Mine Sup")
        zsup = Supervisor.objects.create(branch=self.zeta, name="Zeta Sup")

        def farm(name, branch, supervisor, lat, lng):
            made = BroilerFarm.objects.create(
                branch=branch, supervisor=supervisor, farmer=farmer, region=region, line="L1",
                farm_name=name, farm_capacity=5000, farm_latitude=lat, farm_longitude=lng)
            BroilerBatch.objects.create(broiler_farm=made, batch_name=f"{name}-B1")
            return made

        self.a = farm("Akbarpur Farm", self.mine, sup, 26.40, 82.55)
        self.z = farm("Zeta Farm", self.zeta, zsup, 27.5, 81.7)

        def route(name, branch, supervisor, farm_, **extra):
            made = FarmRoute.objects.create(
                name=name, branch=branch, supervisor=supervisor, planned_distance_km=9, planned_minutes=50,
                start_label=f"{branch.branch_name} office", start_latitude=branch.latitude,
                start_longitude=branch.longitude, **extra)
            FarmRouteStop.objects.create(route=made, sequence=1, farm=farm_, label=farm_.farm_name,
                                         latitude=farm_.farm_latitude, longitude=farm_.farm_longitude)
            return made

        self.mine_route = route("Akbarpur round", self.mine, sup, self.a)
        self.zeta_route = route("Zeta Round", self.zeta, zsup, self.z)
        self.zeta_template = route("Zeta Template", self.zeta, zsup, self.z, is_template=True)

        owner = User.objects.create_user("someone_else", "o@x.com", "Str0ngPass!")
        self.their_point = FarmPickupPoint.objects.create(
            created_by=owner, name="Zeta pickup", latitude=27.4, longitude=81.5)

        self.user = User.objects.create_user("limited", "l@x.com", "Str0ngPass!")
        group = Group.objects.create(name="Akbarpur supervisors")
        self.user.groups.add(group)
        for tab in TABS:
            GroupTabPermission.objects.create(group=group, tab_code=tab, **EVERYTHING)
        GroupAccessProfile.objects.create(group=group, all_branches=False).branches.add(self.mine)
        self.client.force_login(self.user)
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    # ---- helpers -------------------------------------------------------------

    def post(self, name, body, *args):
        return self.client.post(reverse(name, args=args), data=json.dumps(body),
                                content_type="application/json")

    # A page carries random CSRF tokens (a 64-character masked token, or the 32-character secret). Read as
    # text, one can contain the marker by chance (roughly 1 token in 15,000), which says nothing about a leak.
    # Only runs of exactly 32 or 64 letters and digits are blanked; every name, label, address and number a
    # real leak would show stays in the text that is searched.
    CSRF_TOKEN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9]{32}(?:[A-Za-z0-9]{32})?(?![A-Za-z0-9])")

    def no_leak(self, reply, what):
        text = self.CSRF_TOKEN.sub("", reply.content.decode())
        self.assertNotIn("zeta", text.lower(), f"{what} mentions the other branch")

    def refused(self, reply, what):
        self.assertIn(reply.status_code, REFUSED, f"{what} answered {reply.status_code}")

    def untouched(self):
        self.zeta_route.refresh_from_db()
        self.assertFalse(self.zeta_route.is_template)
        self.assertEqual((self.zeta_route.name, self.zeta_route.status), ("Zeta Round", "draft"))
        self.assertEqual(self.zeta_route.stops.count(), 1)

    # ---- the website: planner -------------------------------------------------

    def test_the_planners_lists_never_mention_the_other_branch(self):
        for name, query in (("farm_map_data", ""), ("farm_map_data", f"?branch={self.zeta.id}"),
                            ("farm_map_data", f"?farm={self.z.id}"),
                            ("farm_map_planner", ""), ("auto_suggest_farms", f"?branch={self.zeta.id}"),
                            ("farm_distances_from_start", f"?lat=26.4&lng=82.5&branch={self.zeta.id}"),
                            ("supervisor_live_positions", ""), ("route_templates_list", ""),
                            ("route_history", ""), ("route_history", f"?branch={self.zeta.id}"),
                            ("my_route_today", ""), ("route_reports", f"?branch={self.zeta.id}"),
                            ("visit_analytics_data", f"?branch={self.zeta.id}"),
                            ("visit_analytics", "")):
            with self.subTest(address=name + query):
                reply = self.client.get(reverse(name) + query)
                self.assertEqual(reply.status_code, 200)
                self.no_leak(reply, name)

    def test_a_farm_of_the_other_branch_cannot_be_looked_at_or_routed(self):
        self.refused(self.client.get(reverse("farm_map_batch", args=[self.z.id])), "farm_map_batch")
        for body in ({"farm_ids": [self.z.id], "branch": self.zeta.id},
                     {"farm_ids": [self.a.id, self.z.id], "branch": self.mine.id}):
            with self.subTest(body=body):
                reply = self.post("farm_route_calculate", body)
                self.assertNotEqual(reply.status_code, 200)
                self.no_leak(reply, "calculate")

    def test_the_other_branchs_office_is_not_offered_as_a_start(self):
        reply = self.post("farm_route_calculate", {"farm_ids": [self.a.id], "branch": self.zeta.id})
        self.assertNotEqual(reply.status_code, 200)
        self.assertNotIn("Zeta", reply.content.decode())

    def test_a_forged_plan_cannot_save_the_other_branchs_farm(self):
        plan = self.post("farm_route_calculate", {"farm_ids": [self.a.id], "branch": self.mine.id}).json()
        forged = json.loads(json.dumps(plan))
        forged["stops"][1]["farm_id"] = self.z.id
        before = FarmRoute.objects.count()
        for body in ({"plan": forged, "branch": self.mine.id}, {"plan": plan, "branch": self.zeta.id}):
            with self.subTest(body=list(body)):
                reply = self.post("farm_route_save", body)
                self.assertEqual(reply.status_code, 403)
        self.assertEqual(FarmRoute.objects.count(), before)

    def test_every_action_on_the_other_branchs_round_is_refused(self):
        route = self.zeta_route
        for name in ("route_start_trip", "route_check_in", "route_check_out", "route_update",
                     "route_delete", "route_duplicate", "route_recalculate"):
            with self.subTest(address=name):
                self.refused(self.post(name, {}, route.id), name)
        self.refused(self.client.get(reverse("route_detail", args=[route.id])), "route_detail")
        self.untouched()
        self.assertEqual(FarmRoute.objects.filter(name__startswith="Copy").count(), 0)

    def test_the_other_branchs_round_cannot_be_made_a_template_or_loaded(self):
        reply = self.post("route_save_as_template", {"route_id": self.zeta_route.id,
                                                     "template_name": "Mine now"})
        self.assertNotEqual(reply.status_code, 200)
        self.untouched()
        self.refused(self.client.get(reverse("route_load_template", args=[self.zeta_template.id])),
                     "route_load_template")

    # ---- the website: Farm Distance Finder ------------------------------------

    def test_the_finder_lists_only_this_branchs_farms(self):
        reply = self.client.get(reverse("farm_distance_farms"))
        self.assertEqual(reply.status_code, 200)
        self.no_leak(reply, "farms")
        self.assertIn("Akbarpur Farm", reply.content.decode())

    def test_the_finder_refuses_the_other_branchs_farm_everywhere(self):
        origin = {"label": "Here", "latitude": 26.4, "longitude": 82.5}
        for name, body in (("farm_distance_calculate", {"origin": origin, "farm_id": self.z.id}),
                           ("farm_distance_compare", {"origin": origin, "farm_ids": [self.a.id, self.z.id]}),
                           ("farm_distance_matrix", {"origins": [origin], "farm_ids": [self.z.id]}),
                           ("farm_distance_export", {"origin": origin, "farm_ids": [self.z.id],
                                                     "format": "xlsx"}),
                           ("farm_distance_export", {"kind": "matrix", "origins": [origin],
                                                     "farm_ids": [self.a.id, self.z.id], "format": "pdf"})):
            with self.subTest(address=name, body=list(body)):
                reply = self.post(name, body)
                self.assertEqual(reply.status_code, 403, reply.content[:200])
                self.no_leak(reply, name)

    def test_a_pickup_point_belongs_to_the_login_that_saved_it(self):
        listing = self.client.get(reverse("farm_distance_point_list"))
        self.no_leak(listing, "points")
        for name in ("farm_distance_point_edit", "farm_distance_point_delete"):
            with self.subTest(address=name):
                reply = self.post(name, {"name": "Taken", "latitude": 1, "longitude": 1},
                                  self.their_point.id)
                self.refused(reply, name)
        self.their_point.refresh_from_db()
        self.assertEqual(self.their_point.name, "Zeta pickup")

    # ---- the phone's copies ---------------------------------------------------

    def test_the_phones_planner_lists_never_mention_the_other_branch(self):
        for path in ("options", "farms", "suggest", "distances?lat=26.4&lng=82.5", "live", "templates",
                     f"farms?branch={self.zeta.id}", f"suggest?branch={self.zeta.id}",
                     f"distances?lat=26.4&lng=82.5&branch={self.zeta.id}"):
            with self.subTest(path=path):
                reply = self.api.get(f"{API}/planner/{path}")
                self.assertEqual(reply.status_code, 200)
                self.no_leak(reply, path)

    def test_the_phones_planner_refuses_the_other_branchs_objects(self):
        self.refused(self.api.get(f"{API}/planner/farms/{self.z.id}/batch"), "planner batch")
        self.refused(self.api.get(f"{API}/planner/templates/{self.zeta_template.id}"), "planner template")
        reply = self.api.post(f"{API}/planner/calculate", {"farm_ids": [self.z.id], "branch": self.zeta.id},
                              format="json")
        self.assertNotEqual(reply.status_code, 200)
        self.no_leak(reply, "planner calculate")

    def test_the_phones_round_screens_refuse_the_other_branchs_round(self):
        listing = self.api.get(f"{API}/route-history")
        self.assertEqual(listing.status_code, 200)
        self.no_leak(listing, "history")
        route = self.zeta_route.id
        for method, path in (("get", f"route-history/{route}"), ("get", f"route-history/{route}/edit"),
                             ("post", f"route-history/{route}/update"), ("post", f"route-history/{route}/delete"),
                             ("post", f"route-history/{route}/duplicate"),
                             ("post", f"route-history/{route}/recalculate"),
                             ("post", f"route-history/{route}/start-trip"),
                             ("post", f"routes/{route}/start-trip"), ("post", f"routes/{route}/check-in"),
                             ("post", f"routes/{route}/check-out")):
            with self.subTest(address=path):
                call = getattr(self.api, method)
                reply = call(f"{API}/{path}") if method == "get" else call(
                    f"{API}/{path}", {"farm_ids": [self.z.id], "version": "x"}, format="json")
                self.refused(reply, path)
        self.untouched()
        for path in ("route-reports?report=trips", "visit-analytics", "my-route"):
            with self.subTest(address=path):
                reply = self.api.get(f"{API}/{path}")
                self.assertIn(reply.status_code, (200, 400))
                self.no_leak(reply, path)
