"""PR 50 review fixes: big requests under the per-minute cap, "no road" is never 0 km,
and one unplaceable farm does not sink the other farms in a table.

Nothing here reaches a routing service: every request is a mock.
"""
import threading
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, TransactionTestCase

from broiler.models import RoutingUsage, RoutingUserUsage
from broiler.services import farm_distance
from broiler.services import routing_control as control
from broiler.services.routing import (UNREACHABLE, GoogleProvider, OpenRouteServiceProvider,
                                      OSRMProvider, RouteService, snap_note)
from broiler.services.routing_errors import (RoutingError, RoutingLimitError,
                                             RoutingNoSegmentError, RoutingPointError,
                                             RoutingRequestTooLargeError)
from broiler.test_osrm_integration import BASE, reply, routing, table_body

User = get_user_model()
ORIGIN = (26.43, 82.54)


def person(name="clerk"):
    return User.objects.create_user(name, f"{name}@x.com", "Str0ngPass!")


def farms(count, start=26.5):
    return [(round(start + i * 0.001, 4), 82.6) for i in range(count)]


def no_segment(index):
    made = reply({"code": "NoSegment",
                  "message": f"Could not find a matching segment for coordinate {index}"},
                 status=400)
    return made


# --- B: a request bigger than the minute's cap -----------------------------------

class BigRequestTests(TestCase):
    def setUp(self):
        self.ann, self.bob = person("ann"), person("bob")

    def minute_units(self):
        return RoutingUserUsage.objects.get(user=self.ann, window="minute").units

    @routing(USER_MINUTE_UNITS=600, USER_DAILY_UNITS=5000, USER_REQUEST_MAX_UNITS=2500)
    def test_630_units_are_let_through_a_clear_minute(self):
        # 7 pickup points x 90 farms is 630: above the 600 cap, below every hard limit.
        with control.acting_as(self.ann):
            reservation = control.reserve("osrm", 630)
        self.assertEqual(630, reservation.units)
        self.assertEqual(630, self.minute_units())
        self.assertEqual(630, RoutingUsage.objects.get().units)

    @routing(USER_MINUTE_UNITS=600, USER_DAILY_UNITS=5000, USER_REQUEST_MAX_UNITS=2500)
    def test_the_planners_25_point_matrix_costs_625_and_is_let_through(self):
        points = [(26.40 + i * 0.01, 82.50) for i in range(25)]
        body = {"code": "Ok", "distances": [[1000.0 * abs(i - j) for j in range(25)]
                                            for i in range(25)]}
        with control.acting_as(self.ann), mock.patch("requests.get", return_value=reply(body)):
            matrix = OSRMProvider(base_url=BASE).matrix(points)
        self.assertEqual((25, 25), (len(matrix), len(matrix[0])))
        self.assertEqual(3.0, matrix[0][3])
        self.assertEqual(625, self.minute_units())
        self.assertEqual(625, RoutingUsage.objects.get().units)

    @routing(USER_MINUTE_UNITS=600, USER_DAILY_UNITS=5000, USER_REQUEST_MAX_UNITS=2500)
    def test_a_second_big_request_in_the_same_minute_is_held_and_says_why(self):
        with control.acting_as(self.ann):
            control.reserve("osrm", 630)
            with self.assertRaises(RoutingLimitError) as caught:
                control.reserve("osrm", 630)
        text = str(caught.exception)
        self.assertIn("630", text)
        self.assertIn("630 of the 600", text)
        self.assertIn("Wait a minute", text)
        self.assertEqual(630, RoutingUsage.objects.get().units, "a refused ask is not charged")
        self.assertEqual(1, RoutingUserUsage.objects.get(user=self.ann, window="minute").denied)

    @routing(USER_MINUTE_UNITS=600, USER_DAILY_UNITS=5000, USER_REQUEST_MAX_UNITS=2500)
    def test_the_same_request_goes_through_once_the_minute_is_clear(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo

        start = datetime(2026, 12, 22, 10, 0, 30, tzinfo=ZoneInfo("Asia/Kolkata"))
        with control.acting_as(self.ann):
            with mock.patch("django.utils.timezone.now", return_value=start):
                control.reserve("osrm", 630)
                with self.assertRaises(RoutingLimitError):
                    control.reserve("osrm", 630)
            with mock.patch("django.utils.timezone.now", return_value=start.replace(minute=1)):
                control.reserve("osrm", 630)    # "wait a minute and try again" is now true
        self.assertEqual(1260, RoutingUsage.objects.get().units)

    @routing(USER_MINUTE_UNITS=10, USER_DAILY_UNITS=5000)
    def test_normal_minute_enforcement_is_unchanged_for_small_requests(self):
        with control.acting_as(self.ann):
            control.reserve("osrm", 6)
            with self.assertRaises(RoutingLimitError) as caught:
                control.reserve("osrm", 5)
            control.reserve("osrm", 4)          # still fits exactly
        self.assertIn("last minute", str(caught.exception))
        self.assertEqual(10, self.minute_units())

    @routing(USER_MINUTE_UNITS=10, USER_DAILY_UNITS=5000)
    def test_a_clear_minute_does_not_let_small_requests_past_the_cap(self):
        with control.acting_as(self.ann):
            control.reserve("osrm", 10)
            with self.assertRaises(RoutingLimitError):
                control.reserve("osrm", 1)

    @routing(USER_MINUTE_UNITS=600, USER_DAILY_UNITS=5000, USER_REQUEST_MAX_UNITS=2500)
    def test_a_request_past_the_hard_ceiling_is_refused_with_the_numbers(self):
        with control.acting_as(self.ann), self.assertRaises(RoutingRequestTooLargeError) as caught:
            control.check_size("osrm", 3000, rows=10, cols=300)
        text = str(caught.exception)
        self.assertIn("3,000", text)
        self.assertIn("2,500", text)
        self.assertIn("at most 250 farms for 10 pickup points", text)
        self.assertEqual(422, caught.exception.status)
        self.assertFalse(RoutingUsage.objects.exists(), "nothing was charged")

    @routing(USER_MINUTE_UNITS=600, USER_DAILY_UNITS=1000, USER_REQUEST_MAX_UNITS=2500)
    def test_a_request_bigger_than_a_logins_whole_day_can_never_pass(self):
        with control.acting_as(self.ann), self.assertRaises(RoutingRequestTooLargeError) as caught:
            control.reserve("osrm", 1200)
        self.assertIn("your whole allowance for a day is 1,000", str(caught.exception))

    @routing(USER_MINUTE_UNITS=600, USER_DAILY_UNITS=5000, DAILY_LIMIT=700,
             USER_MAX_SHARE_PERCENT=100)
    def test_the_days_limits_are_not_bypassed_by_the_clear_minute(self):
        with control.acting_as(self.ann):
            control.reserve("osrm", 650)        # clear minute: over the 600 cap, within the day
        with control.acting_as(self.bob), self.assertRaises(RoutingLimitError) as caught:
            control.reserve("osrm", 100)        # bob's minute is clear, but the day has 50 left
        self.assertIn("for everyone", str(caught.exception))
        self.assertEqual(650, RoutingUsage.objects.get().units)
        with control.acting_as(self.ann), self.assertRaises(RoutingLimitError):
            control.reserve("osrm", 100)        # ann's own day has 50 left too
        self.assertEqual(650, RoutingUsage.objects.get().units)

    @routing(USER_MINUTE_UNITS=600, USER_DAILY_UNITS=5000, DAILY_LIMIT=500,
             USER_MAX_SHARE_PERCENT=100)
    def test_a_request_bigger_than_the_whole_days_allowance_is_named_as_such(self):
        with control.acting_as(self.ann), self.assertRaises(RoutingRequestTooLargeError) as caught:
            control.reserve("osrm", 630)
        self.assertIn("whole routing allowance for a day is 500", str(caught.exception))


class BigRequestRaceTests(TransactionTestCase):
    @routing(USER_MINUTE_UNITS=600, USER_DAILY_UNITS=50000, USER_REQUEST_MAX_UNITS=2500)
    def test_two_workers_cannot_both_take_one_clear_minute(self):
        user = person("racer")
        outcomes, gate = [], threading.Barrier(2)

        def worker():
            try:
                with control.acting_as(user):
                    gate.wait(5)
                    control.reserve("osrm", 630)
                outcomes.append("admitted")
            except RoutingLimitError:
                outcomes.append("held")
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(15)
        self.assertEqual(["admitted", "held"], sorted(outcomes))
        self.assertEqual(630, RoutingUserUsage.objects.get(user=user, window="minute").units)


class BigTableTests(TestCase):
    """The Matrix / Compare screens: a table asked of OSRM in several calls."""

    def setUp(self):
        self.ann = person("ann")

    def answers(self, calls):
        def get(url, params=None, **kwargs):
            coords = url.split("/driving/")[1].split("?")[0].split(";")
            points = [tuple(float(x) for x in c.split(",")[::-1]) for c in coords]
            first = int(params["sources"].split(";")[-1]) + 1
            calls.append(len(points))
            return reply(table_body(points[:first], points[first:]))
        return get

    @routing(USER_MINUTE_UNITS=600, USER_DAILY_UNITS=50000, USER_REQUEST_MAX_UNITS=2500,
             CACHE_SECONDS=0)
    def test_7_pickup_points_by_90_farms_is_answered_by_road(self):
        origins = [(26.40 + i * 0.01, 82.50) for i in range(7)]
        calls = []
        with control.acting_as(self.ann), mock.patch("requests.get", self.answers(calls)):
            answer = farm_distance.table(origins, farms(90))
        self.assertEqual("road", answer["basis"])
        self.assertEqual("", answer["estimate_reason"])
        self.assertEqual((7, 90), (len(answer["distance_km"]), len(answer["distance_km"][0])))
        self.assertEqual(630, RoutingUserUsage.objects.get(user=self.ann, window="minute").units)

    @routing(USER_MINUTE_UNITS=600, USER_DAILY_UNITS=50000, USER_REQUEST_MAX_UNITS=2500,
             CACHE_SECONDS=0)
    def test_a_table_in_several_calls_is_taken_from_the_minute_once_and_from_the_day_per_call(self):
        origins = [(26.40 + i * 0.01, 82.50) for i in range(7)]
        calls = []
        # 7 x 200: three calls (90 + 90 + 20 farms) costing 630 + 630 + 140.
        with control.acting_as(self.ann), mock.patch("requests.get", self.answers(calls)):
            answer = farm_distance.table(origins, farms(200))
        self.assertEqual("road", answer["basis"])
        self.assertEqual(3, len(calls))
        self.assertEqual(200, len(answer["distance_km"][0]))
        self.assertEqual(1400, RoutingUserUsage.objects.get(user=self.ann, window="minute").units,
                         "the minute is charged once for the whole table, not twice")
        self.assertEqual(1400, RoutingUserUsage.objects.get(user=self.ann, window="day").units)
        self.assertEqual(1400, RoutingUsage.objects.get().units)

    @routing(USER_MINUTE_UNITS=600, USER_DAILY_UNITS=50000, USER_REQUEST_MAX_UNITS=2500,
             CACHE_SECONDS=0)
    def test_a_table_past_the_ceiling_names_how_many_farms_will_fit(self):
        origins = [(26.40 + i * 0.01, 82.50) for i in range(10)]
        with control.acting_as(self.ann), mock.patch("requests.get") as get:
            with self.assertRaises(RoutingRequestTooLargeError) as caught:
                farm_distance.table(origins, farms(300))
        self.assertIn("at most 250 farms for 10 pickup points", str(caught.exception))
        get.assert_not_called()
        self.assertFalse(RoutingUsage.objects.exists())

    @routing(USER_MINUTE_UNITS=600, USER_DAILY_UNITS=50000, USER_REQUEST_MAX_UNITS=2500,
             CACHE_SECONDS=0)
    def test_a_second_big_table_in_the_same_minute_is_an_honest_estimate(self):
        origins = [(26.40 + i * 0.01, 82.50) for i in range(7)]
        calls = []
        with control.acting_as(self.ann), mock.patch("requests.get", self.answers(calls)):
            farm_distance.table(origins, farms(90))
            second = farm_distance.table(origins, farms(90, start=26.7))
        self.assertEqual("straight", second["basis"])
        self.assertIn("Wait a minute", second["estimate_reason"])
        self.assertEqual(630, RoutingUserUsage.objects.get(user=self.ann, window="minute").units)

    @routing(USER_MINUTE_UNITS=600, USER_DAILY_UNITS=50000, USER_REQUEST_MAX_UNITS=2500,
             CACHE_SECONDS=0, RETRIES=0)
    def test_a_table_that_fails_hands_the_minute_back(self):
        import requests

        origins = [(26.40 + i * 0.01, 82.50) for i in range(7)]
        with control.acting_as(self.ann), mock.patch("requests.get",
                                                      side_effect=requests.ConnectionError("x")):
            answer = farm_distance.table(origins, farms(90))
        self.assertEqual("straight", answer["basis"])
        self.assertEqual(0, RoutingUserUsage.objects.get(user=self.ann, window="minute").units)
        self.assertEqual(0, RoutingUsage.objects.get().units)


# --- C: no road is never 0 km -----------------------------------------------------

class NoRoadIsNotZeroTests(TestCase):
    PAIR = [(26.40, 82.50), (26.45, 82.55)]

    def google_rows(self, *rows):
        return {"status": "OK", "rows": [{"elements": list(r)} for r in rows]}

    @staticmethod
    def ok(km, minutes=5):
        return {"status": "OK", "distance": {"value": km * 1000}, "duration": {"value": minutes * 60}}

    @routing(PROVIDER="google", API_KEY="k", BASE_URL="", DAILY_LIMIT=1000)
    def test_google_matrix_reads_no_route_as_unreachable_and_keeps_a_real_zero(self):
        provider = GoogleProvider(api_key="k")
        rows = self.google_rows([self.ok(0, 0), {"status": "ZERO_RESULTS"}],
                                [{"status": "NOT_FOUND"}, self.ok(0, 0)])
        with mock.patch.object(provider, "_get", return_value=rows):
            distance = provider.matrix(self.PAIR)
            time = provider.matrix(self.PAIR, mode="time")
        self.assertEqual([[0.0, UNREACHABLE], [UNREACHABLE, 0.0]], distance)
        self.assertEqual([[0, UNREACHABLE], [UNREACHABLE, 0]], time)

    @routing(PROVIDER="google", API_KEY="k", BASE_URL="", DAILY_LIMIT=1000)
    def test_google_table_keeps_no_route_as_none(self):
        provider = GoogleProvider(api_key="k")
        rows = self.google_rows([self.ok(3), {"status": "ZERO_RESULTS"}])
        with mock.patch.object(provider, "_get", return_value=rows):
            km, minutes = provider.table(self.PAIR[:1], self.PAIR)
        self.assertEqual([[3.0, None]], km)
        self.assertEqual([[5, None]], minutes)

    @routing(PROVIDER="google", API_KEY="k", BASE_URL="", DAILY_LIMIT=1000,
             ALLOW_STRAIGHT_LINE_FALLBACK=True)
    def test_google_zero_results_for_a_route_is_a_position_problem_not_an_outage(self):
        provider = GoogleProvider(api_key="k")
        with mock.patch.object(provider, "_get", return_value={"status": "ZERO_RESULTS",
                                                               "routes": []}):
            with self.assertRaises(RoutingPointError) as caught:
                provider.route(self.PAIR)
            self.assertIn("no road route", str(caught.exception))
            # And no ruler is shown in its place.
            with self.assertRaises(RoutingPointError):
                RouteService(provider=provider).calculate(self.PAIR)

    @routing(PROVIDER="google", API_KEY="k", BASE_URL="", DAILY_LIMIT=1000)
    def test_google_provider_errors_stay_provider_errors(self):
        provider = GoogleProvider(api_key="k")
        with mock.patch.object(provider, "_get", side_effect=RoutingError("down")):
            with self.assertRaises(RoutingError) as caught:
                provider.route(self.PAIR)
        self.assertNotIsInstance(caught.exception, RoutingPointError)

    @routing(PROVIDER="openrouteservice", API_KEY="k", BASE_URL="", DAILY_LIMIT=1000)
    def test_ors_matrix_reads_null_as_unreachable_and_keeps_a_real_zero(self):
        provider = OpenRouteServiceProvider(api_key="k")
        body = {"distances": [[0, None], [None, 0]], "durations": [[0, None], [None, 0]]}
        with mock.patch.object(provider, "_post", return_value=body):
            distance = provider.matrix(self.PAIR)
            time = provider.matrix(self.PAIR, mode="time")
        self.assertEqual([[0.0, UNREACHABLE], [UNREACHABLE, 0.0]], distance)
        self.assertEqual([[0, UNREACHABLE], [UNREACHABLE, 0]], time)

    @routing(PROVIDER="openrouteservice", API_KEY="k", BASE_URL="", DAILY_LIMIT=1000)
    def test_ors_matrix_converts_real_figures(self):
        provider = OpenRouteServiceProvider(api_key="k")
        body = {"distances": [[0, 12.3456], [12.3456, 0]], "durations": [[0, 900], [900, 0]]}
        with mock.patch.object(provider, "_post", return_value=body):
            self.assertEqual([[0.0, 12.346], [12.346, 0.0]], provider.matrix(self.PAIR))
            self.assertEqual([[0, 15], [15, 0]], provider.matrix(self.PAIR, mode="time"))

    @routing(PROVIDER="openrouteservice", API_KEY="k", BASE_URL="", DAILY_LIMIT=1000)
    def test_ors_table_keeps_no_route_as_none(self):
        provider = OpenRouteServiceProvider(api_key="k")
        body = {"distances": [[4.0, None]], "durations": [[240, None]]}
        with mock.patch.object(provider, "_post", return_value=body):
            km, minutes = provider.table(self.PAIR[:1], self.PAIR)
        self.assertEqual([[4.0, None]], km)
        self.assertEqual([[4, None]], minutes)

    @routing()
    def test_osrm_matrix_still_reads_null_as_unreachable(self):
        provider = OSRMProvider(base_url=BASE)
        body = {"code": "Ok", "distances": [[0, None], [None, 0]]}
        with mock.patch.object(provider, "_get", return_value=body):
            self.assertEqual([[0.0, UNREACHABLE], [UNREACHABLE, 0.0]],
                             provider.matrix(self.PAIR))


# --- D: one unplaceable farm in a table -------------------------------------------

class UnplaceableFarmTests(TestCase):
    """OSRM names the first position it cannot place; that farm alone is left out."""

    def asked(self, results):
        """requests.get answering from ``results``: a callable per call, in order."""
        queue, calls = list(results), []

        def get(url, params=None, **kwargs):
            coords = url.split("/driving/")[1].split("?")[0].split(";")
            points = [tuple(float(x) for x in c.split(",")[::-1]) for c in coords]
            first = int(params["sources"].split(";")[-1]) + 1
            calls.append(points)
            step = queue.pop(0)
            if callable(step) and not isinstance(step, mock.Mock):
                return step(points[:first], points[first:])
            return step
        return get, calls

    @staticmethod
    def good(origins, destinations):
        return reply(table_body(origins, destinations, snap_d=12, km=7.0))

    @routing()
    def test_one_unplaceable_farm_is_named_and_the_others_keep_their_distances(self):
        farm = farms(3)
        get, calls = self.asked([no_segment(2), self.good])    # coordinate 2 = the 2nd farm
        with mock.patch("requests.get", get):
            detail = OSRMProvider(base_url=BASE).table_detail([ORIGIN], farm)
        self.assertEqual([[7.0, None, 7.0]], detail["km"])
        self.assertEqual([[10, None, 10]], detail["minutes"])
        snaps = detail["destination_snaps"]
        self.assertEqual(3, len(snaps))
        self.assertEqual(["ok", "rejected", "ok"], [s["status"] for s in snaps])
        self.assertIsNone(snaps[1]["snap_m"])
        self.assertEqual(12, snaps[0]["snap_m"])
        self.assertEqual(2, len(calls))
        self.assertEqual(4, len(calls[0]), "the pickup point and three farms")
        self.assertEqual([ORIGIN, farm[0], farm[2]], calls[1], "the retry leaves only that farm out")
        self.assertIn("not near any road", snap_note(snaps[1], "Test Farm 7's recorded position"))

    @routing()
    def test_each_retry_is_a_real_call_and_is_charged_as_one(self):
        ann = person("ann")
        get, calls = self.asked([no_segment(2), self.good])
        with control.acting_as(ann), mock.patch("requests.get", get):
            OSRMProvider(base_url=BASE).table_detail([ORIGIN], farms(3))
        # First ask: 1 pickup x 3 farms = 3 units. Retry without the bad farm: 1 x 2 = 2.
        self.assertEqual(2, len(calls))
        self.assertEqual(5, RoutingUsage.objects.get().units)
        self.assertEqual(2, RoutingUsage.objects.get().calls)

    @routing()
    def test_two_unplaceable_farms_are_dropped_one_after_the_other(self):
        farm = farms(4)
        # The second refusal counts positions in the smaller request that was sent after the first.
        get, calls = self.asked([no_segment(1), no_segment(2), self.good])
        with mock.patch("requests.get", get):
            detail = OSRMProvider(base_url=BASE).table_detail([ORIGIN], farm)
        self.assertEqual([[None, 7.0, None, 7.0]], detail["km"])
        self.assertEqual(["rejected", "ok", "rejected", "ok"],
                         [s["status"] for s in detail["destination_snaps"]])
        self.assertEqual(3, len(calls))

    @routing()
    def test_when_every_farm_is_unplaceable_nothing_is_invented(self):
        get, calls = self.asked([no_segment(1)])
        with mock.patch("requests.get", get):
            detail = OSRMProvider(base_url=BASE).table_detail([ORIGIN], farms(1))
        self.assertEqual([[None]], detail["km"])
        self.assertEqual(["rejected"], [s["status"] for s in detail["destination_snaps"]])
        self.assertEqual(1, len(calls), "no empty table is asked for")

    @routing()
    def test_an_unplaceable_pickup_point_is_still_an_error_and_is_named(self):
        get, _calls = self.asked([no_segment(0)])
        with mock.patch("requests.get", get), self.assertRaises(RoutingNoSegmentError) as caught:
            OSRMProvider(base_url=BASE).table_detail([ORIGIN], farms(3))
        self.assertEqual(0, caught.exception.index)
        self.assertIn("pickup point", str(caught.exception))

    @routing()
    def test_with_several_pickup_points_the_bad_one_is_numbered(self):
        origins = [ORIGIN, (26.5, 82.7)]
        get, _calls = self.asked([no_segment(1)])
        with mock.patch("requests.get", get), self.assertRaises(RoutingNoSegmentError) as caught:
            OSRMProvider(base_url=BASE).table_detail(origins, farms(3))
        self.assertIn("Pickup point 2", str(caught.exception))

    @routing()
    def test_a_refusal_that_names_no_position_is_still_an_error(self):
        unnamed = reply({"code": "NoSegment", "message": "Could not find a matching segment"},
                        status=400)
        get, _calls = self.asked([unnamed])
        with mock.patch("requests.get", get), self.assertRaises(RoutingNoSegmentError):
            OSRMProvider(base_url=BASE).table_detail([ORIGIN], farms(3))

    @routing()
    def test_the_retries_are_bounded(self):
        many = OSRMProvider.MAX_UNSNAPPABLE + 2
        get, calls = self.asked([no_segment(1) for _ in range(many + 1)])
        with mock.patch("requests.get", get), self.assertRaises(RoutingNoSegmentError):
            OSRMProvider(base_url=BASE).table_detail([ORIGIN], farms(many))
        self.assertEqual(OSRMProvider.MAX_UNSNAPPABLE + 1, len(calls))

    @routing()
    def test_a_normal_table_is_still_one_call_with_its_own_snaps(self):
        get, calls = self.asked([self.good])
        with mock.patch("requests.get", get):
            detail = OSRMProvider(base_url=BASE).table_detail([ORIGIN], farms(3))
        self.assertEqual(1, len(calls))
        self.assertEqual([[7.0, 7.0, 7.0]], detail["km"])
        self.assertEqual([12, 12, 12], [s["snap_m"] for s in detail["destination_snaps"]])

    @routing(CACHE_SECONDS=0)
    def test_the_table_the_screens_use_keeps_valid_farms_and_flags_the_bad_one(self):
        farm = farms(3)
        get, _calls = self.asked([no_segment(3), self.good])
        with mock.patch("requests.get", get):
            answer = farm_distance.table([ORIGIN], farm)
        self.assertEqual("road", answer["basis"])
        self.assertEqual([[7.0, 7.0, None]], answer["distance_km"])
        self.assertEqual("rejected", answer["destination_snaps"][2]["status"])
        self.assertEqual("ok", answer["destination_snaps"][0]["status"])

    @routing(CACHE_SECONDS=0)
    def test_a_far_off_position_is_still_rejected_by_the_distance_check(self):
        """The snap-distance safety is untouched: a position moved too far has no distance."""
        def far(origins, destinations):
            body = table_body(origins, destinations)
            body["destinations"][1] = {"location": [75.7873, 26.9124], "distance": 157864}
            return reply(body)
        get, _calls = self.asked([far])
        with mock.patch("requests.get", get):
            detail = OSRMProvider(base_url=BASE).table_detail([ORIGIN], farms(3))
        self.assertEqual([[7.0, None, 7.0]], detail["km"])
        self.assertEqual("rejected", detail["destination_snaps"][1]["status"])
