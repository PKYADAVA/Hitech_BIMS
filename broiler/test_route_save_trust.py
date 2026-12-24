"""What the browser is trusted with when a round is saved, edited or deleted.

The browser chooses farms, their order and the start point. Every kilometre,
label and pin is worked out on the server, and every farm must be the user's.
"""
from __future__ import annotations

import json
from unittest import mock

import requests
from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from alerts.models import AuditLog
from broiler.models import (Branch, BroilerFarm, Farmer, FarmRoute, Region, Supervisor)
from user.models import GroupAccessProfile, GroupTabPermission

# Straight-line routing: the figures are real sums and nothing leaves the machine.
STRAIGHT = override_settings(ROUTING=dict(settings.ROUTING, PROVIDER="straight", DAILY_LIMIT=0))
ROADS = override_settings(ROUTING=dict(settings.ROUTING, PROVIDER="osrm", BASE_URL="",
                                       DAILY_LIMIT=0, ALLOW_PUBLIC_SERVICE=True,
                                       ALLOW_STRAIGHT_LINE_FALLBACK=True))


class Fixtures(TestCase):
    def setUp(self):
        cache.clear()
        region = Region.objects.create(description="East")
        self.branch = Branch.objects.create(branch_name="North", region=region, prefix="NTH",
                                            latitude=26.40, longitude=82.50)
        self.other = Branch.objects.create(branch_name="South", region=region, prefix="STH")
        farmer = Farmer.objects.create(farmer_name="S. Yadav")

        def farm(name, branch, lat, lng):
            supervisor, _ = Supervisor.objects.get_or_create(name=f"{branch.branch_name} sup",
                                                             branch=branch)
            return BroilerFarm.objects.create(farm_name=name, branch=branch, supervisor=supervisor,
                                              farmer=farmer, farm_latitude=lat, farm_longitude=lng)

        self.mine = farm("Mine", self.branch, 26.45, 82.55)
        self.second = farm("Second", self.branch, 26.60, 82.90)
        self.theirs = farm("Theirs", self.other, 27.00, 81.50)
        self.user = self.member("planner", [self.branch])

    def member(self, name, branches, planner=None, history=None):
        user = User.objects.create_user(name, password="x")
        group = Group.objects.create(name=name)
        user.groups.add(group)
        access = GroupAccessProfile.objects.create(group=group, all_branches=False)
        access.branches.add(*branches)
        for tab, rights in (
                ("farm_map_planner", planner or dict(can_view=True, can_add=True, can_edit=True)),
                ("route_history", history or dict(can_view=True, can_add=True, can_edit=True,
                                                  can_delete=True))):
            GroupTabPermission.objects.create(group=group, tab_code=tab, **rights)
        return user

    def post(self, name, body, *args, client=None):
        return (client or self.client).post(reverse(name, args=args), data=json.dumps(body),
                                            content_type="application/json")

    def calculated(self, farms=None, user=None, **extra):
        self.client.force_login(user or self.user)
        body = dict({"farm_ids": [f.id for f in (farms or [self.mine])],
                     "branch": self.branch.id, "keep_order": True}, **extra)
        reply = self.post("farm_route_calculate", body)
        self.assertEqual(200, reply.status_code, reply.content)
        return reply.json()

    def saved(self, farms=None, **extra):
        plan = self.calculated(farms)
        reply = self.post("farm_route_save", dict({"plan": plan, "branch": self.branch.id},
                                                  **extra))
        self.assertEqual(200, reply.status_code, reply.content)
        return FarmRoute.objects.get(id=reply.json()["id"])

    def farm_ids(self, route):
        return [s.farm_id for s in route.stops.all().order_by("sequence") if s.farm_id]


def with_farm(plan, farm_id):
    forged = json.loads(json.dumps(plan))
    for stop in forged["stops"]:
        if stop["farm_id"]:
            stop["farm_id"] = farm_id
    return forged


@STRAIGHT
class SavingTests(Fixtures):
    def test_figures_labels_and_pins_come_from_the_server(self):
        plan = self.calculated()
        forged = json.loads(json.dumps(plan))
        forged.update(distance_km=999, minutes=999, basis="road", provider="made-up",
                      geometry={"type": "points", "coordinates": [[0, 0]]})
        for stop in forged["stops"]:
            stop.update(leg_distance_km=999, cumulative_distance_km=999, latitude=1.0,
                        longitude=1.0, label="Somewhere else", sequence=77)
        reply = self.post("farm_route_save", {"plan": forged, "branch": self.branch.id})
        self.assertEqual(200, reply.status_code, reply.content)

        route = FarmRoute.objects.get()
        self.assertEqual(plan["distance_km"], float(route.planned_distance_km))
        self.assertEqual(plan["minutes"], route.planned_minutes)
        self.assertEqual("straight", route.provider)
        self.assertEqual(FarmRoute.BASIS_STRAIGHT, route.distance_basis)
        self.assertNotEqual(forged["geometry"], route.geometry)
        stops = list(route.stops.all().order_by("sequence"))
        self.assertEqual([1, 2, 3], [s.sequence for s in stops])
        farm = stops[1]
        self.assertEqual((self.mine.id, "Mine", 26.45, 82.55),
                         (farm.farm_id, farm.label, float(farm.latitude), float(farm.longitude)))
        self.assertLess(max(float(s.cumulative_distance_km) for s in stops), 999)

    def test_another_branchs_farm_is_refused(self):
        plan = with_farm(self.calculated(), self.theirs.id)
        for name, extra in (("farm_route_save", {}),
                            ("route_save_as_template", {"template_name": "T"})):
            reply = self.post(name, dict(extra, plan=plan))
            self.assertEqual(403, reply.status_code, reply.content)
        self.assertFalse(FarmRoute.objects.exists())

    def test_farm_references_that_are_not_farms_are_refused(self):
        plan = self.calculated()
        for farm_id, status in ((10 ** 9, 403), (True, 400), (str(self.mine.id), 400),
                                (-4, 400), (2 ** 70, 400), ([1], 400)):
            reply = self.post("farm_route_save", {"plan": with_farm(plan, farm_id)})
            self.assertEqual(status, reply.status_code, (farm_id, reply.content))
        for plan_body in (None, "x", {}, {"stops": "x"}, {"stops": [3]}, {"stops": []}):
            reply = self.post("farm_route_save", {"plan": plan_body})
            self.assertEqual(400, reply.status_code, (plan_body, reply.content))
        self.assertFalse(FarmRoute.objects.exists())

    def test_impossible_start_points_are_refused(self):
        plan = self.calculated()
        for lat, lng in ((200, 82), (26, 999), ("nan", 82), ("inf", 82), (0, 0), ("abc", 1),
                         (None, None), ([26], 82)):
            body = dict(plan, start={"label": "x", "latitude": lat, "longitude": lng})
            reply = self.post("farm_route_save", {"plan": body})
            self.assertEqual(400, reply.status_code, (lat, lng, reply.content))
        self.assertFalse(FarmRoute.objects.exists())

    def test_calculate_refuses_an_impossible_start(self):
        self.client.force_login(self.user)
        reply = self.post("farm_route_calculate",
                          {"farm_ids": [self.mine.id], "branch": self.branch.id,
                           "start_latitude": "nan", "start_longitude": 82})
        self.assertEqual(400, reply.status_code, reply.content)

    def test_the_owner_is_whoever_is_signed_in(self):
        plan = self.calculated()
        stranger = User.objects.create_user("stranger", password="x")
        reply = self.post("farm_route_save",
                          {"plan": plan, "created_by": stranger.id, "created_by_id": stranger.id,
                           "route_no": "RT-FORGED", "status": "completed", "trip": 1})
        route = FarmRoute.objects.get(id=reply.json()["id"])
        self.assertEqual(self.user, route.created_by)
        self.assertNotEqual("RT-FORGED", route.route_no)
        self.assertEqual(FarmRoute.STATUS_PLANNED, route.status)
        self.assertIsNone(route.trip_id)

    def test_a_branch_or_supervisor_not_yours_is_refused(self):
        plan = self.calculated()
        supervisor = Supervisor.objects.get(name="South sup")
        for extra in ({"branch": self.other.id}, {"supervisor": supervisor.id},
                      {"branch": 10 ** 6}, {"branch": "abc"}):
            reply = self.post("farm_route_save", dict(extra, plan=plan))
            self.assertEqual(403, reply.status_code, (extra, reply.content))
        self.assertFalse(FarmRoute.objects.exists())

    def test_date_and_name_are_checked(self):
        plan = self.calculated()
        for extra in ({"date": "tomorrow"}, {"date": "2026-02-31"}, {"name": "n" * 151}):
            reply = self.post("farm_route_save", dict(extra, plan=plan))
            self.assertEqual(400, reply.status_code, (extra, reply.content))
        self.assertFalse(FarmRoute.objects.exists())

    def test_an_unknown_mode_becomes_distance(self):
        route = self.saved(mode="x" * 80, roundtrip=False)
        self.assertEqual("distance", route.mode)
        self.assertFalse(route.returns_to_start)
        self.assertIsNone(route.end_latitude)

    def test_a_template_is_measured_on_the_server_too(self):
        plan = self.calculated()
        plan["distance_km"] = 999
        reply = self.post("route_save_as_template", {"template_name": "Monday", "plan": plan})
        self.assertEqual(200, reply.status_code, reply.content)
        route = FarmRoute.objects.get()
        self.assertTrue(route.is_template)
        self.assertLess(float(route.planned_distance_km), 999)

    def test_nobody_signed_out_can_calculate_save_edit_or_delete(self):
        route = self.saved()
        plan = self.calculated()
        self.client.logout()
        for name, args in (("farm_route_calculate", ()), ("farm_route_save", ()),
                           ("route_save_as_template", ()), ("route_update", (route.id,)),
                           ("route_delete", (route.id,))):
            reply = self.post(name, {"plan": plan, "farm_ids": [self.mine.id]}, *args)
            self.assertIn(reply.status_code, (302, 401, 403), name)
        self.assertEqual(1, FarmRoute.objects.count())

    def test_a_forged_cross_site_post_is_refused(self):
        route = self.saved()
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        reply = self.post("route_delete", {}, route.id, client=client)
        self.assertEqual(403, reply.status_code)
        self.assertTrue(FarmRoute.objects.filter(id=route.id).exists())


@ROADS
class RoutingDownTests(Fixtures):
    def test_an_estimate_does_not_replace_the_road_route_on_screen(self):
        with STRAIGHT:
            plan = self.calculated()
        plan.update(estimated=False, basis="road")
        cache.clear()
        with mock.patch("requests.get", side_effect=requests.ConnectionError("down")):
            reply = self.post("farm_route_save", {"plan": plan})
            self.assertEqual(503, reply.status_code, reply.content)
            self.assertFalse(FarmRoute.objects.exists())
            # The screen already showed estimates, and said so.
            reply = self.post("farm_route_save", {"plan": dict(plan, estimated=True)})
        self.assertEqual(200, reply.status_code, reply.content)
        self.assertEqual(FarmRoute.BASIS_STRAIGHT, FarmRoute.objects.get().distance_basis)


@STRAIGHT
class EditingTests(Fixtures):
    def edit_body(self, route, farms, **extra):
        plan = self.calculated(farms)
        route.refresh_from_db()
        return dict({"plan": plan, "branch": self.branch.id, "name": "Changed",
                     "date": "2026-12-24", "version": route.updated_at.isoformat()}, **extra)

    def test_edit_keeps_the_route_and_measures_it_again(self):
        route = self.saved([self.mine])
        number, was = route.route_no, route.planned_distance_km
        body = self.edit_body(route, [self.second, self.mine])
        body["plan"]["distance_km"] = 999
        reply = self.post("route_update", body, route.id)
        self.assertEqual(200, reply.status_code, reply.content)

        route.refresh_from_db()
        self.assertEqual((number, self.user, "Changed", "2026-12-24", FarmRoute.STATUS_PLANNED),
                         (route.route_no, route.created_by, route.name,
                          route.date.isoformat(), route.status))
        self.assertEqual([self.second.id, self.mine.id], self.farm_ids(route))
        self.assertGreater(route.planned_distance_km, was)
        self.assertLess(route.planned_distance_km, 999)
        self.assertEqual(reply.json()["distance_km"], float(route.planned_distance_km))
        self.assertEqual(route.updated_at.isoformat(), reply.json()["version"])
        self.assertEqual(1, FarmRoute.objects.count())

        entries = AuditLog.objects.filter(model_name="broiler.FarmRoute", object_id=str(route.id),
                                          action="update", performed_by=self.user)
        self.assertTrue(entries.exists())

        # A second change from the same screen uses the version it was given.
        body.update(version=reply.json()["version"], name="Again")
        self.assertEqual(200, self.post("route_update", body, route.id).status_code)

    def test_the_change_of_farms_is_in_the_audit_trail(self):
        route = self.saved([self.mine])
        reply = self.post("route_update", self.edit_body(route, [self.second]), route.id)
        self.assertEqual(200, reply.status_code, reply.content)
        written = json.dumps([[e.before, e.after, getattr(e, "changed_fields", None)]
                              for e in AuditLog.objects.filter(
                                  model_name="broiler.FarmRoute", object_id=str(route.id),
                                  action="update")], default=str)
        self.assertIn("Mine", written)
        self.assertIn("Second", written)

    def test_an_out_of_date_screen_does_not_overwrite(self):
        route = self.saved()
        body = self.edit_body(route, [self.second])
        route.name = "Changed by a colleague"
        route.save()
        reply = self.post("route_update", body, route.id)
        self.assertEqual(409, reply.status_code, reply.content)
        self.assertEqual([self.mine.id], self.farm_ids(route))

    def test_edit_cannot_add_another_branchs_farm(self):
        route = self.saved()
        body = self.edit_body(route, [self.mine])
        body["plan"] = with_farm(body["plan"], self.theirs.id)
        reply = self.post("route_update", body, route.id)
        self.assertEqual(403, reply.status_code, reply.content)
        self.assertEqual([self.mine.id], self.farm_ids(route))

    def test_a_route_with_a_farm_you_cannot_see_is_not_yours_to_change(self):
        route = self.saved([self.mine, self.second])
        body = self.edit_body(route, [self.mine])
        BroilerFarm.objects.filter(id=self.second.id).update(branch=self.other,
                                                             supervisor=self.theirs.supervisor)
        for name, sent in (("route_update", body), ("route_delete", {}),
                           ("route_duplicate", {}), ("route_recalculate", {}),
                           ("route_start_trip", {})):
            reply = self.post(name, sent, route.id)
            self.assertIn(reply.status_code, (403, 404), (name, reply.content))
        self.assertEqual(1, FarmRoute.objects.count())
        self.assertEqual([self.mine.id, self.second.id], self.farm_ids(route))

    def test_another_branchs_route_cannot_be_touched(self):
        route = self.saved()
        outsider = self.member("outsider", [self.other])
        self.client.force_login(outsider)
        for name in ("route_update", "route_delete"):
            reply = self.post(name, {}, route.id)
            self.assertIn(reply.status_code, (400, 403, 404), (name, reply.content))
        self.assertTrue(FarmRoute.objects.filter(id=route.id).exists())

    def test_edit_and_delete_need_their_own_rights(self):
        route = self.saved()
        body = self.edit_body(route, [self.second])
        viewer = self.member("viewer", [self.branch], history=dict(can_view=True))
        self.client.force_login(viewer)
        for name, sent in (("route_update", body), ("route_delete", {})):
            reply = self.post(name, sent, route.id)
            self.assertEqual(403, reply.status_code, (name, reply.content))
        self.assertEqual([self.mine.id], self.farm_ids(route))

        page = self.client.get(reverse("route_history"))
        self.assertNotContains(page, 'class="btn btn-outline-danger rh-delete"')
        self.assertNotContains(page, "?edit=")
        planner = self.client.get(reverse("farm_map_planner"), {"edit": route.id})
        self.assertNotContains(planner, 'id="fmp-edit"')
        self.assertContains(planner, "do not have the right to edit")

    def test_the_screens_offer_edit_and_delete(self):
        route = self.saved()
        page = self.client.get(reverse("route_history"))
        self.assertContains(page, f"?edit={route.id}")
        self.assertContains(page, f'data-no="{route.route_no}"')
        planner = self.client.get(reverse("farm_map_planner"), {"edit": route.id})
        self.assertContains(planner, 'id="fmp-edit"')
        self.assertContains(planner, "Apply Changes")
        self.assertContains(planner, reverse("route_update", args=[route.id]))

    def test_a_started_or_completed_route_is_locked(self):
        for status in (FarmRoute.STATUS_STARTED, FarmRoute.STATUS_COMPLETED):
            route = self.saved()
            body = self.edit_body(route, [self.second])
            FarmRoute.objects.filter(id=route.id).update(status=status)
            route.refresh_from_db()
            body["version"] = route.updated_at.isoformat()
            for name, sent in (("route_update", body), ("route_delete", {})):
                reply = self.post(name, sent, route.id)
                self.assertEqual(400, reply.status_code, (status, name, reply.content))
            self.assertEqual([self.mine.id], self.farm_ids(route))
            planner = self.client.get(reverse("farm_map_planner"), {"edit": route.id})
            self.assertNotContains(planner, 'id="fmp-edit"')

    def test_a_cancelled_route_can_be_deleted_but_not_edited(self):
        route = self.saved()
        body = self.edit_body(route, [self.second])
        FarmRoute.objects.filter(id=route.id).update(status=FarmRoute.STATUS_CANCELLED)
        self.assertEqual(400, self.post("route_update", body, route.id).status_code)
        self.assertEqual(200, self.post("route_delete", {}, route.id).status_code)

    def test_delete_removes_the_route_and_says_who(self):
        route = self.saved()
        number, route_id = route.route_no, route.id
        self.assertEqual(405, self.client.get(reverse("route_delete", args=[route_id])).status_code)
        reply = self.post("route_delete", {}, route_id)
        self.assertEqual({"deleted": number}, reply.json())
        self.assertFalse(FarmRoute.objects.filter(id=route_id).exists())
        self.assertTrue(AuditLog.objects.filter(
            model_name="broiler.FarmRoute", object_id=str(route_id), action="delete",
            performed_by=self.user).exists())
        self.assertIn(self.post("route_delete", {}, route_id).status_code, (403, 404))

    def test_a_template_is_not_deleted_from_here(self):
        route = self.saved()
        FarmRoute.objects.filter(id=route.id).update(is_template=True, template_name="T")
        self.assertEqual(404, self.post("route_delete", {}, route.id).status_code)


@STRAIGHT
class SavedOrderAndBranchTests(Fixtures):
    def test_recalculate_keeps_the_saved_order(self):
        # Far one first: not the order the planner would choose.
        route = self.saved([self.second, self.mine], roundtrip=False)
        reply = self.post("route_recalculate", {}, route.id)
        self.assertEqual(200, reply.status_code, reply.content)
        route.refresh_from_db()
        self.assertEqual([self.second.id, self.mine.id], self.farm_ids(route))

    def test_all_branches_takes_the_branch_its_farms_share(self):
        # With no branch chosen there is no branch office to start from.
        plan = self.calculated([self.mine, self.second], branch="",
                               start_latitude=26.4, start_longitude=82.5)
        reply = self.post("farm_route_save", {"plan": plan, "branch": ""})
        self.assertEqual(200, reply.status_code, reply.content)
        route = FarmRoute.objects.get()
        self.assertEqual(self.branch, route.branch)
        self.assertIsNone(route.supervisor)

    def test_farms_of_two_branches_leave_the_branch_empty(self):
        both = self.member("manager", [self.branch, self.other])
        plan = self.calculated([self.mine, self.theirs], user=both)
        reply = self.post("farm_route_save", {"plan": plan, "branch": ""})
        self.assertEqual(200, reply.status_code, reply.content)
        self.assertIsNone(FarmRoute.objects.get().branch)


@STRAIGHT
class StartDistanceTests(Fixtures):
    def test_distances_cover_only_your_farms(self):
        self.client.force_login(self.user)
        reply = self.client.get(reverse("farm_distances_from_start"),
                                {"lat": "26.40", "lng": "82.50"})
        self.assertEqual({str(self.mine.id), str(self.second.id)},
                         set(reply.json()["distances"]))

    def test_an_impossible_start_is_refused(self):
        self.client.force_login(self.user)
        for lat, lng in (("nan", "1"), ("200", "1"), ("x", "1"), ("0", "0")):
            reply = self.client.get(reverse("farm_distances_from_start"), {"lat": lat, "lng": lng})
            self.assertEqual(400, reply.status_code, (lat, lng))
