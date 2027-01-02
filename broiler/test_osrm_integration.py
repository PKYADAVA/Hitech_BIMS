"""Self-hosted OSRM integration: positions, snap distance, error codes, outages.

Three kinds of test live here.

* Mocked replies (no network): coordinate checks, snap thresholds, OSRM error codes,
  what is estimated and what is refused.
* A small stand-in OSRM on 127.0.0.1 (real sockets): timeouts, connection refused,
  the circuit breaker opening and closing, caching, the day's limit.
* The real OSRM, only when OSRM_LIVE_URL is set (for example http://127.0.0.1:5000):
  technical integration checks against the Uttar Pradesh graph. These are not a
  farm-gate accuracy test: that needs measured trips, which nobody has supplied yet.

Run the live ones with:  OSRM_LIVE_URL=http://127.0.0.1:5000 manage.py test broiler.test_osrm_integration
"""
import json
import os
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock, skipUnless
from urllib.parse import urlsplit

import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from broiler.models import RoutingCacheEntry
from broiler.services import farm_distance
from broiler.services import routing_control as control
from broiler.services.route_planner import _snap_warnings
from broiler.services.routing import (UNREACHABLE, OSRMProvider, RouteService, RoutingError,
                                      RoutingPointError, config_problems, haversine_km,
                                      snap_note, snap_status, validate_point,
                                      validate_points)
from broiler.services.routing_errors import (RoutingLimitError, RoutingUnavailableError)
from broiler.test_farm_distance import Base as FarmBase

User = get_user_model()
BASE = "http://osrm.test:5000"
AKBARPUR = (26.4300, 82.5400)
AYODHYA = (26.7922, 82.1998)
GORAKHPUR = (26.7606, 83.3732)
BAHRAICH = (27.5742, 81.5947)
VARANASI = (25.3176, 82.9739)
FARM_GATE = (26.7600, 83.3600)   # synthetic point near Gorakhpur, rounded; not a real farm gate
MUMBAI = (19.0760, 72.8777)
JAIPUR = (26.9124, 75.7873)       # inside India, outside the Uttar Pradesh map


def routing(**values):
    base = dict(settings.ROUTING, PROVIDER="osrm", API_KEY="", BASE_URL=BASE, DAILY_LIMIT=0,
                PROVIDER_LIMITS={}, ALLOW_PUBLIC_SERVICE=True, ALLOW_STRAIGHT_LINE_FALLBACK=True,
                MAX_WAYPOINTS=25, TIMEOUT=8, CONNECT_TIMEOUT=4, RETRIES=1, BACKOFF_SECONDS=0,
                GATE_WAIT_SECONDS=0.3, MAX_CONCURRENT=2, USER_REQUESTS_PER_MINUTE=400,
                USER_MINUTE_UNITS=6000, USER_DAILY_UNITS=50000, USER_MAX_SHARE_PERCENT=100,
                BREAKER_FAILURES=3, BREAKER_SECONDS=30, CACHE_SECONDS=3600,
                REQUEST_BUDGET_SECONDS=20, SNAP_WARN_M=50, SNAP_REVIEW_M=150,
                SNAP_REJECT_M=1000, BBOX="6.0,68.0,38.0,98.0")
    return override_settings(ROUTING=dict(base, **values))


def move(point, metres):
    """``point`` shifted north by ``metres`` — what a router does when it snaps to a road."""
    return (point[0] + metres / 111_195.0, point[1])


def waypoints(points, snap=0):
    """OSRM's waypoint list; ``snap`` is metres each (or a list, one per point)."""
    snaps = snap if isinstance(snap, (list, tuple)) else [snap] * len(points)
    out = []
    for point, metres in zip(points, snaps):
        lat, lng = move(point, metres)
        out.append({"location": [lng, lat], "distance": metres, "name": ""})
    return out


def route_body(points, snap=0, km=12.0):
    legs = [{"distance": km * 1000, "duration": 900, "summary": "NH 27"}
            for _ in points[1:]]
    return {"code": "Ok", "routes": [{"legs": legs, "geometry": "abc"}],
            "waypoints": waypoints(points, snap)}


def table_body(origins, destinations, snap_o=0, snap_d=0, km=7.0):
    return {"code": "Ok",
            "distances": [[km * 1000] * len(destinations) for _ in origins],
            "durations": [[600] * len(destinations) for _ in origins],
            "sources": waypoints(origins, snap_o),
            "destinations": waypoints(destinations, snap_d)}


def reply(body, status=200):
    made = mock.Mock(status_code=status, content=b"x")
    made.json.return_value = body
    return made


def unreadable(status=200):
    made = mock.Mock(status_code=status, content=b"<html>")
    made.json.side_effect = ValueError("not json")
    return made


# --- positions ---------------------------------------------------------------

class PositionTests(TestCase):
    @routing()
    def test_a_good_pair_is_accepted_as_floats(self):
        self.assertEqual((26.43, 82.54), validate_point(("26.43", "82.54")))

    @routing()
    def test_swapped_latitude_and_longitude_are_named_as_swapped(self):
        # Akbarpur typed longitude first: latitude 82.5 is a valid latitude, so only the
        # area the company serves shows it is wrong.
        with self.assertRaises(RoutingPointError) as caught:
            validate_point((82.54, 26.43))
        self.assertIn("wrong way round", str(caught.exception))

    @routing()
    def test_impossible_positions_are_refused(self):
        for bad in [(95.0, 82.5), (26.4, 200.0), (float("nan"), 82.5), (26.4, float("inf")),
                    (0, 0), ("abc", "def"), (None, None), (26.4,), "26.4,82.5"]:
            with self.subTest(bad=bad), self.assertRaises(RoutingPointError):
                validate_point(bad)

    @routing()
    def test_a_position_outside_the_country_is_refused(self):
        with self.assertRaises(RoutingPointError) as caught:
            validate_point((51.5, -0.12))
        self.assertIn("outside the area", str(caught.exception))

    @routing(BBOX="off")
    def test_the_area_check_can_be_switched_off(self):
        self.assertEqual((51.5, -0.12), validate_point((51.5, -0.12)))

    @routing()
    def test_the_message_names_which_end_is_wrong(self):
        with self.assertRaises(RoutingPointError) as caught:
            validate_points([AKBARPUR, (95, 82), AYODHYA])
        self.assertIn("Stop 1", str(caught.exception))

    @routing()
    def test_osrm_gets_longitude_first(self):
        with mock.patch("requests.get", return_value=reply(route_body([AKBARPUR, AYODHYA]))) as get:
            OSRMProvider(BASE).route([AKBARPUR, AYODHYA])
        self.assertIn("/route/v1/driving/82.540000,26.430000;82.199800,26.792200",
                      get.call_args.args[0])

    @routing()
    def test_a_swapped_pair_never_reaches_the_router(self):
        with mock.patch("requests.get") as get:
            with self.assertRaises(RoutingPointError):
                OSRMProvider(BASE).route([(82.54, 26.43), AYODHYA])
        get.assert_not_called()

    @routing()
    def test_a_bad_position_is_not_answered_by_a_ruler(self):
        with mock.patch("requests.get") as get:
            with self.assertRaises(RoutingPointError):
                RouteService().calculate([(82.54, 26.43), AYODHYA])
            with self.assertRaises(RoutingPointError):
                farm_distance.single((82.54, 26.43), AYODHYA)
        get.assert_not_called()

    @routing()
    def test_a_bad_farm_in_a_table_does_not_take_the_others_down(self):
        good, bad = (26.45, 82.55), (82.55, 26.45)
        with mock.patch("requests.get", return_value=reply(table_body([AKBARPUR], [good]))):
            answer = farm_distance.table([AKBARPUR], [bad, good, bad])
        self.assertEqual([[None, 7.0, None]], answer["distance_km"])
        self.assertEqual({"0", "2"}, set(answer["invalid_destinations"]))
        self.assertIn("wrong way round", answer["invalid_destinations"]["0"])
        self.assertEqual("road", answer["basis"])

    @routing()
    def test_a_bad_pickup_point_is_refused_for_the_whole_table(self):
        with self.assertRaises(RoutingPointError):
            farm_distance.table([(82.54, 26.43)], [AYODHYA])


class PublicServiceTests(TestCase):
    """The OSRM project's public demo server is only ever used when nothing else is set."""

    @routing(BASE_URL="", ALLOW_PUBLIC_SERVICE=False)
    def test_with_the_public_service_switched_off_and_no_address_nothing_is_sent(self):
        with mock.patch("requests.get") as get:
            result = RouteService().calculate([AKBARPUR, AYODHYA])
        get.assert_not_called()
        self.assertEqual("straight", result.basis)             # a labelled estimate, not the demo server
        self.assertIn("public routing service is switched off", result.note)

    @routing(ALLOW_PUBLIC_SERVICE=False)
    def test_a_failing_private_service_is_never_replaced_by_the_public_one(self):
        with mock.patch("requests.get", side_effect=requests.ConnectionError("x")) as get:
            result = RouteService().calculate([AKBARPUR, AYODHYA])
        self.assertEqual("straight", result.basis)
        self.assertTrue(all(c.args[0].startswith(BASE) for c in get.call_args_list))

    @routing(BASE_URL="http://127.0.0.1:5000", ALLOW_PUBLIC_SERVICE=False)
    def test_only_the_configured_private_address_is_called(self):
        with mock.patch("requests.get", return_value=reply(route_body([AKBARPUR, AYODHYA]))) as get:
            RouteService().calculate([AKBARPUR, AYODHYA])
        self.assertTrue(get.call_args.args[0].startswith("http://127.0.0.1:5000/route/v1/driving/"))


# --- snap distance -----------------------------------------------------------

class SnapTests(TestCase):
    @routing()
    def test_the_thresholds_default_to_50_150_and_1000_metres(self):
        got = {m: snap_status(m) for m in (0, 50, 51, 150, 151, 1000, 1001, None)}
        self.assertEqual({0: "ok", 50: "ok", 51: "warning", 150: "warning", 151: "review",
                          1000: "review", 1001: "rejected", None: "unknown"}, got)

    @routing(SNAP_WARN_M=10, SNAP_REVIEW_M=20, SNAP_REJECT_M=30)
    def test_the_thresholds_are_settings(self):
        self.assertEqual(["ok", "warning", "review", "rejected"],
                         [snap_status(m) for m in (10, 11, 21, 31)])

    @routing()
    def test_an_805_km_snap_is_refused_not_accepted(self):
        far = 805_000
        body = route_body([AKBARPUR, MUMBAI], snap=[0, far])
        with mock.patch("requests.get", return_value=reply(body)):
            with self.assertRaises(RoutingPointError) as caught:
                RouteService().calculate([AKBARPUR, MUMBAI])
        self.assertIn("805 km", str(caught.exception))
        self.assertIn("destination", str(caught.exception))
        self.assertEqual(0, RoutingCacheEntry.objects.count())      # nothing kept

    @routing()
    def test_it_is_refused_even_though_the_router_said_ok(self):
        body = route_body([AKBARPUR, MUMBAI], snap=[0, 400_000])
        self.assertEqual("Ok", body["code"])
        with mock.patch("requests.get", return_value=reply(body)):
            with self.assertRaises(RoutingPointError):
                OSRMProvider(BASE).route([AKBARPUR, MUMBAI])

    @routing()
    def test_a_small_snap_is_measured_from_the_returned_location(self):
        # The router's own "distance" field says 0; the location says 120 m. The
        # location, which is what was actually done to the point, is believed.
        body = route_body([AKBARPUR, AYODHYA], snap=[120, 0])
        body["waypoints"][0]["distance"] = 0
        with mock.patch("requests.get", return_value=reply(body)):
            result = OSRMProvider(BASE).route([AKBARPUR, AYODHYA])
        self.assertEqual("warning", result.snaps[0]["status"])
        self.assertAlmostEqual(120, result.snaps[0]["snap_m"], delta=2)
        self.assertEqual("ok", result.snaps[1]["status"])

    @routing()
    def test_finder_answer_carries_warnings_for_both_ends(self):
        body = route_body([AKBARPUR, AYODHYA], snap=[90, 400])
        with mock.patch("requests.get", return_value=reply(body)):
            answer = farm_distance.single(AKBARPUR, AYODHYA)
        snap = answer["snap"]
        self.assertEqual("review", snap["status"])
        self.assertEqual(2, len(snap["warnings"]))
        self.assertIn("pickup point", snap["warnings"][0])
        self.assertIn("not verified", snap["warnings"][1])
        self.assertEqual("road", answer["basis"])

    @routing()
    def test_a_clean_answer_has_no_warnings(self):
        with mock.patch("requests.get", return_value=reply(route_body([AKBARPUR, AYODHYA], 10))):
            answer = farm_distance.single(AKBARPUR, AYODHYA)
        self.assertEqual(("ok", []), (answer["snap"]["status"], answer["snap"]["warnings"]))

    @routing()
    def test_a_far_destination_in_a_table_reads_no_road(self):
        farms = [(26.45, 82.55), MUMBAI, (26.50, 82.60)]
        body = table_body([AKBARPUR], farms, snap_d=[10, 805_000, 300])
        with mock.patch("requests.get", return_value=reply(body)):
            answer = farm_distance.table([AKBARPUR], farms)
        self.assertEqual([[7.0, None, 7.0]], answer["distance_km"])
        self.assertEqual([[10, None, 10]], answer["minutes"])
        self.assertEqual(["ok", "rejected", "review"],
                         [s["status"] for s in answer["destination_snaps"]])

    @routing()
    def test_a_far_pickup_point_blanks_its_whole_row(self):
        farms = [(26.45, 82.55), (26.50, 82.60)]
        body = table_body([AKBARPUR, MUMBAI], farms, snap_o=[0, 805_000])
        with mock.patch("requests.get", return_value=reply(body)):
            answer = farm_distance.table([AKBARPUR, MUMBAI], farms)
        self.assertEqual([[7.0, 7.0], [None, None]], answer["distance_km"])

    @routing()
    def test_an_estimate_has_no_snaps_and_says_so(self):
        with mock.patch("requests.get", side_effect=requests.ConnectionError("x")):
            answer = farm_distance.single(AKBARPUR, AYODHYA)
        self.assertEqual(("straight", "unknown"), (answer["basis"], answer["snap"]["status"]))

    def test_notes_read_as_sentences(self):
        self.assertEqual("", snap_note({"snap_m": 10, "status": "ok"}, "X"))
        self.assertIn("a little off", snap_note({"snap_m": 80, "status": "warning"}, "X"))
        self.assertIn("not verified", snap_note({"snap_m": 300, "status": "review"}, "X"))
        self.assertIn("805 km", snap_note({"snap_m": 805000, "status": "rejected"}, "X"))

    def test_planner_warnings_name_the_stops(self):
        class Farm:
            farm_name = "Green Valley"
        snaps = [{"snap_m": 10, "status": "ok", "snapped": None},
                 {"snap_m": 400, "status": "review", "snapped": None}]
        warnings, review = _snap_warnings(snaps, [0, 1], False, ("Office", 26.4, 82.5),
                                          [Farm()], None)
        self.assertTrue(review)
        self.assertIn("Green Valley's recorded position", warnings[0])
        self.assertEqual(([], False), _snap_warnings([], [0, 1], False, ("Office", 26.4, 82.5),
                                                      [Farm()], None))

    @routing()
    def test_an_optimised_round_reports_snaps_in_the_order_asked(self):
        points = [AKBARPUR, AYODHYA, GORAKHPUR]
        # OSRM's trip answer lists waypoints in the order they were asked about.
        trip = {"code": "Ok", "waypoints": [
            dict(w, waypoint_index=i, trips_index=0)
            for w, i in zip(waypoints(points, [0, 300, 0]), [0, 2, 1])],
            "trips": [{"legs": [{"distance": 1000, "duration": 60}] * 3, "geometry": "z"}]}
        with mock.patch("requests.get", return_value=reply(trip)):
            result = OSRMProvider(BASE).trip(points)
        self.assertEqual([0, 2, 1], result.order)
        self.assertEqual("review", result.snaps[1]["status"])    # Ayodhya, as asked, second


# --- OSRM's error codes ------------------------------------------------------

class ErrorCodeTests(TestCase):
    def ask(self, response):
        with mock.patch("requests.get", return_value=response):
            return RouteService().calculate([AKBARPUR, AYODHYA])

    @routing()
    def test_no_segment_is_a_position_problem_and_not_estimated(self):
        body = {"code": "NoSegment", "message": "Could not find a matching segment"}
        with self.assertRaises(RoutingPointError) as caught:
            self.ask(reply(body, 400))
        self.assertIn("not near any road", str(caught.exception))

    @routing()
    def test_no_route_is_a_position_problem_and_not_estimated(self):
        with self.assertRaises(RoutingPointError) as caught:
            self.ask(reply({"code": "NoRoute", "message": "Impossible route"}, 200))
        self.assertIn("no road route", str(caught.exception))
        self.assertEqual(0, RoutingCacheEntry.objects.count())

    @routing()
    def test_invalid_value_is_a_position_problem(self):
        with self.assertRaises(RoutingPointError):
            self.ask(reply({"code": "InvalidValue", "message": "Invalid coordinate value."}, 400))

    @routing()
    def test_an_invalid_query_is_our_fault_and_falls_back_to_a_labelled_estimate(self):
        result = self.ask(reply({"code": "InvalidQuery", "message": "Query string malformed"}, 400))
        self.assertEqual("straight", result.basis)
        self.assertIn("did not understand", result.note)
        self.assertEqual(0, RoutingCacheEntry.objects.count())

    @routing(ALLOW_STRAIGHT_LINE_FALLBACK=False)
    def test_with_estimates_off_it_is_an_error(self):
        with self.assertRaises(RoutingError):
            self.ask(reply({"code": "InvalidQuery"}, 400))

    @routing()
    def test_too_big_is_a_service_error(self):
        result = self.ask(reply({"code": "TooBig", "message": "Too many table coordinates"}, 400))
        self.assertEqual("straight", result.basis)

    @routing()
    def test_unreadable_replies_become_labelled_estimates(self):
        for response in (unreadable(200), unreadable(400), reply([1, 2, 3]), reply({}),
                         reply({"code": "Ok"}), reply({"code": "Ok", "routes": []})):
            with self.subTest(response=response):
                result = self.ask(response)
                self.assertEqual("straight", result.basis)
                self.assertTrue(result.note)

    @routing()
    def test_the_providers_own_rate_limit_is_a_quota_error_for_a_minute(self):
        from broiler.services.routing_errors import RoutingQuotaError
        with mock.patch("requests.get", return_value=reply({}, 429)) as get:
            result = RouteService().calculate([AKBARPUR, AYODHYA])
            self.assertEqual("straight", result.basis)
            with self.assertRaises(RoutingQuotaError):
                RouteService(allow_fallback=False).calculate([AKBARPUR, GORAKHPUR])
        self.assertEqual(1, get.call_count)       # the second was not even sent

    @routing()
    def test_a_503_is_retried_once_then_estimated(self):
        with mock.patch("requests.get", return_value=reply({}, 503)) as get:
            result = RouteService().calculate([AKBARPUR, AYODHYA])
        self.assertEqual(2, get.call_count)
        self.assertEqual("straight", result.basis)

    @routing()
    def test_a_router_without_waypoints_is_not_trusted_blindly(self):
        # A real OSRM always sends them. Without, no snap can be checked, which is
        # logged and left visible as an empty snap list, never as an "ok".
        body = {"code": "Ok", "routes": [{"legs": [{"distance": 1000, "duration": 60}],
                                           "geometry": "z"}]}
        with mock.patch("requests.get", return_value=reply(body)):
            result = OSRMProvider(BASE).route([AKBARPUR, AYODHYA])
        self.assertEqual([], result.snaps)

    @routing()
    def test_an_unreachable_pair_is_far_not_free_in_an_ordering_matrix(self):
        body = {"code": "Ok", "distances": [[0, None], [5000, 0]], "durations": [[0, None],
                                                                            [600, 0]]}
        with mock.patch("requests.get", return_value=reply(body)):
            far = OSRMProvider(BASE).matrix([AKBARPUR, AYODHYA])
            time = OSRMProvider(BASE).matrix([AKBARPUR, AYODHYA], mode="time")
        self.assertEqual(UNREACHABLE, far[0][1])
        self.assertEqual(5.0, far[1][0])
        self.assertEqual(UNREACHABLE, time[0][1])

    def test_a_base_address_without_a_scheme_is_a_configuration_problem(self):
        self.assertTrue(config_problems({"PROVIDER": "osrm", "BASE_URL": "127.0.0.1:5000"}))
        self.assertEqual([], config_problems({"PROVIDER": "osrm",
                                              "BASE_URL": "http://127.0.0.1:5000"}))


# --- a stand-in OSRM on this machine ----------------------------------------

class StandIn:
    """A tiny OSRM-shaped server on 127.0.0.1 with a delay and a snap distance to order."""

    def __init__(self, delay=0.0, snap=0, status=200, fail_first=0, fail_status=404):
        outer = self
        self.delay, self.snap, self.status, self.requests = delay, snap, status, 0
        self.fail_first, self.fail_status = fail_first, fail_status   # the first few answers fail

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.requests += 1
                time.sleep(outer.delay)
                path = urlsplit(self.path).path
                coords = [tuple(float(v) for v in c.split(",")) for c in path.split("/")[4].split(";")]
                points = [(lat, lng) for lng, lat in coords]
                body = route_body(points, outer.snap)
                self.send_response(outer.fail_status if outer.requests <= outer.fail_first
                                   else outer.status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def dead_url():
    """An address nothing listens on."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{probe.getsockname()[1]}"


class OutageTests(TestCase):
    def setUp(self):
        self.servers = []

    def tearDown(self):
        for server in self.servers:
            server.stop()

    def standin(self, **kw):
        server = StandIn(**kw)
        self.servers.append(server)
        return server

    def test_a_working_service_answers_by_road(self):
        server = self.standin()
        with routing(BASE_URL=server.url):
            result = RouteService().calculate([AKBARPUR, AYODHYA])
        self.assertEqual(("road", 12.0), (result.basis, result.distance_km))

    def test_connection_refused_is_a_labelled_estimate_and_not_kept(self):
        with routing(BASE_URL=dead_url()):
            result = RouteService().calculate([AKBARPUR, AYODHYA])
        self.assertEqual("straight", result.basis)
        self.assertIn("could not be reached", result.note)
        self.assertFalse(self.kept_answers())

    def kept_answers(self):
        """Cached answers, not the breaker's note that the service was down."""
        return [e for e in RoutingCacheEntry.objects.all() if "calculated_at" in str(e.payload)]

    def test_connection_refused_without_estimates_is_service_unavailable(self):
        with routing(BASE_URL=dead_url(), ALLOW_STRAIGHT_LINE_FALLBACK=False):
            with self.assertRaises(RoutingUnavailableError):
                RouteService().calculate([AKBARPUR, AYODHYA])

    def test_one_404_from_the_service_is_retried_and_the_road_is_still_used(self):
        server = self.standin(fail_first=1, fail_status=404)
        with routing(BASE_URL=server.url, RETRIES=1, BACKOFF_SECONDS=0.01):
            result = RouteService().calculate([AKBARPUR, AYODHYA])
        self.assertEqual(("road", 2), (result.basis, server.requests))

    def test_a_service_that_keeps_answering_404_ends_as_a_labelled_estimate(self):
        server = self.standin(fail_first=99, fail_status=404)
        with routing(BASE_URL=server.url, RETRIES=1, BACKOFF_SECONDS=0.01, BREAKER_FAILURES=50):
            result = RouteService().calculate([AKBARPUR, AYODHYA])
        self.assertEqual(("straight", 2), (result.basis, server.requests))   # asked twice, not more
        self.assertIn("404", result.note)

    def test_a_slow_service_times_out_and_is_not_retried(self):
        server = self.standin(delay=2.0)
        started = time.monotonic()
        with routing(BASE_URL=server.url, TIMEOUT=0.4, RETRIES=1):
            result = RouteService().calculate([AKBARPUR, AYODHYA])
        self.assertLess(time.monotonic() - started, 1.9)       # one wait, not two
        self.assertEqual(("straight", 1), (result.basis, server.requests))
        self.assertIn("did not answer within 0.4 seconds", result.note)

    def test_the_breaker_opens_then_closes_when_the_service_comes_back(self):
        server = self.standin(delay=1.0)
        with routing(BASE_URL=server.url, TIMEOUT=0.2, BREAKER_FAILURES=3, BREAKER_SECONDS=1):
            for n in range(3):
                RouteService().calculate([AKBARPUR, (26.5 + n / 100, 82.6)])
            sent = server.requests
            opened = RouteService().calculate([AKBARPUR, (26.9, 82.9)])
            self.assertEqual(sent, server.requests)       # nothing was sent: the breaker is open
            self.assertEqual("straight", opened.basis)
            self.assertIn("not answering", opened.note.lower())
            server.delay = 0.0
            time.sleep(1.2)
            healed = RouteService().calculate([AKBARPUR, (26.9, 82.9)])
        self.assertEqual("road", healed.basis)

    def test_a_service_that_comes_back_after_a_restart_is_used_again(self):
        old = self.standin()
        url = old.url
        with routing(BASE_URL=url, BREAKER_FAILURES=50):
            self.assertEqual("road", RouteService().calculate([AKBARPUR, AYODHYA]).basis)
            old.stop()
            self.assertEqual("straight",
                             RouteService().calculate([AKBARPUR, GORAKHPUR]).basis)
            # the same address answers again
            port = int(url.rsplit(":", 1)[1])
            for _ in range(20):
                try:
                    revived = StandIn.__new__(StandIn)
                    class H(BaseHTTPRequestHandler):
                        def log_message(self, *a):
                            pass

                        def do_GET(self):
                            path = urlsplit(self.path).path
                            coords = [tuple(float(v) for v in c.split(","))
                                      for c in path.split("/")[4].split(";")]
                            body = route_body([(lat, lng) for lng, lat in coords])
                            self.send_response(200)
                            self.end_headers()
                            self.wfile.write(json.dumps(body).encode())
                    revived.server = ThreadingHTTPServer(("127.0.0.1", port), H)
                    break
                except OSError:
                    time.sleep(0.2)
            revived.server.daemon_threads = True
            threading.Thread(target=revived.server.serve_forever, daemon=True).start()
            self.servers.append(revived)
            self.assertEqual("road", RouteService().calculate([AKBARPUR, BAHRAICH]).basis)

    def test_an_identical_question_is_answered_from_the_cache(self):
        server = self.standin()
        with routing(BASE_URL=server.url):
            first = RouteService().calculate([AKBARPUR, AYODHYA])
            second = RouteService().calculate([AKBARPUR, AYODHYA])
        self.assertEqual(1, server.requests)
        self.assertEqual(first.calculated_at, second.calculated_at)

    def test_a_far_snap_is_never_cached(self):
        server = self.standin(snap=900_000)
        with routing(BASE_URL=server.url):
            for _ in range(2):
                with self.assertRaises(RoutingPointError):
                    RouteService().calculate([AKBARPUR, AYODHYA])
        self.assertEqual(2, server.requests)


class LimitAndViewTests(FarmBase):
    """The Finder's endpoints with the routing service behind them."""

    def test_once_the_days_limit_is_used_up_answers_are_labelled_estimates(self):
        server = StandIn()
        self.addCleanup(server.stop)
        self.admin()
        with routing(BASE_URL=server.url, DAILY_LIMIT=2):
            answers = []
            for lat in (26.40, 26.41, 26.42):
                body = {"origin": {"latitude": lat, "longitude": 82.52}, "farm_id": self.near.id}
                response = self.post("farm_distance_calculate", body)
                self.assertEqual(200, response.status_code)
                answers.append(response.json())
        self.assertEqual(["road", "road", "straight"], [a["basis"] for a in answers])
        self.assertIn("allowance", answers[2]["estimate_reason"])
        self.assertEqual(2, server.requests)               # the third never reached the service

    def test_without_estimates_the_limit_is_a_429(self):
        server = StandIn()
        self.addCleanup(server.stop)
        self.admin()
        with routing(BASE_URL=server.url, DAILY_LIMIT=1, ALLOW_STRAIGHT_LINE_FALLBACK=False):
            codes = [self.post("farm_distance_calculate", {
                "origin": {"latitude": lat, "longitude": 82.52},
                "farm_id": self.near.id}).status_code for lat in (26.40, 26.41)]
        self.assertEqual([200, 429], codes)

    def test_the_finder_shows_a_swapped_pickup_point_as_a_422_sentence(self):
        self.admin()
        with routing():
            response = self.post("farm_distance_calculate", {
                "origin": {"latitude": 82.52, "longitude": 26.43}, "farm_id": self.near.id})
        self.assertEqual(422, response.status_code)
        self.assertIn("wrong way round", response.json()["error"])

    def test_compare_marks_the_farms_whose_position_needs_correcting(self):
        self.admin()
        farms = [(26.44, 82.53), (26.60, 82.90)]
        body = table_body([(26.43, 82.52)], farms, snap_d=[10, 600])
        with routing(), mock.patch("requests.get", return_value=reply(body)):
            data = self.post("farm_distance_compare", {
                "origin": {"latitude": 26.43, "longitude": 82.52},
                "farm_ids": [self.near.id, self.far.id]}).json()
        by_name = {r["name"]: r for r in data["rows"]}
        self.assertEqual(("ok", False), (by_name["Near"]["snap_status"],
                                         by_name["Near"]["needs_correction"]))
        self.assertEqual(("review", True), (by_name["Far"]["snap_status"],
                                            by_name["Far"]["needs_correction"]))
        self.assertIn("Far's recorded position", by_name["Far"]["snap_note"])
        self.assertEqual(1, data["needs_correction"])

    def test_compare_reports_a_farm_with_an_impossible_pin_without_failing(self):
        self.admin()
        type(self.far).objects.filter(pk=self.far.pk).update(
            farm_latitude=82.9, farm_longitude=26.6)                          # swapped
        body = table_body([(26.43, 82.52)], [(26.44, 82.53)], snap_d=[10])
        with routing(), mock.patch("requests.get", return_value=reply(body)):
            data = self.post("farm_distance_compare", {
                "origin": {"latitude": 26.43, "longitude": 82.52},
                "farm_ids": [self.near.id, self.far.id]}).json()
        by_name = {r["name"]: r for r in data["rows"]}
        self.assertEqual(7.0, by_name["Near"]["distance_km"])
        self.assertIsNone(by_name["Far"]["distance_km"])
        self.assertEqual(("invalid", True), (by_name["Far"]["snap_status"],
                                             by_name["Far"]["needs_correction"]))
        self.assertIn("wrong way round", by_name["Far"]["snap_note"])


# --- the real OSRM (opt in) --------------------------------------------------

LIVE = os.environ.get("OSRM_LIVE_URL", "")


@skipUnless(LIVE, "set OSRM_LIVE_URL (e.g. http://127.0.0.1:5000) to run against a real OSRM")
class LiveOSRMTests(TestCase):
    """Technical integration checks on the Uttar Pradesh graph.

    The figures are sanity ranges, not accuracy claims: the real roads were not
    measured. Accuracy needs the 20 measured farm-gate trips.
    """

    def setUp(self):
        self.ctx = routing(BASE_URL=LIVE)
        self.ctx.enable()
        self.addCleanup(self.ctx.disable)

    def road(self, a, b):
        result = RouteService().calculate([a, b])
        self.assertEqual("road", result.basis, result.note)
        return result

    def test_01_akbarpur_to_ayodhya(self):
        result = self.road(AKBARPUR, AYODHYA)
        self.assertTrue(50 <= result.distance_km <= 65, result.distance_km)
        self.assertTrue(30 <= result.minutes <= 70, result.minutes)
        self.assertGreater(result.distance_km, haversine_km(AKBARPUR, AYODHYA))
        self.assertEqual(2, len(result.snaps))

    def test_02_akbarpur_to_gorakhpur(self):
        result = self.road(AKBARPUR, GORAKHPUR)
        self.assertTrue(115 <= result.distance_km <= 145, result.distance_km)

    def test_03_akbarpur_to_bahraich(self):
        result = self.road(AKBARPUR, BAHRAICH)
        straight = haversine_km(AKBARPUR, BAHRAICH)
        self.assertTrue(straight < result.distance_km < straight * 1.8, result.distance_km)

    def test_04_many_destinations_in_one_table(self):
        answer = farm_distance.table([AKBARPUR], [AYODHYA, GORAKHPUR, BAHRAICH, VARANASI,
                                                  FARM_GATE])
        self.assertEqual("road", answer["basis"])
        row = answer["distance_km"][0]
        self.assertEqual(5, len(row))
        self.assertTrue(all(v and v > 0 for v in row), row)
        self.assertEqual(5, len(answer["destination_snaps"]))
        self.assertEqual(5, len(answer["minutes"][0]))

    def test_05_invalid_coordinates(self):
        for bad in [(95, 82.5), (26.4, 200), (0, 0)]:
            with self.subTest(bad=bad), self.assertRaises(RoutingPointError):
                RouteService().calculate([AKBARPUR, bad])

    def test_06_swapped_coordinates(self):
        with self.assertRaises(RoutingPointError) as caught:
            RouteService().calculate([(82.54, 26.43), AYODHYA])
        self.assertIn("wrong way round", str(caught.exception))

    def test_07_mumbai_is_not_accepted(self):
        # OSRM itself says Ok for this, snapped hundreds of kilometres away.
        raw = requests.get(f"{LIVE}/route/v1/driving/82.54,26.43;72.8777,19.076"
                           "?overview=false", timeout=20).json()
        self.assertEqual("Ok", raw["code"])
        self.assertGreater(raw["waypoints"][1]["distance"], 100_000)
        with self.assertRaises(RoutingPointError) as caught:
            RouteService().calculate([AKBARPUR, MUMBAI])
        self.assertIn("km from the nearest road", str(caught.exception))

    def test_08_excessive_snapping_in_a_table_reads_no_road(self):
        answer = farm_distance.table([AKBARPUR], [AYODHYA, JAIPUR])
        self.assertIsNotNone(answer["distance_km"][0][0])
        self.assertIsNone(answer["distance_km"][0][1])
        self.assertEqual("rejected", answer["destination_snaps"][1]["status"])

    def test_09_no_segment_is_a_position_problem(self):
        provider = OSRMProvider(LIVE)
        with self.assertRaises(RoutingPointError):
            provider._get(f"{LIVE}/route/v1/driving/82.54,26.43;82.1998,26.7922",
                          {"radiuses": "1;1"})

    def test_10_no_route_is_a_position_problem_when_the_map_has_one(self):
        # Needs two positions the map cannot connect. Try a few real candidates and
        # skip, saying so, if the extract connects them all.
        from unittest import SkipTest
        candidates = [((26.7606, 83.3732), (27.30, 87.55)), (AKBARPUR, (27.70, 85.32)),
                      (AKBARPUR, (27.10, 88.26))]
        for a, b in candidates:
            try:
                RouteService().calculate([a, b])
            except RoutingPointError as exc:
                if "no road route" in str(exc):
                    return
            except RoutingError:
                pass
        raise SkipTest("every candidate pair was connected or refused for another reason")

    def test_11_snap_information_is_present_in_every_real_answer(self):
        result = self.road(AKBARPUR, FARM_GATE)
        self.assertEqual(2, len(result.snaps))
        for snap in result.snaps:
            self.assertIsNotNone(snap["snap_m"])
            self.assertIsNotNone(snap["snapped"])

    def test_12_a_repeat_is_a_cache_hit(self):
        with mock.patch("requests.get", wraps=requests.get) as get:
            first = RouteService().calculate([AKBARPUR, AYODHYA])
            second = RouteService().calculate([AKBARPUR, AYODHYA])
        self.assertEqual(1, get.call_count)
        self.assertEqual(first.calculated_at, second.calculated_at)

    def test_13_the_day_limit_is_enforced_against_the_real_service(self):
        with routing(BASE_URL=LIVE, DAILY_LIMIT=2, USER_MAX_SHARE_PERCENT=100):
            RouteService().calculate([AKBARPUR, (26.5, 82.6)])
            RouteService().calculate([AKBARPUR, (26.6, 82.7)])
            over = RouteService().calculate([AKBARPUR, (26.7, 82.8)])
            self.assertEqual("straight", over.basis)          # a labelled estimate, no request sent
            self.assertIn("allowance", over.note)
            with self.assertRaises(RoutingLimitError):
                RouteService(allow_fallback=False).calculate([AKBARPUR, (26.8, 82.9)])

    def test_14_a_matrix_for_ordering_has_real_distances(self):
        matrix = OSRMProvider(LIVE).matrix([AKBARPUR, AYODHYA, GORAKHPUR])
        self.assertEqual(3, len(matrix))
        self.assertTrue(all(matrix[i][j] > 0 for i in range(3) for j in range(3) if i != j))

    def test_15_osrms_own_trip_orders_a_round_and_is_called_a_heuristic(self):
        result = OSRMProvider(LIVE).trip([AKBARPUR, GORAKHPUR, AYODHYA, BAHRAICH])
        self.assertEqual(sorted(result.order), [0, 1, 2, 3])
        self.assertEqual(0, result.order[0])
        self.assertIn("heuristic", OSRMProvider.trip.__doc__)


CONTROL = os.environ.get("OSRM_SCRIPTS", "")


@skipUnless(LIVE and CONTROL, "set OSRM_LIVE_URL and OSRM_SCRIPTS (the folder with start.ps1)")
class LiveOutageTests(TestCase):
    """Stop and restart the real service: the ERP must degrade, then recover by itself."""

    def script(self, name):
        # Output is not captured: the service this starts inherits the pipes and would
        # keep subprocess.run waiting until it exits.
        return subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
             os.path.join(CONTROL, name)], stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=180)

    def test_stopped_then_restarted(self):
        with routing(BASE_URL=LIVE, BREAKER_FAILURES=2, BREAKER_SECONDS=2, RETRIES=0):
            self.assertEqual("road", RouteService().calculate([AKBARPUR, AYODHYA]).basis)
            self.script("stop.ps1")
            try:
                down = RouteService().calculate([AKBARPUR, GORAKHPUR])
                self.assertEqual("straight", down.basis)
                self.assertIn("could not be reached", down.note)
            finally:
                started = self.script("start.ps1")
            self.assertEqual(0, started.returncode)
            time.sleep(3)               # the breaker's 2 seconds
            deadline = time.time() + 60
            while True:
                again = RouteService().calculate([AKBARPUR, BAHRAICH])
                if again.basis == "road" or time.time() > deadline:
                    break
                time.sleep(2)
            self.assertEqual("road", again.basis)
