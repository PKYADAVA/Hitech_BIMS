"""The routing provider layer: keys, limits, fallback and caching.

Every request is patched out: nothing here reaches a routing service.
"""
from unittest import mock

import requests
from django.conf import settings
from django.test import TestCase, override_settings

from broiler.checks import public_routing_service
from broiler.models import RoutingUsage
from broiler.services import routing_control as control
from broiler.services.routing import (BaseProvider, GoogleProvider, Leg, OSRMProvider,
                                      RouteResult, RouteService, RoutingError,
                                      RoutingQuotaError, get_provider)

KEY = "SECRET-KEY-123"
POINTS = [(26.40, 82.50), (26.45, 82.55)]


def spend(provider, units=1):
    """Take units for a call as the routing code does, charged to nobody in particular."""
    with control.acting_as(None):
        return control.reserve(provider, units)


def routing(**values):
    # A paid provider is never run without a day's limit, so these tests set one.
    base = dict(settings.ROUTING, PROVIDER="google", API_KEY=KEY, BASE_URL="", DAILY_LIMIT=1000,
                ALLOW_PUBLIC_SERVICE=True, ALLOW_STRAIGHT_LINE_FALLBACK=True, MAX_WAYPOINTS=25)
    return override_settings(ROUTING=dict(base, **values))


def reply(status=200, body=None):
    answer = mock.Mock(status_code=status, content=b"x")
    answer.json.return_value = body or {}
    return answer


class Roads(BaseProvider):
    name = "google"

    def __init__(self):
        self.calls = 0

    def route(self, points, mode="distance"):
        self.calls += 1
        return RouteResult(legs=[Leg(1.0, 2) for _ in points[1:]],
                           order=list(range(len(points))), provider=self.name, basis="road")


class Base(TestCase):
    """The cache and the counters are database tables, so the test's own rollback clears them."""


class KeyTests(Base):
    @routing()
    def test_the_key_reaches_neither_the_message_nor_the_log(self):
        leak = requests.ConnectionError(f"GET https://maps.example/directions?key={KEY}")
        with mock.patch("requests.get", side_effect=leak):
            with self.assertRaises(RoutingError) as raised:
                GoogleProvider(api_key=KEY).route(POINTS)
            self.assertNotIn(KEY, str(raised.exception))
            # Nothing of the failed request is chained on, so the key cannot ride along.
            self.assertTrue(raised.exception.__suppress_context__ or raised.exception.__context__ is None)
            self.assertIsNone(raised.exception.__cause__)
            with self.assertLogs("broiler.services.routing", "WARNING") as logs:
                result = RouteService().calculate(POINTS)
        self.assertEqual("straight", result.basis)
        self.assertNotIn(KEY, "\n".join(logs.output))

    @routing(API_KEY="")
    def test_a_paid_provider_without_a_key_is_not_called(self):
        with mock.patch("requests.get") as get:
            with self.assertRaises(RoutingError):
                get_provider()
        get.assert_not_called()


class LimitTests(Base):
    @routing(DAILY_LIMIT=2)
    def test_the_daily_allowance_stops_further_calls(self):
        spend("google")
        spend("google")
        with self.assertRaises(RoutingQuotaError):
            spend("google")
        self.assertEqual(2, RoutingUsage.objects.get().units)

    @routing(DAILY_LIMIT=3)
    def test_a_table_is_charged_by_the_cell_before_it_is_asked_for(self):
        with mock.patch("requests.get") as get, control.acting_as(None):
            with self.assertRaises(RoutingQuotaError):
                GoogleProvider(api_key=KEY).table(POINTS, POINTS)
        get.assert_not_called()

    @routing()
    def test_too_many_requests_is_left_alone_for_a_while(self):
        provider = GoogleProvider(api_key=KEY)
        with mock.patch("requests.get", return_value=reply(429)) as get, control.acting_as(None):
            for _ in range(2):
                with self.assertRaises(RoutingQuotaError):
                    provider.route(POINTS)
        self.assertEqual(1, get.call_count)

    @routing()
    def test_googles_own_over_limit_answer_is_a_quota_error(self):
        with mock.patch("requests.get",
                        return_value=reply(body={"status": "OVER_QUERY_LIMIT"})):
            with self.assertRaises(RoutingQuotaError):
                GoogleProvider(api_key=KEY).route(POINTS)

    @routing()
    def test_a_timeout_is_set_and_reported(self):
        with mock.patch("requests.get", side_effect=requests.Timeout()) as get:
            with self.assertRaises(RoutingError):
                OSRMProvider(timeout=7).route(POINTS)
        # (connect, read): the connection is given 4 seconds, the answer 7.
        self.assertEqual((4, 7), get.call_args.kwargs["timeout"])
        # A provider that used its whole wait is not asked again straight away.
        self.assertEqual(1, get.call_count)


class PublicServiceTests(Base):
    @routing(PROVIDER="osrm", API_KEY="", ALLOW_PUBLIC_SERVICE=False)
    def test_the_public_server_can_be_switched_off(self):
        with self.assertRaises(RoutingError):
            get_provider()

    @routing(PROVIDER="osrm", API_KEY="", ALLOW_PUBLIC_SERVICE=False)
    def test_the_message_people_read_names_no_setting(self):
        # It reaches the Finder on the website and the phone, where nobody can act on a setting name.
        with self.assertRaises(RoutingError) as caught:
            get_provider()
        text = str(caught.exception)
        self.assertIn("public routing service is switched off", text)
        self.assertIn("administrator", text)
        self.assertNotIn("ROUTING_", text)

    @routing(PROVIDER="osrm", BASE_URL="http://osrm.internal:5000", ALLOW_PUBLIC_SERVICE=False)
    def test_your_own_server_is_allowed(self):
        self.assertEqual("osrm", get_provider().name)

    def test_the_deployment_check_names_the_public_server(self):
        with routing(PROVIDER="osrm"):
            self.assertEqual(["broiler.W001"], [w.id for w in public_routing_service(None)])
        with routing():
            self.assertEqual([], public_routing_service(None))


class CacheTests(Base):
    @routing()
    def test_a_road_answer_is_reused_and_keeps_its_time(self):
        roads = Roads()
        first = RouteService(provider=roads).calculate(POINTS)
        second = RouteService(provider=roads).calculate(POINTS)
        self.assertEqual(1, roads.calls)
        self.assertEqual(first.calculated_at, second.calculated_at)
        self.assertEqual("none", second.traffic)

    @routing()
    def test_an_estimate_is_not_cached(self):
        broken = Roads()
        broken.route = mock.Mock(side_effect=RoutingError("down"))
        self.assertEqual("straight", RouteService(provider=broken).calculate(POINTS).basis)
        self.assertEqual("road", RouteService(provider=Roads()).calculate(POINTS).basis)

    @routing(ALLOW_STRAIGHT_LINE_FALLBACK=False)
    def test_without_the_fallback_the_failure_is_shown(self):
        broken = Roads()
        broken.route = mock.Mock(side_effect=KeyError("rows"))
        with self.assertRaises(RoutingError):
            RouteService(provider=broken).calculate(POINTS)

    @routing(MAX_WAYPOINTS=3)
    def test_the_drive_back_is_not_counted_as_a_stop(self):
        points = [(26.40, 82.50), (26.41, 82.51), (26.42, 82.52)]
        RouteService(provider=Roads()).calculate(points + points[:1])
        with self.assertRaises(RoutingError):
            RouteService(provider=Roads()).calculate(points + [(26.43, 82.53)])


class MatrixTests(Base):
    @routing()
    def test_a_large_square_is_asked_for_within_googles_limits(self):
        points = [(26 + i / 100, 82) for i in range(30)]
        asked = []

        def table(origins, destinations):
            asked.append((len(origins), len(destinations)))
            km = [[round(abs(o[0] - d[0]) * 100, 2) for d in destinations] for o in origins]
            return km, km

        provider = GoogleProvider(api_key=KEY)
        with mock.patch.object(provider, "table", side_effect=table):
            matrix = provider.matrix(points)
        self.assertEqual((30, 30), (len(matrix), len(matrix[0])))
        self.assertEqual([29.0, 0.0], [matrix[0][29], matrix[29][29]])
        self.assertTrue(all(o <= 25 and d <= 25 and o * d <= 100 for o, d in asked), asked)
