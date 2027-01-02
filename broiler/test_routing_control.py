"""Shared limits, timeouts, cache and call isolation for road routing.

Nothing here reaches a routing service: every request is a mock, and no paid
provider is ever called. The counters and the cache are database tables, so the
tests that need two workers use real threads, each with its own connection.
"""
import threading
import time
from datetime import datetime
from unittest import mock
from zoneinfo import ZoneInfo

import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from broiler.checks import routing_configuration
from broiler.models import RoutingCacheEntry, RoutingUsage, RoutingUserUsage
from broiler.services import farm_distance, geocoding
from broiler.services import routing_control as control
from broiler.services.routing import (BaseProvider, GoogleProvider, Leg, OpenRouteServiceProvider,
                                      OSRMProvider, RouteResult, RouteService, config_problems,
                                      get_provider, is_paid)
from broiler.services.routing_errors import (RoutingBusyError, RoutingConfigError,
                                             RoutingError, RoutingLimitError,
                                             RoutingQuotaError, RoutingUnavailableError)

User = get_user_model()
POINTS = [(26.40, 82.50), (26.45, 82.55)]
OSRM_ROUTE = {"code": "Ok", "routes": [{"legs": [{"distance": 12000, "duration": 900}],
                                         "geometry": "abc"}]}


def routing(**values):
    """Settings for a test. A paid provider is given a limit unless the test says not to."""
    base = dict(settings.ROUTING, PROVIDER="osrm", API_KEY="", BASE_URL="http://osrm.test:5000",
                DAILY_LIMIT=0, PROVIDER_LIMITS={}, ALLOW_PUBLIC_SERVICE=True,
                ALLOW_STRAIGHT_LINE_FALLBACK=True, MAX_WAYPOINTS=25, TIMEOUT=8, RETRIES=1,
                BACKOFF_SECONDS=0, GATE_WAIT_SECONDS=0.3, MAX_CONCURRENT=1,
                USER_REQUESTS_PER_MINUTE=40, USER_MINUTE_UNITS=600, USER_DAILY_UNITS=5000,
                USER_MAX_SHARE_PERCENT=25, BREAKER_FAILURES=3, BREAKER_SECONDS=30,
                CACHE_SECONDS=3600, REQUEST_BUDGET_SECONDS=20)
    return override_settings(ROUTING=dict(base, **values))


def answer(status=200, body=None):
    made = mock.Mock(status_code=status, content=b"x")
    made.json.return_value = body if body is not None else OSRM_ROUTE
    return made


def person(name="clerk"):
    return User.objects.create_user(name, f"{name}@x.com", "Str0ngPass!")


class Road(BaseProvider):
    """A provider that answers by road and counts how often it was really asked."""

    name = "osrm"

    def __init__(self, pause=0.0, traffic="none"):
        self.calls, self.pause, self.traffic = 0, pause, traffic
        self.active = self.peak = 0
        self.lock = threading.Lock()

    def route(self, points, mode="distance"):
        with self.lock:
            self.calls += 1
            self.active += 1
            self.peak = max(self.peak, self.active)
        time.sleep(self.pause)
        with self.lock:
            self.active -= 1
        return RouteResult(legs=[Leg(1.0, 2) for _ in points[1:]],
                           order=list(range(len(points))), provider=self.name, basis="road",
                           traffic=self.traffic)


# --- who may take how much -----------------------------------------------------

class UserLimitTests(TestCase):
    def setUp(self):
        self.ann, self.bob = person("ann"), person("bob")

    @routing(USER_MINUTE_UNITS=10, DAILY_LIMIT=0)
    def test_one_login_cannot_use_more_than_its_minute(self):
        with control.acting_as(self.ann):
            control.reserve("osrm", 6)
            with self.assertRaises(RoutingLimitError) as caught:
                control.reserve("osrm", 5)
        self.assertIn("last minute", str(caught.exception))
        self.assertEqual(6, RoutingUsage.objects.get().units, "a refused ask is not charged")
        with control.acting_as(self.bob):  # somebody else is not affected
            control.reserve("osrm", 10)

    @routing(DAILY_LIMIT=100, USER_DAILY_UNITS=1000, USER_MAX_SHARE_PERCENT=25,
             USER_MINUTE_UNITS=1000, API_KEY="k", PROVIDER="google", BASE_URL="")
    def test_one_login_can_never_take_the_whole_days_allowance(self):
        self.assertEqual(25, control.user_daily_limit("google"))
        with control.acting_as(self.ann):
            control.reserve("google", 25)
            with self.assertRaises(RoutingLimitError) as caught:
                control.reserve("google", 1)
        self.assertIn("Your own routing allowance", str(caught.exception))
        with control.acting_as(self.bob):
            control.reserve("google", 25)  # the day still has room for others
        self.assertEqual(50, RoutingUsage.objects.get().units)

    @routing(DAILY_LIMIT=10, USER_DAILY_UNITS=0, USER_MAX_SHARE_PERCENT=100,
             USER_MINUTE_UNITS=0, PROVIDER="google", API_KEY="k", BASE_URL="")
    def test_the_days_limit_for_everyone_is_separate_from_each_logins(self):
        with control.acting_as(self.ann):
            control.reserve("google", 10)
        with control.acting_as(self.bob), self.assertRaises(RoutingLimitError) as caught:
            control.reserve("google", 1)
        self.assertIn("for everyone", str(caught.exception))
        self.assertEqual(1, RoutingUsage.objects.get().denied)

    @routing(PROVIDER_LIMITS={"google": 3}, DAILY_LIMIT=1000, API_KEY="k", BASE_URL="",
             USER_MAX_SHARE_PERCENT=100)
    def test_a_provider_can_have_a_limit_of_its_own(self):
        self.assertEqual((3, 1000), (control.daily_limit("google"), control.daily_limit("osrm")))
        with control.acting_as(None):
            control.reserve("google", 3)
            with self.assertRaises(RoutingQuotaError):
                control.reserve("google", 1)
            control.reserve("osrm", 500)

    @routing(USER_REQUESTS_PER_MINUTE=3)
    def test_requests_are_counted_per_login_even_when_nothing_is_asked_of_a_provider(self):
        for _ in range(3):
            control.throttle_request(self.ann)
        with self.assertRaises(RoutingLimitError):
            control.throttle_request(self.ann)
        control.throttle_request(self.bob)
        row = RoutingUserUsage.objects.get(user=self.ann, window="minute")
        self.assertEqual((3, 1), (row.requests, row.denied))

    @routing(USER_REQUESTS_PER_MINUTE=1)
    def test_a_new_minute_starts_a_new_count(self):
        start = datetime(2026, 12, 22, 10, 0, 30, tzinfo=ZoneInfo("Asia/Kolkata"))
        with mock.patch("django.utils.timezone.now", return_value=start):
            control.throttle_request(self.ann)
            with self.assertRaises(RoutingLimitError):
                control.throttle_request(self.ann)
        later = start.replace(minute=1)
        with mock.patch("django.utils.timezone.now", return_value=later):
            control.throttle_request(self.ann)


class DayBoundaryTests(TestCase):
    @routing(DAILY_LIMIT=2)
    def test_the_allowance_starts_again_at_local_midnight(self):
        india = ZoneInfo("Asia/Kolkata")
        evening = datetime(2026, 12, 22, 23, 59, 30, tzinfo=india)
        morning = datetime(2026, 12, 23, 0, 0, 30, tzinfo=india)
        with control.acting_as(None):
            with mock.patch("django.utils.timezone.now", return_value=evening):
                control.reserve("osrm", 2)
                with self.assertRaises(RoutingQuotaError) as caught:
                    control.reserve("osrm", 1)
            self.assertIn("starts again at 12:00 am", str(caught.exception))
            with mock.patch("django.utils.timezone.now", return_value=morning):
                control.reserve("osrm", 2)
        self.assertEqual([2, 2], list(RoutingUsage.objects.order_by("day")
                                      .values_list("units", flat=True)))

    def test_a_day_is_the_servers_local_day_not_utc(self):
        # 20:00 UTC on the 22nd is 01:30 on the 23rd in India.
        now = datetime(2026, 12, 22, 20, 0, tzinfo=ZoneInfo("UTC"))
        start = control.day_start(now)
        self.assertEqual((2026, 12, 23, 0, 0), (start.year, start.month, start.day,
                                                 start.hour, start.minute))
        self.assertEqual("Asia/Kolkata", str(start.tzinfo))


class RefundTests(TestCase):
    def setUp(self):
        self.ann = person("ann")

    def ask(self, **kw):
        with control.acting_as(self.ann):
            return OSRMProvider(base_url="http://osrm.test:5000").route(POINTS, **kw)

    @routing()
    def test_a_call_that_never_got_an_answer_is_handed_back(self):
        with mock.patch("requests.get", side_effect=requests.ConnectionError("x")):
            with self.assertRaises(RoutingError):
                self.ask()
        usage = RoutingUsage.objects.get()
        self.assertEqual((0, 1), (usage.units, usage.calls))
        self.assertEqual(1, usage.refunded_units)
        self.assertEqual(0, RoutingUserUsage.objects.get(window="day").units)
        self.assertEqual(0, RoutingUserUsage.objects.get(window="minute").units)

    @routing()
    def test_a_good_answer_keeps_its_units(self):
        with mock.patch("requests.get", return_value=answer()):
            self.ask()
        self.assertEqual(1, RoutingUsage.objects.get().units)
        self.assertEqual(1, RoutingUserUsage.objects.get(window="day").units)

    @routing()
    def test_a_refusal_by_the_provider_keeps_its_units(self):
        with mock.patch("requests.get", return_value=answer(400, {"code": "NoRoute"})):
            with self.assertRaises(RoutingError):
                self.ask()
        self.assertEqual(1, RoutingUsage.objects.get().units)

    @routing(DAILY_LIMIT=1)
    def test_a_refund_frees_the_allowance_for_the_next_ask(self):
        with mock.patch("requests.get", side_effect=requests.ConnectionError("x")):
            with self.assertRaises(RoutingError):
                self.ask()
        with mock.patch("requests.get", return_value=answer()):
            self.ask()  # the failed one did not use the day's only unit


# --- timeouts and retries ----------------------------------------------------------

class TimeoutTests(TestCase):
    def test_the_default_wait_for_an_answer_is_eight_seconds(self):
        self.assertEqual(8, control.DEFAULTS["TIMEOUT"])
        self.assertEqual(8, settings.ROUTING["TIMEOUT"])
        self.assertEqual(8, settings.GEOCODING["TIMEOUT"])
        self.assertEqual(8, OSRMProvider().timeout)

    @routing(TIMEOUT=8)
    def test_connecting_and_answering_have_their_own_limits(self):
        with mock.patch("requests.get", return_value=answer()) as get:
            OSRMProvider().route(POINTS)
        self.assertEqual((4, 8), get.call_args.kwargs["timeout"])

    @routing()
    def test_a_dropped_connection_is_tried_once_more(self):
        with mock.patch("requests.get", side_effect=[requests.ConnectionError("x"),
                                                      answer()]) as get:
            result = OSRMProvider().route(POINTS)
        self.assertEqual(2, get.call_count)
        self.assertEqual(12.0, result.distance_km)
        self.assertEqual(1, RoutingUsage.objects.get().units, "a retry is not charged again")

    @routing(RETRIES=2, BACKOFF_SECONDS=0.4)
    def test_retries_wait_longer_each_time(self):
        pauses = []
        with mock.patch("requests.get", side_effect=requests.ConnectionError("x")), \
                mock.patch("time.sleep", side_effect=pauses.append), \
                mock.patch("random.random", return_value=1.0):
            with self.assertRaises(RoutingError):
                OSRMProvider().route(POINTS)
        self.assertEqual([0.4, 0.8], pauses)

    @routing()
    def test_a_gateway_error_is_tried_once_more_and_then_reported(self):
        with mock.patch("requests.get", return_value=answer(503)) as get:
            with self.assertRaises(RoutingUnavailableError):
                OSRMProvider().route(POINTS)
        self.assertEqual(2, get.call_count)

    @routing()
    def test_an_answer_that_was_too_slow_is_not_asked_for_again(self):
        with mock.patch("requests.get", side_effect=requests.ReadTimeout()) as get:
            with self.assertRaises(RoutingUnavailableError) as caught:
                OSRMProvider().route(POINTS)
        self.assertEqual(1, get.call_count)
        self.assertIn("8 seconds", str(caught.exception))

    @routing()
    def test_quota_and_validation_answers_are_never_retried(self):
        # (A 404 is retried once on purpose: see the routing server tests in
        # test_osrm_integration. It is a server not ready, never a bad question.)
        for status in (429, 400, 403):
            with self.subTest(status=status):
                RoutingCacheEntry.objects.all().delete()  # a 429 cools the provider down
                with mock.patch("requests.get", return_value=answer(status, {"code": "x"})) as get:
                    with self.assertRaises(RoutingError):
                        OSRMProvider().route(POINTS)
                self.assertEqual(1, get.call_count)

    @routing(RETRIES=0)
    def test_retries_can_be_switched_off(self):
        with mock.patch("requests.get", side_effect=requests.ConnectionError("x")) as get:
            with self.assertRaises(RoutingError):
                OSRMProvider().route(POINTS)
        self.assertEqual(1, get.call_count)

    @routing(REQUEST_BUDGET_SECONDS=5)
    def test_one_request_cannot_wait_on_roads_for_ever(self):
        with mock.patch.object(control, "_request_started", return_value=time.monotonic() - 60), \
                mock.patch("requests.get") as get:
            with self.assertRaises(RoutingUnavailableError) as caught:
                OSRMProvider().route(POINTS)
        get.assert_not_called()
        self.assertIn("too long", str(caught.exception))
        self.assertEqual(0, RoutingUsage.objects.get().units, "nothing was asked, nothing charged")

    @routing()
    def test_the_address_search_has_the_same_short_wait(self):
        with mock.patch("requests.get", side_effect=requests.Timeout()) as get:
            with self.assertRaises(geocoding.GeocodingError) as caught:
                geocoding.search("Tanda bypass")
        self.assertEqual((4, 8), get.call_args.kwargs["timeout"])
        self.assertIn("8 seconds", str(caught.exception))


class BreakerTests(TestCase):
    @routing(BREAKER_FAILURES=3, RETRIES=0)
    def test_a_provider_that_keeps_failing_is_left_alone_for_a_while(self):
        with mock.patch("requests.get", side_effect=requests.ConnectionError("x")) as get:
            for _ in range(3):
                with self.assertRaises(RoutingError):
                    OSRMProvider().route(POINTS)
            self.assertEqual(3, get.call_count)
            with self.assertRaises(RoutingUnavailableError) as caught:
                OSRMProvider().route(POINTS)
        self.assertEqual(3, get.call_count, "the fourth ask never left the server")
        self.assertIn("not answering", str(caught.exception))

    @routing(BREAKER_FAILURES=3, RETRIES=0)
    def test_one_good_answer_clears_the_count(self):
        with mock.patch("requests.get", side_effect=requests.ConnectionError("x")):
            for _ in range(2):
                with self.assertRaises(RoutingError):
                    OSRMProvider().route(POINTS)
        with mock.patch("requests.get", return_value=answer()):
            OSRMProvider().route(POINTS)
        with mock.patch("requests.get", side_effect=requests.ConnectionError("x")):
            for _ in range(2):
                with self.assertRaises(RoutingError):
                    OSRMProvider().route(POINTS)
            with mock.patch("requests.get", return_value=answer()):
                OSRMProvider().route(POINTS)  # still being asked: the count started again

    @routing(BREAKER_FAILURES=2, BREAKER_SECONDS=30, RETRIES=0)
    def test_the_provider_is_tried_again_once_the_pause_is_over(self):
        with mock.patch("requests.get", side_effect=requests.ConnectionError("x")):
            for _ in range(2):
                with self.assertRaises(RoutingError):
                    OSRMProvider().route(POINTS)
        later = timezone.now() + timezone.timedelta(seconds=31)
        with mock.patch("django.utils.timezone.now", return_value=later), \
                mock.patch("requests.get", return_value=answer()) as get:
            OSRMProvider().route(POINTS)
        self.assertEqual(1, get.call_count)


# --- a paid provider never runs without a limit -------------------------------------

class PaidProviderTests(TestCase):
    @routing(PROVIDER="google", API_KEY="k", BASE_URL="", DAILY_LIMIT=0)
    def test_google_with_no_limit_is_refused(self):
        with mock.patch("requests.get") as get:
            with self.assertRaises(RoutingConfigError) as caught:
                get_provider()
            with self.assertRaises(RoutingError):
                RouteService().provider
        get.assert_not_called()
        self.assertIn("ROUTING_DAILY_LIMIT", str(caught.exception))

    @routing(PROVIDER="google", API_KEY="k", BASE_URL="", DAILY_LIMIT=-5)
    def test_a_negative_limit_is_not_a_limit(self):
        self.assertTrue(config_problems())

    @routing(PROVIDER="google", API_KEY="k", BASE_URL="", DAILY_LIMIT=0,
             PROVIDER_LIMITS={"google": 200})
    def test_a_limit_set_for_the_provider_is_enough(self):
        self.assertEqual([], config_problems())
        self.assertEqual("google", get_provider().name)

    @routing(PROVIDER="google", API_KEY="k", BASE_URL="", DAILY_LIMIT=500)
    def test_google_with_a_limit_is_allowed(self):
        self.assertEqual([], config_problems())
        self.assertIsInstance(get_provider(), GoogleProvider)

    @routing(PROVIDER="openrouteservice", API_KEY="k", BASE_URL="", DAILY_LIMIT=0)
    def test_the_hosted_openrouteservice_needs_a_limit_too(self):
        self.assertTrue(is_paid())
        with self.assertRaises(RoutingConfigError):
            get_provider()

    @routing(PROVIDER="openrouteservice", API_KEY="k", BASE_URL="https://api.heigit.org/openrouteservice",
             DAILY_LIMIT=0)
    def test_the_new_hosted_address_is_metered_and_needs_a_limit_too(self):
        # The old address was switched off; naming the new one must not look like "a server of your own".
        self.assertTrue(is_paid())
        with self.assertRaises(RoutingConfigError):
            get_provider()

    @routing(PROVIDER="openrouteservice", API_KEY="k", BASE_URL="", DAILY_LIMIT=1000)
    def test_with_no_address_set_the_provider_talks_to_the_new_hosted_one(self):
        self.assertEqual("https://api.heigit.org/openrouteservice", get_provider().base_url)

    @routing(PROVIDER="openrouteservice", API_KEY="", BASE_URL="http://ors.internal:8082",
             DAILY_LIMIT=0)
    def test_your_own_openrouteservice_is_not_metered_by_anybody_else(self):
        self.assertFalse(is_paid())
        self.assertEqual([], [p for p in config_problems() if "limit" in p])

    @routing(PROVIDER="osrm", BASE_URL="http://osrm.internal:5000", DAILY_LIMIT=0)
    def test_your_own_osrm_may_run_without_a_limit(self):
        self.assertFalse(is_paid())
        self.assertEqual([], config_problems())
        self.assertEqual("osrm", get_provider().name)

    @routing(PROVIDER="osrm", BASE_URL="", DAILY_LIMIT=0)
    def test_the_public_demo_server_is_development_only_and_still_flagged(self):
        from broiler.checks import public_routing_service
        self.assertFalse(is_paid())
        self.assertEqual(["broiler.W001"], [w.id for w in public_routing_service(None)])

    @routing(PROVIDER="google", API_KEY="k", BASE_URL="", DAILY_LIMIT=0)
    def test_the_server_will_not_start_with_it(self):
        errors = routing_configuration(None)
        self.assertEqual(["broiler.E001"], [e.id for e in errors])
        self.assertIn("ROUTING_DAILY_LIMIT", errors[0].msg)

    @routing(PROVIDER="google", API_KEY="", BASE_URL="", DAILY_LIMIT=100)
    def test_a_missing_key_stops_the_server_starting_too(self):
        self.assertIn("API key", routing_configuration(None)[0].msg)

    @routing(PROVIDER="nowhere")
    def test_an_unknown_provider_is_a_start_up_error(self):
        self.assertEqual(["broiler.E001"], [e.id for e in routing_configuration(None)])

    @routing(PROVIDER="osrm")
    def test_a_sound_configuration_starts_cleanly(self):
        self.assertEqual([], routing_configuration(None))

    @routing(PROVIDER="google", API_KEY="k", BASE_URL="", DAILY_LIMIT=0)
    def test_no_request_is_made_and_the_screens_say_estimate(self):
        with mock.patch("requests.get") as get:
            result = RouteService().calculate(POINTS)
        get.assert_not_called()
        self.assertEqual("straight", result.basis)
        self.assertIn("ROUTING_DAILY_LIMIT", result.note)

    @override_settings(GEOCODING={"PROVIDER": "google", "API_KEY": "k", "DAILY_LIMIT": 0})
    def test_paid_address_search_needs_a_limit_as_well(self):
        self.assertTrue(geocoding.config_problems())
        self.assertEqual(["broiler.E001"], [e.id for e in routing_configuration(None)])
        with mock.patch("requests.get") as get:
            with self.assertRaises(geocoding.GeocodingError):
                geocoding.search("Tanda bypass")
        get.assert_not_called()

    @override_settings(GEOCODING={"PROVIDER": "google", "API_KEY": "k", "DAILY_LIMIT": 2})
    def test_paid_address_search_is_counted_and_stops_at_its_limit(self):
        body = {"status": "OK", "results": [{"formatted_address": "Tanda",
                                              "geometry": {"location": {"lat": 26.5, "lng": 82.6}}}]}
        with mock.patch("requests.get", return_value=answer(200, body)) as get, \
                control.acting_as(None):
            geocoding.search("Tanda bypass")
            geocoding.search("Akbarpur market")
            with self.assertRaises(geocoding.GeocodingError):
                geocoding.search("Bahraich road")
        self.assertEqual(2, get.call_count)


class AllowanceWarningTests(TestCase):
    @routing(DAILY_LIMIT=10, USER_MAX_SHARE_PERCENT=100, WARN_PERCENT=80)
    def test_administrators_are_told_at_eighty_percent_and_when_it_runs_out(self):
        sent = []
        with mock.patch.object(control, "_emit", side_effect=lambda *a: sent.append(a)), \
                control.acting_as(None):
            control.reserve("osrm", 7)
            self.assertEqual([], sent)
            control.reserve("osrm", 1)  # 80%
            control.reserve("osrm", 1)  # still the same warning
            self.assertEqual(1, len(sent))
            self.assertEqual("warning", sent[0][2])
            control.reserve("osrm", 1)  # 100%
            with self.assertRaises(RoutingQuotaError):
                control.reserve("osrm", 1)
            with self.assertRaises(RoutingQuotaError):
                control.reserve("osrm", 1)
        self.assertEqual(["warning", "error"], [m[2] for m in sent])
        self.assertIn("estimates", sent[1][1])

    @routing(DAILY_LIMIT=10, USER_MAX_SHARE_PERCENT=100)
    def test_a_failure_to_alert_never_stops_a_distance_being_measured(self):
        with mock.patch.object(control, "_emit", side_effect=RuntimeError("alerts down")), \
                control.acting_as(None):
            control.reserve("osrm", 9)  # crosses 80%
        self.assertEqual(9, RoutingUsage.objects.get().units)

    @routing(DAILY_LIMIT=0)
    def test_there_is_nothing_to_warn_about_without_a_limit(self):
        with mock.patch.object(control, "_emit") as emit, control.acting_as(None):
            control.reserve("osrm", 5000)
        emit.assert_not_called()


# --- the shared cache ---------------------------------------------------------------

class SharedCacheTests(TestCase):
    @routing()
    def test_a_road_answer_is_kept_for_every_worker_and_keeps_its_time(self):
        from django.core.cache import cache
        road = Road()
        first = RouteService(provider=road).calculate(POINTS)
        cache.clear()  # this worker's own memory is no help: the answer is in the database
        second = RouteService(provider=Road()).calculate(POINTS)
        self.assertEqual(1, road.calls)
        self.assertEqual(first.calculated_at, second.calculated_at)
        self.assertEqual(1, RoutingCacheEntry.objects.count())

    @routing()
    def test_an_estimate_is_never_stored(self):
        broken = Road()
        broken.route = mock.Mock(side_effect=RoutingError("down"))
        result = RouteService(provider=broken).calculate(POINTS)
        self.assertEqual("straight", result.basis)
        self.assertEqual(0, RoutingCacheEntry.objects.count())
        self.assertEqual("road", RouteService(provider=Road()).calculate(POINTS).basis)

    @routing()
    def test_an_estimate_says_why_and_is_not_mistaken_for_a_road_answer(self):
        broken = Road()
        broken.route = mock.Mock(side_effect=RoutingUnavailableError("Routing is down."))
        estimate = RouteService(provider=broken).calculate(POINTS)
        self.assertEqual(("straight", "Routing is down."), (estimate.basis, estimate.note))
        road = RouteService(provider=Road()).calculate(POINTS)
        self.assertEqual(("road", ""), (road.basis, road.note))

    @routing()
    def test_the_key_names_the_provider_so_changing_it_cannot_return_the_old_answer(self):
        road = Road()
        with routing(PROVIDER="osrm", BASE_URL="http://one.test"):
            RouteService(provider=road).calculate(POINTS)
        with routing(PROVIDER="osrm", BASE_URL="http://two.test"):
            RouteService(provider=road).calculate(POINTS)
        with routing(PROVIDER="google", API_KEY="k", BASE_URL="", DAILY_LIMIT=10):
            RouteService(provider=road).calculate(POINTS)
        self.assertEqual(3, road.calls)
        self.assertEqual(3, RoutingCacheEntry.objects.count())

    @routing()
    def test_the_route_choice_is_part_of_the_key(self):
        route = mock.Mock(return_value=RouteResult(legs=[Leg(1, 1)], provider="osrm",
                                                  basis="road", geometry=None))
        with mock.patch.object(OSRMProvider, "route_with", route), \
                mock.patch.object(OSRMProvider, "preferences", ("fastest", "shortest")):
            farm_distance.single(POINTS[0], POINTS[1], "fastest")
            farm_distance.single(POINTS[0], POINTS[1], "shortest")
            farm_distance.single(POINTS[0], POINTS[1], "fastest")
        self.assertEqual(2, route.call_count)

    @routing()
    def test_one_users_question_is_answered_for_another_and_holds_nothing_about_either(self):
        ann, bob = person("ann_secret"), person("bob_secret")
        road = Road()
        with control.acting_as(ann):
            RouteService(provider=road).calculate(POINTS)
        with control.acting_as(bob):
            RouteService(provider=road).calculate(POINTS)
        self.assertEqual(1, road.calls)
        stored = " ".join(f"{e.key} {e.payload}" for e in RoutingCacheEntry.objects.all())
        for secret in ("ann_secret", "bob_secret", "@x.com"):
            self.assertNotIn(secret, stored)

    @routing(CACHE_SECONDS=60)
    def test_an_old_answer_is_asked_for_again(self):
        road = Road()
        RouteService(provider=road).calculate(POINTS)
        with mock.patch("django.utils.timezone.now",
                        return_value=timezone.now() + timezone.timedelta(seconds=61)):
            RouteService(provider=road).calculate(POINTS)
        self.assertEqual(2, road.calls)

    @routing(CACHE_SECONDS=3600, TRAFFIC_CACHE_SECONDS=300)
    def test_an_answer_with_traffic_in_it_is_kept_only_briefly(self):
        road = Road(traffic="live")
        RouteService(provider=road).calculate(POINTS)
        entry = RoutingCacheEntry.objects.get()
        kept = (entry.expires_at - entry.created_at).total_seconds()
        self.assertLessEqual(kept, 301)

    @routing()
    def test_a_finder_answer_is_shared_as_well(self):
        table = mock.Mock(return_value={"km": [[3.0]], "minutes": [[5]],
                                        "origin_snaps": [], "destination_snaps": []})
        with mock.patch.object(OSRMProvider, "table_detail", table):
            first = farm_distance.table([POINTS[0]], [POINTS[1]])
            second = farm_distance.table([POINTS[0]], [POINTS[1]])
        self.assertEqual(1, table.call_count)
        self.assertEqual(first["calculated_at"], second["calculated_at"])

    @routing()
    def test_a_failed_finder_answer_is_an_estimate_with_a_reason_and_is_not_stored(self):
        with mock.patch.object(OSRMProvider, "table_detail",
                               side_effect=RoutingUnavailableError("Down.")):
            answer_ = farm_distance.table([POINTS[0]], [POINTS[1]])
        self.assertEqual(("straight", "Down."), (answer_["basis"], answer_["estimate_reason"]))
        self.assertEqual(0, RoutingCacheEntry.objects.count())

    @routing()
    def test_address_answers_are_shared_and_a_day_old_at_most(self):
        body = [{"display_name": "Tanda", "lat": "26.5", "lon": "82.6"}]
        with mock.patch("requests.get", return_value=answer(200, body)) as get, \
                mock.patch("time.sleep"):
            first = geocoding.search("Tanda bypass")
            second = geocoding.search("TANDA  bypass")
        self.assertEqual((1, first), (get.call_count, second))
        entry = RoutingCacheEntry.objects.exclude(key=control.cache_key("geocoding-turn")).get()
        self.assertEqual(86400, round((entry.expires_at - entry.created_at).total_seconds()))

    @routing()
    def test_the_public_address_servers_one_a_second_is_shared_between_workers(self):
        control.cache_add(control.cache_key("geocoding-turn"), {"turn": True}, 1)  # another worker
        waits = []
        with mock.patch("time.sleep", side_effect=lambda s: (
                waits.append(s), RoutingCacheEntry.objects.all().delete())):
            geocoding._take_turn()
        self.assertEqual(1, len(waits), "had to wait for the other worker's turn")


class UsageReportTests(TestCase):
    @routing(DAILY_LIMIT=100, USER_MAX_SHARE_PERCENT=100)
    def test_the_report_lists_units_refusals_and_the_heaviest_logins(self):
        from io import StringIO
        ann = person("heavy_user")
        with control.acting_as(ann):
            control.reserve("osrm", 40)
            with mock.patch.object(control, "_emit"):
                with self.assertRaises(RoutingQuotaError):
                    control.reserve("osrm", 100)
        out = StringIO()
        call_command("routing_usage", stdout=out)
        text = out.getvalue()
        self.assertIn("osrm", text)
        self.assertIn("40%", text)
        self.assertIn("heavy_user", text)

    def test_old_counters_and_expired_answers_can_be_purged(self):
        from io import StringIO
        old = timezone.now() - timezone.timedelta(days=90)
        RoutingCacheEntry.objects.create(key="gone", payload={}, expires_at=old)
        RoutingCacheEntry.objects.create(key="kept", payload={},
                                         expires_at=timezone.now() + timezone.timedelta(hours=1))
        out = StringIO()
        call_command("routing_usage", "--purge", stdout=out)
        self.assertEqual(["kept"], list(RoutingCacheEntry.objects.values_list("key", flat=True)))


# --- the endpoints ----------------------------------------------------------------------

@routing(USER_REQUESTS_PER_MINUTE=3, PROVIDER="straight")
class EndpointLimitTests(TestCase):
    """Every endpoint that can spend routing shares one count per login."""

    def setUp(self):
        self.user = User.objects.create_superuser("limits_admin", "a@x.com", "Str0ngPass!")
        self.client.force_login(self.user)

    def hammer(self, call):
        codes = [call().status_code for _ in range(5)]
        self.assertEqual([429, 429], codes[3:], codes)
        return codes

    def test_the_finder(self):
        from django.urls import reverse
        origin = {"latitude": 26.4, "longitude": 82.5, "label": "Start"}
        for name, body in (("farm_distance_calculate", {"origin": origin, "farm_id": 1}),
                           ("farm_distance_compare", {"origin": origin, "farm_ids": [1]}),
                           ("farm_distance_matrix", {"origins": [origin], "farm_ids": [1]}),
                           ("farm_distance_export", {"origin": origin, "farm_ids": [1]})):
            RoutingUserUsage.objects.all().delete()
            with self.subTest(name):
                self.hammer(lambda: self.client.post(
                    reverse(name), data=body, content_type="application/json"))

    def test_the_planner_calculation(self):
        from django.urls import reverse
        self.hammer(lambda: self.client.post(reverse("farm_route_calculate"), data={},
                                             content_type="application/json"))

    def test_the_planner_save(self):
        from django.urls import reverse
        self.hammer(lambda: self.client.post(reverse("farm_route_save"), data={},
                                             content_type="application/json"))

    def test_the_farms_in_range_lookup(self):
        from django.urls import reverse
        self.hammer(lambda: self.client.get(reverse("farm_distances_from_start"),
                                            {"lat": 26.4, "lng": 82.5}))

    def test_recalculating_and_editing_a_saved_round(self):
        from django.urls import reverse
        for name in ("route_recalculate", "route_update"):
            RoutingUserUsage.objects.all().delete()
            with self.subTest(name):
                self.hammer(lambda: self.client.post(reverse(name, args=[999]), data={},
                                                     content_type="application/json"))

    def test_the_phone_app_shares_the_same_count(self):
        api = APIClient()
        api.force_authenticate(self.user)
        for path, method in (("/api/v1/broiler/planner/calculate", "post"),
                             ("/api/v1/broiler/planner/save", "post"),
                             ("/api/v1/broiler/planner/distances?lat=26.4&lng=82.5", "get"),
                             ("/api/v1/broiler/route-history/999/recalculate", "post"),
                             ("/api/v1/broiler/route-history/999/update", "post")):
            RoutingUserUsage.objects.all().delete()
            with self.subTest(path):
                body = {"format": "json"} if method == "post" else {}
                saved = {"name": "r", "date": "2026-12-22", "branch_id": None, "supervisor_id": None,
                         "mode": "driving", "roundtrip": False, "start": {}}
                # The saved round is stood in for, so the throttle is what answers.
                with mock.patch("broiler.views_route_planner.editing_data", return_value=saved):
                    codes = [getattr(api, method)(path, {"farm_ids": [1]} if method == "post" else None,
                                                  **body).status_code for _ in range(5)]
                self.assertEqual([429, 429], codes[3:], codes)

    def test_the_web_and_the_phone_draw_on_one_allowance_not_two(self):
        from django.urls import reverse
        api = APIClient()
        api.force_authenticate(self.user)
        for _ in range(2):
            self.client.post(reverse("farm_route_calculate"), data={},
                             content_type="application/json")
        api.post("/api/v1/broiler/planner/calculate", {}, format="json")
        self.assertEqual(429, api.post("/api/v1/broiler/planner/calculate", {},
                                       format="json").status_code)

    def test_a_refusal_is_a_sentence_in_the_app_envelope(self):
        api = APIClient()
        api.force_authenticate(self.user)
        for _ in range(3):
            api.post("/api/v1/broiler/planner/calculate", {}, format="json")
        body = api.post("/api/v1/broiler/planner/calculate", {}, format="json").json()
        self.assertIn("Too many requests", str(body))

    def test_another_login_is_not_held_up_by_this_ones_use(self):
        from django.urls import reverse
        for _ in range(5):
            self.client.post(reverse("farm_route_calculate"), data={},
                             content_type="application/json")
        other = User.objects.create_superuser("other_admin", "b@x.com", "Str0ngPass!")
        self.client.force_login(other)
        self.assertNotEqual(429, self.client.post(reverse("farm_route_calculate"), data={},
                                                  content_type="application/json").status_code)


# --- several workers at once -----------------------------------------------------------------

class WorkersTests(TransactionTestCase):
    """Threads with their own connections stand in for separate web workers."""

    def setUp(self):
        # These tests ask how many units many workers can take from ONE minute and ONE day. On a slow
        # machine a run can straddle a minute (or midnight) boundary, which legitimately opens a second
        # window and admits a second allowance; that is not what is under test, so the window is held
        # still. The limits and the assertions are unchanged.
        super().setUp()
        for name in ("minute_start", "day_start"):
            patcher = mock.patch.object(control, name, return_value=getattr(control, name)())
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_workers(self, count, job):
        results, errors = [], []

        def worker(n):
            from django.db import connection
            try:
                results.append(job(n))
            except Exception as exc:  # collected and reported by the test
                errors.append(exc)
            finally:
                connection.close()

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(count)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        return results, errors

    @routing(DAILY_LIMIT=20, USER_MAX_SHARE_PERCENT=100, MAX_CONCURRENT=50)
    def test_many_workers_asking_at_once_cannot_pass_the_days_limit(self):
        def job(_n):
            taken = 0
            for _ in range(5):
                try:
                    with control.acting_as(None):
                        control.reserve("osrm", 1)
                    taken += 1
                except RoutingQuotaError:
                    pass
            return taken

        results, errors = self.run_workers(10, job)
        self.assertEqual([], errors)
        self.assertEqual(20, sum(results), "exactly the limit was handed out")
        self.assertEqual(20, RoutingUsage.objects.get().units)

    @routing(DAILY_LIMIT=1000, USER_MINUTE_UNITS=15, USER_MAX_SHARE_PERCENT=100, MAX_CONCURRENT=50)
    def test_one_login_on_many_workers_still_has_one_minute_not_many(self):
        ann = person("ann")

        def job(_n):
            taken = 0
            for _ in range(5):
                try:
                    with control.acting_as(ann):
                        control.reserve("osrm", 1)
                    taken += 1
                except RoutingLimitError:
                    pass
            return taken

        results, errors = self.run_workers(8, job)
        self.assertEqual([], errors)
        self.assertEqual(15, sum(results))
        self.assertEqual(15, RoutingUsage.objects.get().units, "the refused asks were not charged")

    @routing(DAILY_LIMIT=1000, USER_REQUESTS_PER_MINUTE=12, MAX_CONCURRENT=50)
    def test_the_request_limit_holds_across_workers(self):
        ann = person("ann")

        def job(_n):
            counted = 0
            for _ in range(5):
                try:
                    control.throttle_request(ann)
                    counted += 1
                except RoutingLimitError:
                    pass
            return counted

        results, errors = self.run_workers(8, job)
        self.assertEqual([], errors)
        self.assertEqual(12, sum(results))

    @routing(MAX_CONCURRENT=50)
    def test_the_same_question_asked_at_once_is_answered_by_one_call(self):
        road = Road(pause=0.5)

        def job(_n):
            return RouteService(provider=road).calculate(POINTS).calculated_at

        results, errors = self.run_workers(8, job)
        self.assertEqual([], errors)
        self.assertEqual(1, road.calls, "seven of the eight waited for the first")
        self.assertEqual(1, len(set(results)))

    @routing(MAX_CONCURRENT=50)
    def test_different_questions_are_not_made_to_wait_for_each_other(self):
        road = Road(pause=0.3)

        def job(n):
            return RouteService(provider=road).calculate([(26.4 + n / 100, 82.5), (26.5, 82.6)])

        results, errors = self.run_workers(4, job)
        self.assertEqual([], errors)
        self.assertEqual(4, road.calls)
        # Counted by overlap, not by the clock, so a busy machine cannot fail it.
        self.assertGreater(road.peak, 1, "they ran side by side")

    @routing(SINGLE_FLIGHT_WAIT_SECONDS=0.2, MAX_CONCURRENT=50)
    def test_a_waiter_does_not_wait_for_ever_for_a_slow_first_asker(self):
        road = Road(pause=0.8)
        results, errors = self.run_workers(2, lambda n: (time.sleep(0.05 * n),
                                                         RouteService(provider=road)
                                                         .calculate(POINTS))[1])
        self.assertEqual([], errors)
        self.assertEqual(2, road.calls, "the second gave up waiting and asked for itself")


class IsolationTests(TransactionTestCase):
    @routing(MAX_CONCURRENT=1, GATE_WAIT_SECONDS=0.2)
    def test_a_slow_provider_cannot_hold_every_thread_of_a_worker(self):
        hold, release = threading.Event(), threading.Event()

        def slow(*_a, **_k):
            hold.set()
            release.wait(5)
            return answer()

        def first():
            from django.db import connection
            try:
                with mock.patch("requests.get", side_effect=slow):
                    OSRMProvider().route(POINTS)
            finally:
                connection.close()

        worker = threading.Thread(target=first)
        worker.start()
        self.assertTrue(hold.wait(5))
        try:
            with mock.patch("requests.get") as get:
                with self.assertRaises(RoutingBusyError) as caught:
                    OSRMProvider().route([(26.1, 82.1), (26.2, 82.2)])
            get.assert_not_called()
            self.assertIn("busy", str(caught.exception))
            # The rest of the ERP is not routing at all, so it is not held up.
            self.assertEqual(0, User.objects.count())
        finally:
            release.set()
            worker.join(5)

    @routing(MAX_CONCURRENT=1, GATE_WAIT_SECONDS=1.0)
    def test_a_newcomer_is_not_made_to_wait_behind_a_place_held_for_long(self):
        hold, release = threading.Event(), threading.Event()

        def holder():
            from django.db import connection
            try:
                with control.slot():
                    hold.set()
                    release.wait(5)
            finally:
                connection.close()

        worker = threading.Thread(target=holder)
        worker.start()
        self.assertTrue(hold.wait(5))
        try:
            time.sleep(1.1)          # the place has now been held longer than a request may wait
            started = time.monotonic()
            with self.assertRaises(RoutingBusyError):
                with control.slot():
                    pass
            self.assertLess(time.monotonic() - started, 0.6)   # refused at once, not after the 1 s wait
        finally:
            release.set()
            worker.join(5)

    @routing(MAX_CONCURRENT=1, GATE_WAIT_SECONDS=0.5)
    def test_a_newcomer_may_wait_a_moment_behind_a_quick_call(self):
        hold, release = threading.Event(), threading.Event()

        def holder():
            try:
                with control.slot():
                    hold.set()
                    release.wait(5)
            finally:
                from django.db import connection
                connection.close()

        worker = threading.Thread(target=holder)
        worker.start()
        self.assertTrue(hold.wait(5))
        threading.Timer(0.1, release.set).start()
        with control.slot():          # gets the place as soon as the quick call ends
            pass
        worker.join(5)

    @routing(MAX_CONCURRENT=1, GATE_WAIT_SECONDS=0.1)
    def test_a_busy_worker_shows_labelled_estimates_not_an_error_page(self):
        sem = control._semaphore()
        sem.acquire()
        try:
            result = RouteService(provider=OSRMProvider()).calculate(POINTS)
        finally:
            sem.release()
        self.assertEqual("straight", result.basis)
        self.assertIn("busy", result.note)

    @routing(MAX_CONCURRENT=2)
    def test_the_slots_per_worker_come_from_the_setting(self):
        sem = control._semaphore()
        self.assertTrue(sem.acquire(timeout=0))
        self.assertTrue(sem.acquire(timeout=0))
        self.assertFalse(sem.acquire(timeout=0))
        sem.release()
        sem.release()


class EstimateIsNeverARoadAnswerTests(TestCase):
    @routing(ALLOW_STRAIGHT_LINE_FALLBACK=True)
    def test_a_failed_road_request_is_labelled_an_estimate_on_every_path(self):
        admin = User.objects.create_superuser("est_admin", "e@x.com", "Str0ngPass!")
        with mock.patch("requests.get", side_effect=requests.ConnectionError("x")), \
                mock.patch("requests.post", side_effect=requests.ConnectionError("x")):
            result = RouteService().calculate(POINTS)
            table = farm_distance.table([POINTS[0]], [POINTS[1]])
            single = farm_distance.single(POINTS[0], POINTS[1])
        self.assertEqual({"straight"}, {result.basis, table["basis"], single["basis"]})
        for reason in (result.note, table["estimate_reason"], single["estimate_reason"]):
            self.assertTrue(reason)
        self.assertIsNotNone(admin)

    @routing(ALLOW_STRAIGHT_LINE_FALLBACK=False)
    def test_with_estimates_switched_off_the_error_is_shown_instead(self):
        with mock.patch("requests.get", side_effect=requests.ConnectionError("x")):
            with self.assertRaises(RoutingError):
                RouteService().calculate(POINTS)
