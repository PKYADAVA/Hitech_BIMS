"""A supervisor's suggested round: which farms it picks, and what the phone is told.

The roads are the straight-line provider's, which is deterministic and needs no
network. Positions are public city centres, so the distances are ones anybody can
check on a map: Lucknow is the office; Barabanki, Malihabad and Mohanlalganj are a short
drive from it, Unnao a longer one; Ayodhya is a long one.
"""
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from broiler.models import (Branch, BroilerBatch, BroilerFarm, Farmer, FarmRoute, Region,
                            Supervisor)
from broiler.services import supervisor_round as sr
from broiler.services.routing import RouteService, StraightLineProvider
from hr.models import Employee, SupervisorTrip, SupervisorTripVisit

LUCKNOW = (26.8467, 80.9462)
BARABANKI = (26.9266, 81.1859)
UNNAO = (26.5393, 80.4878)
MALIHABAD = (26.9244, 80.7096)
MOHANLALGANJ = (26.6833, 80.9833)
RAEBARELI = (26.2124, 81.2325)
AYODHYA = (26.7922, 82.1998)

STRAIGHT = {"PROVIDER": "straight"}


class _World(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.region = Region.objects.create(description="East")
        self.branch = Branch.objects.create(
            branch_name="Lucknow", region=self.region, prefix="LKO",
            latitude=LUCKNOW[0], longitude=LUCKNOW[1])
        self.user = get_user_model().objects.create_user("sup1", "s@x.com", "Str0ngPass!")
        self.employee = Employee.objects.create(full_name="A. Verma", user=self.user)
        self.sup = Supervisor.objects.create(branch=self.branch, name="A. Verma",
                                             employee=self.employee)
        self.farmer = Farmer.objects.create(farmer_name="S. Yadav")
        self.service = RouteService(provider=StraightLineProvider())

    def farm(self, name, where, *, supervisor=None, priority="normal", birds=True):
        farm = BroilerFarm.objects.create(
            branch=self.branch, supervisor=supervisor or self.sup, farmer=self.farmer,
            region=self.region, line="L1", farm_name=name, farm_capacity=5000,
            farm_latitude=where[0] if where else None,
            farm_longitude=where[1] if where else None, visit_priority=priority)
        if birds:
            BroilerBatch.objects.create(broiler_farm=farm, batch_name=f"{name}-B1")
        return farm

    def visit(self, farm, days_ago):
        trip = SupervisorTrip.objects.create(employee=self.employee)
        when = timezone.now() - timedelta(days=days_ago)
        return SupervisorTripVisit.objects.create(trip=trip, farm=farm, checked_in_at=when)

    def suggest(self, **kw):
        return sr.suggest_round(self.sup, service=self.service, **kw)

    def names(self, result):
        return [f["name"] for f in result["farms"]]


class ChoosingTests(_World):
    def test_the_farm_nobody_has_visited_is_chosen_ahead_of_one_seen_lately(self):
        self.farm("Recent", BARABANKI)
        self.farm("Neglected", UNNAO)
        self.visit(BroilerFarm.objects.get(farm_name="Recent"), 1)
        with override_settings(SUPERVISOR_ROUND={"MAX_FARMS": 1}):
            result = self.suggest()
        self.assertEqual(self.names(result), ["Neglected"])

    def test_a_farm_that_does_not_fit_the_day_is_left_out_and_counted(self):
        self.farm("Barabanki", BARABANKI, priority="high")
        self.farm("Malihabad", MALIHABAD)
        self.farm("Ayodhya", AYODHYA)
        result = self.suggest()
        self.assertIn("Barabanki", self.names(result))
        self.assertIn("Malihabad", self.names(result))
        self.assertNotIn("Ayodhya", self.names(result))
        self.assertEqual(result["left_out"], 1)

    def test_the_most_urgent_farm_is_taken_even_when_it_alone_is_too_far(self):
        self.farm("Ayodhya", AYODHYA, priority="critical")
        self.farm("Barabanki", BARABANKI)
        result = self.suggest()
        self.assertIn("Ayodhya", self.names(result))

    def test_a_day_holds_no_more_farms_than_the_limit(self):
        for i, where in enumerate([BARABANKI, MALIHABAD, MOHANLALGANJ]):
            self.farm(f"F{i}", where)
        with override_settings(SUPERVISOR_ROUND={"MAX_FARMS": 2, "MAX_KM": 900}):
            result = self.suggest()
        self.assertEqual(len(result["farms"]), 2)
        self.assertEqual(result["left_out"], 1)

    def test_a_farm_with_no_birds_is_never_suggested(self):
        self.farm("Empty", BARABANKI, birds=False)
        self.farm("Stocked", UNNAO)
        self.assertEqual(self.names(self.suggest()), ["Stocked"])

    def test_a_farm_with_no_pin_is_counted_not_invented(self):
        self.farm("Pinned", UNNAO)
        self.farm("Unpinned", None)
        result = self.suggest()
        self.assertEqual(self.names(result), ["Pinned"])
        self.assertEqual(result["gps_missing"], 1)

    def test_another_supervisors_farm_is_never_chosen(self):
        other = Supervisor.objects.create(branch=self.branch, name="B. Singh")
        self.farm("Mine", UNNAO)
        self.farm("Theirs", BARABANKI, supervisor=other)
        self.assertEqual(self.names(self.suggest()), ["Mine"])

    def test_a_farm_closed_by_settlement_is_not_a_farm_with_birds(self):
        farm = self.farm("Settled", BARABANKI)
        BroilerBatch.objects.filter(broiler_farm=farm).update(is_closed=True)
        self.farm("Live", UNNAO)
        self.assertEqual(self.names(self.suggest()), ["Live"])

    def test_it_says_why_each_farm_is_there(self):
        self.farm("Never", MOHANLALGANJ)
        seen = self.farm("Twelve", BARABANKI, priority="critical")
        self.visit(seen, 12)
        rows = {f["name"]: f for f in self.suggest()["farms"]}
        self.assertEqual(rows["Never"]["reason"], "never visited")
        self.assertIsNone(rows["Never"]["days_since_visit"])
        self.assertEqual(rows["Twelve"]["reason"], "last visited 12 days ago, critical priority")
        self.assertEqual(rows["Twelve"]["days_since_visit"], 12)

    def test_the_round_starts_at_the_branch_and_comes_home(self):
        self.farm("Unnao", UNNAO)
        stops = self.suggest()["plan"]["stops"]
        self.assertEqual([s["kind"] for s in stops], ["start", "farm", "end"])
        self.assertEqual(stops[0]["label"], "Lucknow")

    def test_straight_line_figures_are_labelled_as_estimates(self):
        self.farm("Unnao", UNNAO)
        self.assertTrue(self.suggest()["plan"]["estimated"])

    def test_a_round_that_measures_longer_than_the_ruler_said_drops_a_farm(self):
        """The choosing is done on a ruler; the road may come out much longer."""

        class Winding(StraightLineProvider):
            ROAD_FACTOR = 3.0

        for i, where in enumerate([BARABANKI, MALIHABAD, MOHANLALGANJ]):
            self.farm(f"F{i}", where)
        with override_settings(SUPERVISOR_ROUND={"MAX_KM": 200, "MAX_FARMS": 6}):
            fits = sr.suggest_round(self.sup, service=self.service)
            winding = sr.suggest_round(
                self.sup, service=RouteService(provider=Winding()))
        self.assertLess(len(winding["farms"]), len(fits["farms"]))
        self.assertGreaterEqual(len(winding["farms"]), 1)

    def test_nothing_is_written(self):
        self.farm("Unnao", UNNAO)
        self.suggest()
        self.assertEqual(FarmRoute.objects.count(), 0)


class _CountingRoads(StraightLineProvider):
    """Answers as if it were a road network, and counts the questions put to it."""

    basis = "road"
    name = "counting"

    def __init__(self):
        super().__init__()
        self.asked = 0

    def route(self, points, mode="distance"):
        self.asked += 1
        return super().route(points, mode)

    def matrix(self, points, mode="distance"):
        self.asked += 1
        return super().matrix(points, mode)


class WhatTheRoadServiceIsAskedTests(_World):
    """A free plan allows a few hundred table requests a day for everyone."""

    def setUp(self):
        super().setUp()
        self.roads = _CountingRoads()
        self.service = RouteService(provider=self.roads)
        self.farm("Barabanki", BARABANKI)
        self.farm("Malihabad", MALIHABAD)

    def test_looking_again_does_not_ask_the_roads_again(self):
        self.suggest()
        after_first = self.roads.asked
        self.assertGreater(after_first, 0)
        again = self.suggest()
        self.assertEqual(self.roads.asked, after_first)
        self.assertFalse(again["plan"]["estimated"])

    def test_accepting_what_was_just_shown_does_not_ask_either(self):
        shown = self.suggest()
        after_first = self.roads.asked
        ids = [f["farm_id"] for f in shown["farms"]]
        route = sr.accept_round(self.sup, ids, service=self.service)
        self.assertEqual(self.roads.asked, after_first)
        self.assertEqual(route.farm_count, 2)
        self.assertEqual(route.distance_basis, FarmRoute.BASIS_ROAD)

    def test_choosing_the_farms_asks_the_roads_nothing(self):
        """Only the round that was chosen is measured, never the farms considered."""
        for i, where in enumerate([UNNAO, RAEBARELI, AYODHYA, MOHANLALGANJ]):
            self.farm(f"Extra{i}", where)
        sr.rank(sr.candidate_farms(self.sup))
        self.assertEqual(self.roads.asked, 0)

    def test_an_estimate_is_not_kept(self):
        """Straight-line answers are tried against the roads again next time."""
        with mock.patch.object(sr.control, "cache_set") as kept:
            sr.suggest_round(self.sup, service=RouteService(provider=StraightLineProvider()))
        kept.assert_not_called()


class WhenThereIsNothingToSuggestTests(_World):
    def test_a_branch_with_no_pin_still_gets_a_round_from_the_middle_of_its_farms(self):
        self.branch.latitude = self.branch.longitude = None
        self.branch.save()
        self.farm("Malihabad", MALIHABAD)
        self.farm("Barabanki", BARABANKI)
        result = self.suggest()
        self.assertIsNotNone(result["plan"])
        self.assertEqual(sorted(self.names(result)), ["Barabanki", "Malihabad"])
        start = result["plan"]["start"]
        self.assertEqual(start["label"], sr.CENTRE_LABEL)
        self.assertAlmostEqual(start["latitude"], (MALIHABAD[0] + BARABANKI[0]) / 2, places=4)
        self.assertAlmostEqual(start["longitude"], (MALIHABAD[1] + BARABANKI[1]) / 2, places=4)
        self.assertTrue(result["plan"]["start_derived"])
        self.assertIn("no pinned location", result["plan"]["start_note"])

    def test_a_pinned_branch_is_not_told_its_start_was_worked_out(self):
        self.farm("Unnao", UNNAO)
        plan = self.suggest()["plan"]
        self.assertFalse(plan["start_derived"])
        self.assertEqual(plan["start_note"], "")
        self.assertEqual(plan["start"]["label"], "Lucknow")

    def test_no_pin_on_the_branch_or_on_any_farm_says_the_farms_need_one(self):
        self.branch.latitude = self.branch.longitude = None
        self.branch.save()
        self.farm("Unpinned", None)
        result = self.suggest()
        self.assertIsNone(result["plan"])
        self.assertIn("location on the map", result["message"])

    def test_no_farm_with_birds_says_so(self):
        self.farm("Empty", UNNAO, birds=False)
        result = self.suggest()
        self.assertIsNone(result["plan"])
        self.assertIn("birds", result["message"])

    def test_farms_with_birds_but_no_pin_say_so(self):
        self.farm("Unpinned", None)
        result = self.suggest()
        self.assertIsNone(result["plan"])
        self.assertIn("location", result["message"])

    def test_the_switch_turns_it_off(self):
        self.farm("Unnao", UNNAO)
        with override_settings(SUPERVISOR_ROUND={"ENABLED": False}):
            result = self.suggest()
        self.assertIsNone(result["plan"])
        self.assertIn("switched off", result["message"])


@override_settings(ROUTING=STRAIGHT)
class PhoneApiTests(_World):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.url = reverse("api:broiler-my-route-suggestion")
        self.barabanki = self.farm("Barabanki", BARABANKI)
        self.unnao = self.farm("Malihabad", MALIHABAD)

    def body(self, response):
        data = response.json()
        return data.get("data", data)

    def test_a_supervisor_with_no_round_is_offered_one(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        suggestion = self.body(response)["suggestion"]
        self.assertEqual(sorted(f["name"] for f in suggestion["farms"]), ["Barabanki", "Malihabad"])
        self.assertTrue(suggestion["estimated"])
        self.assertEqual(suggestion["stops"][0]["kind"], "start")
        self.assertNotIn("geometry", suggestion)
        self.assertEqual(FarmRoute.objects.count(), 0)

    def test_a_supervisor_with_a_round_today_is_not_offered_another(self):
        FarmRoute.objects.create(date=self.today, branch=self.branch, supervisor=self.sup,
                                 status=FarmRoute.STATUS_PLANNED)
        body = self.body(self.client.get(self.url))
        self.assertIsNone(body["suggestion"])
        self.assertTrue(body["has_round"])

    def test_a_cancelled_round_does_not_count(self):
        FarmRoute.objects.create(date=self.today, branch=self.branch, supervisor=self.sup,
                                 status=FarmRoute.STATUS_CANCELLED)
        self.assertIsNotNone(self.body(self.client.get(self.url))["suggestion"])

    def test_a_login_that_is_not_a_supervisor_gets_a_plain_answer(self):
        office = get_user_model().objects.create_user("office", "o@x.com", "Str0ngPass!")
        client = APIClient()
        client.force_authenticate(office)
        body = self.body(client.get(self.url))
        self.assertIsNone(body["suggestion"])
        self.assertIn("supervisor", body["message"])
        self.assertEqual(client.post(self.url, {"farm_ids": [1]}, format="json").status_code, 404)

    def test_it_needs_a_login(self):
        self.assertIn(APIClient().get(self.url).status_code, (401, 403))

    def test_accepting_saves_todays_round_for_this_supervisor(self):
        response = self.client.post(
            self.url, {"farm_ids": [self.barabanki.id, self.unnao.id]}, format="json")
        self.assertEqual(response.status_code, 201)
        route = FarmRoute.objects.get()
        self.assertEqual(route.supervisor, self.sup)
        self.assertEqual(route.date, self.today)
        self.assertEqual(route.mode, FarmRoute.MODE_SUPERVISOR)
        self.assertEqual(route.status, FarmRoute.STATUS_PLANNED)
        self.assertEqual(route.created_by, self.user)
        self.assertEqual(route.farm_count, 2)
        # And it is what the day's screen then reads.
        mine = self.body(self.client.get(reverse("api:broiler-my-route")))["route"]
        self.assertEqual(mine["route_no"], route.route_no)

    def test_a_second_acceptance_is_refused(self):
        self.client.post(self.url, {"farm_ids": [self.unnao.id]}, format="json")
        again = self.client.post(self.url, {"farm_ids": [self.barabanki.id]}, format="json")
        self.assertEqual(again.status_code, 409)
        self.assertEqual(FarmRoute.objects.count(), 1)

    def test_another_supervisors_farm_cannot_be_put_on_the_round(self):
        other = Supervisor.objects.create(branch=self.branch, name="B. Singh")
        theirs = self.farm("Theirs", RAEBARELI, supervisor=other)
        response = self.client.post(self.url, {"farm_ids": [theirs.id]}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(FarmRoute.objects.count(), 0)

    def test_a_round_longer_than_a_day_holds_is_refused(self):
        with override_settings(SUPERVISOR_ROUND={"MAX_FARMS": 1}):
            response = self.client.post(
                self.url, {"farm_ids": [self.barabanki.id, self.unnao.id]}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("at most", str(response.json()))

    def test_nothing_chosen_is_refused(self):
        self.assertEqual(self.client.post(self.url, {"farm_ids": []}, format="json").status_code, 400)
        self.assertEqual(self.client.post(self.url, {}, format="json").status_code, 400)

    def test_ids_that_are_not_numbers_are_refused_not_a_crash(self):
        response = self.client.post(self.url, {"farm_ids": ["x"]}, format="json")
        self.assertEqual(response.status_code, 400)


class OfficePreviewTests(_World):
    """A login with no supervisor behind it can look, but not save."""

    def setUp(self):
        super().setUp()
        self.url = reverse("api:broiler-my-route-suggestion")
        self.farm("Barabanki", BARABANKI)
        self.office = get_user_model().objects.create_user("office", "o@x.com", "Str0ngPass!")
        self.client = APIClient()
        self.client.force_authenticate(self.office)

    def body(self, response):
        data = response.json()
        return data.get("data", data)

    def test_it_lists_the_supervisors_to_choose_from(self):
        body = self.body(self.client.get(self.url))
        self.assertTrue(body["preview"])
        self.assertIsNone(body["suggestion"])
        self.assertEqual([s["name"] for s in body["supervisors"]], ["A. Verma"])
        self.assertEqual(body["supervisors"][0]["branch"], "Lucknow")

    def test_choosing_one_shows_the_round_that_supervisor_would_be_offered(self):
        body = self.body(self.client.get(self.url, {"supervisor": self.sup.id}))
        self.assertEqual([f["name"] for f in body["suggestion"]["farms"]], ["Barabanki"])
        self.assertEqual(body["supervisor"]["name"], "A. Verma")

    def test_looking_writes_nothing(self):
        self.client.get(self.url, {"supervisor": self.sup.id})
        self.assertEqual(FarmRoute.objects.count(), 0)

    def test_the_office_cannot_save_a_round_for_them(self):
        response = self.client.post(self.url, {"farm_ids": [1]}, format="json")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(FarmRoute.objects.count(), 0)

    def test_a_supervisor_with_a_round_today_says_so(self):
        FarmRoute.objects.create(date=self.today, branch=self.branch, supervisor=self.sup,
                                 status=FarmRoute.STATUS_PLANNED)
        body = self.body(self.client.get(self.url, {"supervisor": self.sup.id}))
        self.assertIsNone(body["suggestion"])
        self.assertTrue(body["has_round"])

    def test_a_branch_with_no_pin_shows_a_round_and_says_where_it_starts(self):
        self.branch.latitude = None
        self.branch.longitude = None
        self.branch.save()
        body = self.body(self.client.get(self.url, {"supervisor": self.sup.id}))
        suggestion = body["suggestion"]
        self.assertTrue(suggestion["start_derived"])
        self.assertIn("no pinned location", suggestion["start_note"])
        self.assertEqual(suggestion["stops"][0]["label"], sr.CENTRE_LABEL)

    def test_a_supervisor_outside_the_login_s_branches_is_not_offered(self):
        other = Branch.objects.create(branch_name="Kanpur", region=self.region, prefix="KNP",
                                      latitude=UNNAO[0], longitude=UNNAO[1])
        stranger = Supervisor.objects.create(branch=other, name="B. Singh")
        with mock.patch("user.services.scoping.branches_for",
                        return_value=Branch.objects.filter(pk=self.branch.pk)):
            body = self.body(self.client.get(self.url))
            self.assertEqual([s["name"] for s in body["supervisors"]], ["A. Verma"])
            asked = self.body(self.client.get(self.url, {"supervisor": stranger.id}))
        self.assertIsNone(asked["suggestion"])
        self.assertIn("not in your branches", asked["message"])

    def test_a_supervisor_login_still_gets_its_own_round(self):
        client = APIClient()
        client.force_authenticate(self.user)
        body = self.body(client.get(self.url, {"supervisor": 999}))
        self.assertNotIn("preview", body)
        self.assertIsNotNone(body["suggestion"])

    def test_the_office_preview_can_choose_branch_or_middle_but_not_a_position(self):
        self.farm("Malihabad", MALIHABAD)
        client = self.client
        body = self.body(client.get(self.url, {"supervisor": self.sup.id, "start": "centre"}))
        self.assertEqual(body["suggestion"]["start_choice"], "centre")
        self.assertEqual([o["key"] for o in body["start_options"]], ["branch", "centre"])
        body = self.body(client.get(self.url, {"supervisor": self.sup.id, "start": "here",
                                               "lat": 26.9, "lng": 80.9}))
        self.assertEqual(body["suggestion"]["start_choice"], "branch")


@override_settings(ROUTING=STRAIGHT)
class NoBranchPinTests(_World):
    """A supervisor whose branch has no pin can still take the suggested round."""

    def setUp(self):
        super().setUp()
        self.branch.latitude = self.branch.longitude = None
        self.branch.save()
        self.a = self.farm("Barabanki", BARABANKI)
        self.b = self.farm("Malihabad", MALIHABAD)
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.url = reverse("api:broiler-my-route-suggestion")

    def body(self, response):
        data = response.json()
        return data.get("data", data)

    def test_the_phone_is_offered_a_round_with_the_note(self):
        suggestion = self.body(self.client.get(self.url))["suggestion"]
        self.assertTrue(suggestion["start_derived"])
        self.assertEqual(len(suggestion["farms"]), 2)

    def test_accepting_saves_a_round_that_starts_from_the_middle_of_the_farms(self):
        response = self.client.post(self.url, {"farm_ids": [self.a.id, self.b.id]}, format="json")
        self.assertEqual(response.status_code, 201)
        route = FarmRoute.objects.get()
        self.assertEqual(route.start_label, sr.CENTRE_LABEL)
        self.assertEqual(route.stops.filter(farm__isnull=False).count(), 2)


@override_settings(ROUTING=STRAIGHT)
class ChoosingTheStartTests(_World):
    """The supervisor may start from the branch, the middle of the farms, or where they are."""

    def setUp(self):
        super().setUp()
        self.a = self.farm("Barabanki", BARABANKI)
        self.b = self.farm("Malihabad", MALIHABAD)
        self.client = APIClient()
        self.client.force_authenticate(self.user)
        self.url = reverse("api:broiler-my-route-suggestion")

    def body(self, response):
        data = response.json()
        return data.get("data", data)

    def test_the_branch_is_the_default_and_is_offered(self):
        body = self.body(self.client.get(self.url))
        self.assertEqual(body["suggestion"]["start_choice"], "branch")
        self.assertEqual([o["key"] for o in body["start_options"]], ["branch", "centre", "here"])

    def test_a_branch_with_no_pin_does_not_offer_the_branch(self):
        self.branch.latitude = self.branch.longitude = None
        self.branch.save()
        body = self.body(self.client.get(self.url))
        self.assertEqual([o["key"] for o in body["start_options"]], ["centre", "here"])

    def test_the_middle_of_the_farms_can_be_chosen_when_the_branch_is_pinned(self):
        plan = self.suggest(start_choice="centre")["plan"]
        self.assertEqual(plan["start_choice"], "centre")
        self.assertEqual(plan["start"]["label"], sr.CENTRE_LABEL)
        self.assertTrue(plan["start_derived"])
        self.assertIn("not at the branch", plan["start_note"])

    def test_where_i_am_starts_the_round_from_the_phone_s_position(self):
        plan = self.suggest(start_choice="here", here=(26.9, 80.9))["plan"]
        self.assertEqual(plan["start_choice"], "here")
        self.assertEqual(plan["start"]["label"], sr.HERE_LABEL)
        self.assertAlmostEqual(plan["start"]["latitude"], 26.9)
        self.assertAlmostEqual(plan["start"]["longitude"], 80.9)
        self.assertIn("where this phone is now", plan["start_note"])

    def test_a_position_that_is_not_usable_falls_back_to_the_branch(self):
        for bad in [None, ("x", "y"), (0, 0), (91, 10), (10, 181), ("", "")]:
            plan = self.suggest(start_choice="here", here=bad)["plan"]
            self.assertEqual(plan["start_choice"], "branch", bad)

    def test_an_unknown_choice_falls_back_to_the_branch(self):
        self.assertEqual(self.suggest(start_choice="moon")["plan"]["start_choice"], "branch")

    def test_the_choice_travels_through_the_phone_api(self):
        body = self.body(self.client.get(self.url, {"start": "here", "lat": "26.9", "lng": "80.9"}))
        self.assertEqual(body["suggestion"]["start_choice"], "here")
        self.assertEqual(body["suggestion"]["stops"][0]["label"], sr.HERE_LABEL)

    def test_accepting_saves_the_chosen_start(self):
        response = self.client.post(
            self.url, {"farm_ids": [self.a.id, self.b.id], "start": "here",
                       "lat": 26.9, "lng": 80.9}, format="json")
        self.assertEqual(response.status_code, 201)
        route = FarmRoute.objects.get()
        self.assertEqual(route.start_label, sr.HERE_LABEL)
        self.assertAlmostEqual(float(route.start_latitude), 26.9, places=4)

    def test_accepting_with_junk_in_the_start_fields_does_not_crash(self):
        response = self.client.post(
            self.url, {"farm_ids": [self.a.id], "start": 5, "lat": "abc", "lng": []},
            format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(FarmRoute.objects.get().start_label, "Lucknow")
