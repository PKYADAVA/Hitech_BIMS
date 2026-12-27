"""The route map's three states: recorded, Location off, and nothing recorded."""
from datetime import datetime, time, timedelta, timezone as tz
from types import SimpleNamespace

from django.contrib.auth.models import User
from django.test import SimpleTestCase
from django.utils import timezone

from tracking.models import EmployeeLocationHistory, EmployeeShiftEvent
from tracking.services.geo import encode_polyline
from tracking.services.route_pieces import route_pieces
from tracking.services.route_service import RouteBuilder

from .test_shift_events import ShiftBase

START = datetime(2026, 1, 1, 9, 0, tzinfo=tz.utc)
# 0.01 of latitude is about 1.1 km.


def pings(*rows):
    """(minutes after nine, latitude)."""
    return [SimpleNamespace(recorded_at=START + timedelta(minutes=m), latitude=lat, longitude=88.0)
            for m, lat in rows]


def at(minutes):
    return START + timedelta(minutes=minutes)


class RoutePiecesTests(SimpleTestCase):
    def test_a_day_with_no_holes_is_one_recorded_line(self):
        rows = pings((0, 22.00), (1, 22.01), (2, 22.02), (3, 22.03))
        pieces = route_pieces(rows)
        self.assertEqual([p["type"] for p in pieces], ["route"])
        self.assertEqual(pieces[0]["polyline"], encode_polyline((p.latitude, p.longitude) for p in rows))

    def test_a_long_silence_over_distance_is_a_dashed_unknown_stretch_with_both_times(self):
        rows = pings((0, 22.00), (1, 22.01), (120, 22.10), (121, 22.11))
        pieces = route_pieces(rows)
        self.assertEqual([p["type"] for p in pieces], ["route", "unknown", "route"])
        unknown = pieces[1]
        self.assertEqual(unknown["from"], at(1).isoformat())
        self.assertEqual(unknown["to"], at(120).isoformat())
        self.assertEqual((unknown["before"], unknown["after"]), ([22.01, 88.0], [22.10, 88.0]))
        # No reason is given for it, because none is known.
        self.assertEqual(set(unknown), {"type", "from", "to", "before", "after"})

    def test_a_long_wait_in_one_place_is_not_a_hole(self):
        rows = pings((0, 22.00), (1, 22.0001), (180, 22.0002), (181, 22.0003))
        self.assertEqual([p["type"] for p in route_pieces(rows)], ["route"])

    def test_a_stretch_where_location_was_reported_off_is_left_to_the_red_line(self):
        rows = pings((0, 22.00), (1, 22.01), (120, 22.10), (121, 22.11))
        pieces = route_pieces(rows, off_spells=[(at(30), at(100))])
        self.assertEqual([p["type"] for p in pieces], ["route", "route"])

    def test_time_between_a_punch_out_and_the_next_punch_in_is_not_called_unrecorded(self):
        rows = pings((0, 22.00), (1, 22.01), (120, 22.10), (121, 22.11))
        pieces = route_pieces(rows, outside_spells=[(at(30), at(100))])
        self.assertEqual([p["type"] for p in pieces], ["route", "route"])

    def test_a_still_running_off_spell_explains_the_rest_of_the_day(self):
        rows = pings((0, 22.00), (1, 22.01), (120, 22.10))
        self.assertEqual([p["type"] for p in route_pieces(rows, off_spells=[(at(30), None)])], ["route"])

    def test_a_slow_phone_is_not_called_silent_at_its_own_pace(self):
        # Points every 25 minutes: a 25 minute leg is how this one always looks.
        rows = pings((0, 22.00), (25, 22.02), (50, 22.04), (75, 22.06), (100, 22.08))
        self.assertEqual([p["type"] for p in route_pieces(rows)], ["route"])

    def test_one_point_and_no_points(self):
        self.assertEqual(route_pieces([]), [])
        self.assertEqual(route_pieces(pings((0, 22.0))), [])


class RouteMapApiTests(ShiftBase):
    """All three states through the page's own data call."""

    def test_recorded_off_and_unknown_stretches_each_come_back_as_what_they_are(self):
        # A fixed mid-morning yesterday: the page reads one local day, so a start of "half an hour
        # ago" pushed the last points past midnight whenever this ran late in the evening.
        self.start = timezone.make_aware(datetime.combine(timezone.localdate() - timedelta(days=1), time(9, 0)))
        self.select()
        record = self.check_in(start=self.start)
        # recorded 0-2 min | Location off 4-9 | recorded 10-11 | nothing 12-90 | recorded 91-92
        rows = [(0, 26.40), (1, 26.401), (2, 26.402), (10, 26.45), (11, 26.451),
                (91, 26.50), (92, 26.501)]
        for minutes, lat in rows:
            EmployeeLocationHistory.objects.create(
                employee=self.employee, latitude=lat, longitude=82.5,
                recorded_at=self.start + timedelta(minutes=minutes))
        for minutes, kind in [(4, "gps_off"), (9, "gps_on")]:
            EmployeeShiftEvent.objects.create(
                employee=self.employee, kind=kind,
                occurred_at=self.start + timedelta(minutes=minutes))
        day = timezone.localtime(self.start).date()
        RouteBuilder().rebuild(self.employee, day)

        self.client.force_login(User.objects.create_superuser("boss", "b@example.com", "x"))
        data = self.client.get(f"/api/tracking/route/?employee={self.employee.pk}&date={day}").json()

        self.assertEqual([g["channel"] for g in data["gaps"]], ["gps"])           # red dashed
        kinds = [p["type"] for p in data["route"]["segments"]]
        self.assertEqual(kinds, ["route", "route", "unknown", "route"])            # green, green, grey, green
        unknown = next(p for p in data["route"]["segments"] if p["type"] == "unknown")
        self.assertEqual((unknown["before"][0], unknown["after"][0]), (26.451, 26.50))
        # The stored points and the original polyline are untouched.
        self.assertEqual(EmployeeLocationHistory.objects.count(), 7)
        self.assertTrue(data["route"]["polyline"])
        page = self.client.get("/tracking/routes/")
        self.assertContains(page, "No location recorded")

    def test_a_punch_out_and_back_in_leaves_the_stretch_unmarked(self):
        from tracking.models import EmployeeAttendanceBreak
        # A fixed mid-morning yesterday, as in the test above: a start of "half an hour ago" pushes the
        # break and the points across local midnight whenever this runs just after it.
        self.start = timezone.make_aware(datetime.combine(timezone.localdate() - timedelta(days=1), time(9, 0)))
        record = self.check_in(start=self.start)
        for minutes, lat in [(0, 26.40), (1, 26.401), (60, 26.50), (61, 26.501)]:
            EmployeeLocationHistory.objects.create(
                employee=self.employee, latitude=lat, longitude=82.5,
                recorded_at=self.start + timedelta(minutes=minutes))
        EmployeeAttendanceBreak.objects.create(
            attendance=record, out_at=self.start + timedelta(minutes=10),
            in_at=self.start + timedelta(minutes=55))
        day = timezone.localtime(self.start).date()
        RouteBuilder().rebuild(self.employee, day)
        self.client.force_login(User.objects.create_superuser("boss", "b@example.com", "x"))
        data = self.client.get(f"/api/tracking/route/?employee={self.employee.pk}&date={day}").json()
        self.assertEqual([p["type"] for p in data["route"]["segments"]], ["route", "route"])
        self.assertEqual(data["gaps"], [])
