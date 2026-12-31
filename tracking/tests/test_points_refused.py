# pylint: disable=no-member
"""Phone points the server refuses are counted a day at a time, and old route days can be rebuilt."""
import json
from datetime import datetime, time as dt_time, timedelta
from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

from hr.models import Employee
from tracking.models import (
    AppPointsRefused,
    AppTrackingSettings,
    EmployeeGpsAttendance,
    EmployeeLocationHistory,
    EmployeeRoute,
    TrackingProvider,
    TrackingSettings,
)
from tracking.services.route_service import RouteBuilder
from user.models import GroupTabPermission

POINTS = "/api/v1/tracking/app-points"


class RefusedCountTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("worker", password="x")
        group = Group.objects.create(name="Staff")
        self.user.groups.add(group)
        GroupTabPermission.objects.create(group=group, tab_code="self_attendance", can_view=True)
        self.employee = Employee.objects.create(full_name="A Kumar", user=self.user)
        module = TrackingSettings.get_solo()
        module.enabled = True
        module.save()
        config = AppTrackingSettings.get_solo()
        config.enabled = True
        config.save()
        config.employees.set([self.employee])
        # A fixed hour of yesterday, never "now minus a bit": a test that ran late in the evening
        # put a point two hours on into the next day and the count was rightly written to two days.
        # The shift closes an hour in, so a point at +2 h is outside it whatever the time of day.
        day = timezone.localdate() - timedelta(days=1)
        self.start = timezone.make_aware(datetime.combine(day, dt_time(10, 0)))
        EmployeeGpsAttendance.objects.create(
            employee=self.employee, date=day,
            check_in_at=self.start, check_out_at=self.start + timedelta(hours=1))

    def send(self, points):
        body = {"user": str(self.user.pk), "points": points}
        answer = self.client.post(
            POINTS, json.dumps(body), content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}")
        self.assertEqual(answer.status_code, 200, answer.content)
        return answer.json()["data"]

    def point(self, seconds, accuracy=8, **extra):
        return {"recorded_at": (self.start + timedelta(seconds=seconds)).isoformat(),
                "latitude": 26.43, "longitude": 82.53, "accuracy_m": accuracy,
                "speed_kmh": 20, "battery_pct": 70, **extra}

    def row(self):
        return AppPointsRefused.objects.get(employee=self.employee)

    def test_weak_gps_points_are_counted_on_the_day_they_were_recorded(self):
        self.send([self.point(60), self.point(90, accuracy=400), self.point(120, accuracy=150)])
        row = self.row()
        self.assertEqual(row.date, timezone.localtime(self.start).date())
        self.assertEqual((row.accuracy, row.mock, row.invalid, row.outside_shift), (2, 0, 0, 0))

    def test_every_reason_is_kept_apart_and_later_batches_add_on(self):
        self.send([self.point(60), self.point(90, is_mock=True), self.point(7200),
                   self.point(120, accuracy=500), {"recorded_at": "nonsense"}])
        self.send([self.point(150, accuracy=999)])
        # Everything with a readable time counts on the day it was recorded; the one whose time
        # cannot be read has no day of its own, so it counts against today.
        shift_day = timezone.localtime(self.start).date()
        row = AppPointsRefused.objects.get(employee=self.employee, date=shift_day)
        self.assertEqual((row.mock, row.outside_shift, row.accuracy, row.invalid), (1, 1, 2, 0))
        unreadable = AppPointsRefused.objects.get(employee=self.employee, date=timezone.localdate())
        self.assertEqual((unreadable.mock, unreadable.outside_shift, unreadable.accuracy, unreadable.invalid),
                         (0, 0, 0, 1))
        self.assertEqual(AppPointsRefused.objects.count(), 2)

    def test_nothing_is_kept_when_nothing_was_refused(self):
        self.send([self.point(60), self.point(90)])
        self.assertFalse(AppPointsRefused.objects.exists())

    def test_the_route_page_gets_the_counts(self):
        self.send([self.point(60, accuracy=400)])
        User.objects.create_superuser("boss", password="x")
        self.client.login(username="boss", password="x")
        day = timezone.localtime(self.start).date().isoformat()
        data = self.client.get(reverse("api_tracking_route"),
                               {"employee": self.employee.pk, "date": day}).json()
        self.assertEqual(data["refused"], {"accuracy": 1, "outside_shift": 0, "mock": 0, "invalid": 0})
        other = (timezone.localtime(self.start).date() - timedelta(days=3)).isoformat()
        data = self.client.get(reverse("api_tracking_route"),
                               {"employee": self.employee.pk, "date": other}).json()
        self.assertIsNone(data["refused"])


class RebuildRoutesTests(TestCase):
    def setUp(self):
        settings = TrackingSettings.get_solo()
        settings.idle_after_minutes = 5
        settings.save()
        self.employee = Employee.objects.create(full_name="Field Person")
        self.day = timezone.localdate() - timedelta(days=1)
        for i in range(11):
            when = timezone.make_aware(datetime.combine(self.day, dt_time(9, 2 * i)))
            EmployeeLocationHistory.objects.create(
                employee=self.employee, recorded_at=when,
                latitude=Decimal(str(round(26.43 + 0.002 * i, 6))), longitude=Decimal("82.53"))
        RouteBuilder().rebuild(self.employee, self.day)
        self.route = EmployeeRoute.objects.get(employee=self.employee, date=self.day)
        self.true_km = float(self.route.total_distance_km)
        self.route.total_distance_km = Decimal("99.00")  # as an older rule left it
        self.route.save()

    def run_command(self, *args):
        out = StringIO()
        call_command("rebuild_routes", *args, stdout=out, stderr=StringIO())
        return out.getvalue()

    def stored(self):
        return float(EmployeeRoute.objects.get(pk=self.route.pk).total_distance_km)

    def test_without_apply_it_only_lists(self):
        text = self.run_command("--from", self.day.isoformat())
        self.assertIn("would rebuild: 1", text)
        self.assertIn("Nothing was changed", text)
        self.assertEqual(self.stored(), 99.0)

    def test_apply_recomputes_the_day_from_its_saved_points(self):
        text = self.run_command("--from", self.day.isoformat(), "--apply")
        self.assertIn("rebuilt: 1", text)
        self.assertAlmostEqual(self.stored(), self.true_km, places=2)
        self.assertLess(self.stored(), 5)
        self.assertEqual(EmployeeLocationHistory.objects.count(), 11)  # no point added or removed

    def test_days_outside_the_range_and_other_people_are_left_alone(self):
        self.run_command("--from", (self.day - timedelta(days=5)).isoformat(),
                         "--to", (self.day - timedelta(days=2)).isoformat(), "--apply")
        self.assertEqual(self.stored(), 99.0)
        other = Employee.objects.create(full_name="Someone Else")
        self.run_command("--from", self.day.isoformat(), "--employee", str(other.pk), "--apply")
        self.assertEqual(self.stored(), 99.0)

    def test_a_vendors_days_are_skipped_unless_asked(self):
        provider = TrackingProvider.objects.create(name="Vendor", api_url="https://example.invalid")
        EmployeeRoute.objects.filter(pk=self.route.pk).update(provider=provider)
        self.run_command("--from", self.day.isoformat(), "--apply")
        self.assertEqual(self.stored(), 99.0)
        self.run_command("--from", self.day.isoformat(), "--apply", "--include-vendor")
        self.assertLess(self.stored(), 5)
        self.assertEqual(EmployeeRoute.objects.get(pk=self.route.pk).provider_id, provider.pk)

    def test_a_bad_date_is_refused(self):
        with self.assertRaises(CommandError):
            self.run_command("--from", "31-12-2026")
        with self.assertRaises(CommandError):
            self.run_command("--from", "2026-12-31", "--to", "2026-12-01")
