# pylint: disable=no-member
"""The timeline's "Travelled X km" rows measure the road driven, as the day's Distance does."""
from datetime import datetime, time as dt_time, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from hr.models import Employee
from tracking.models import EmployeeLocationHistory, EmployeeRoute, EmployeeRoutePoint, TrackingSettings
from tracking.services.route_service import RouteBuilder

LNG = Decimal("82.530000")


def at(hour, minute=0):
    day = timezone.localdate() - timedelta(days=1)
    return timezone.make_aware(datetime.combine(day, dt_time(hour, minute)))


class TravelledRowsTests(TestCase):
    def setUp(self):
        settings = TrackingSettings.get_solo()
        settings.idle_after_minutes = 5
        settings.save()
        self.employee = Employee.objects.create(full_name="Field Person")
        self.day = timezone.localtime(at(9)).date()

    def ping(self, when, lat):
        EmployeeLocationHistory.objects.create(
            employee=self.employee, recorded_at=when, latitude=Decimal(str(lat)), longitude=LNG)

    def rebuild(self):
        RouteBuilder().rebuild(self.employee, self.day)
        route = EmployeeRoute.objects.get(employee=self.employee, date=self.day)
        legs = list(EmployeeRoutePoint.objects.filter(route=route, point_type="travel").order_by("sequence"))
        return route, legs

    def stand_still(self, start_minute, minutes, lat):
        for m in range(start_minute, start_minute + minutes + 1, 2):
            self.ping(at(9, m), lat)

    def test_a_trip_that_comes_back_is_measured_out_and_back_not_as_the_crow_flies(self):
        self.stand_still(0, 10, 26.430)                       # waiting at the start
        # Drive 0.10 degrees north (about 11 km) in steps, then straight back to the start.
        for step in range(1, 11):
            self.ping(at(9, 10 + step * 2), 26.430 + step * 0.01)
        for step in range(1, 10):
            self.ping(at(9, 30 + step * 2), 26.530 - step * 0.01)
        self.ping(at(9, 50), 26.4305)                          # back within about 50 m of the start
        route, legs = self.rebuild()
        self.assertEqual(len(legs), 1)
        # The two ends of the leg are about 55 m apart, but about 22 km was driven.
        self.assertGreater(float(legs[0].distance_from_previous_km), 20)
        self.assertAlmostEqual(float(legs[0].distance_from_previous_km), float(route.total_distance_km), delta=0.2)

    def test_the_travelled_rows_add_up_to_the_days_distance(self):
        self.stand_still(0, 10, 26.430)
        for step in range(1, 6):
            self.ping(at(9, 10 + step * 2), 26.430 + step * 0.01)       # north about 5.5 km
        self.stand_still(22, 10, 26.480)
        for step in range(1, 6):
            self.ping(at(9, 32 + step * 2), 26.480 - step * 0.012)      # south-west leg, a different length
        route, legs = self.rebuild()
        self.assertGreaterEqual(len(legs), 2)
        self.assertAlmostEqual(sum(float(leg.distance_from_previous_km) for leg in legs),
                               float(route.total_distance_km), delta=0.1)

    def test_with_nothing_recorded_between_two_stops_the_straight_line_is_all_there_is(self):
        self.stand_still(0, 10, 26.430)
        self.stand_still(40, 10, 26.480)                       # nothing in between: the phone sent nothing
        route, legs = self.rebuild()
        self.assertEqual(len(legs), 1)
        self.assertAlmostEqual(float(legs[0].distance_from_previous_km), 5.56, delta=0.1)
        self.assertAlmostEqual(float(route.total_distance_km), 5.56, delta=0.1)
