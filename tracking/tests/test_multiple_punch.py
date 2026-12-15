# pylint: disable=no-member
"""Punching in and out more than once a day: breaks count for nothing."""
import tempfile
from datetime import datetime, time as dt_time, timedelta
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

from hr.models import Attendance, Employee
from hr.views import _is_half_day, _self_attendance_row
from tracking.dtos import AttendanceEvent
from tracking.models import (
    EmployeeGpsAttendance,
    EmployeeLocationHistory,
    EmployeeRoute,
    EmployeeRoutePoint,
    TrackingSettings,
)
from tracking.services import app_tracking
from tracking.services.attendance_service import AttendanceIntegrationService
from tracking.services.report_service import working_hours
from tracking.services.route_service import RouteBuilder
from user.models import GroupTabPermission


def at(hour, minute=0):
    """A time today, or yesterday when that is still in the future."""
    day = timezone.localdate() - timedelta(days=1)
    return timezone.make_aware(datetime.combine(day, dt_time(hour, minute)))


class BreakTests(TestCase):
    def setUp(self):
        self.employee = Employee.objects.create(full_name="Field Person")
        self.service = AttendanceIntegrationService(TrackingSettings.get_solo())
        self.day = timezone.localtime(at(9)).date()

    def punch(self, kind, when, own=True):
        return self.service.apply_event(self.employee, None, AttendanceEvent(
            external_employee_id=str(self.employee.pk), event=kind, occurred_at=when,
            latitude=Decimal("26.43"), longitude=Decimal("82.53"),
        ), own_punch=own)

    def two_spells(self):
        self.punch("check_in", at(9))
        self.punch("check_out", at(11))
        self.punch("check_in", at(14))
        return self.punch("check_out", at(17))

    def test_the_day_keeps_first_in_and_last_out_and_leaves_the_break_out(self):
        record = self.two_spells()
        self.assertEqual((record.check_in_at, record.check_out_at), (at(9), at(17)))
        gap = record.breaks.get()
        self.assertEqual((gap.out_at, gap.in_at), (at(11), at(14)))
        self.assertEqual(record.intervals(), [(at(9), at(11)), (at(14), at(17))])
        self.assertEqual(record.worked(), timedelta(hours=5))
        self.assertEqual(_self_attendance_row(record, self.day)["hours_display"], "05h 00m")
        self.assertEqual(working_hours(self.day, self.day)["rows"][0]["hours"], 5.0)
        hr_row = Attendance.objects.filter(employee=self.employee, date=self.day).first()
        if hr_row:
            self.assertEqual(hr_row.check_out_time, at(17).astimezone(
                timezone.get_current_timezone()).time())

    def test_half_day_goes_by_time_punched_in(self):
        self.punch("check_in", at(9))
        self.punch("check_out", at(10))
        self.punch("check_in", at(16))
        record = self.punch("check_out", at(18))
        # Nine hours from first to last, three of them punched in.
        self.assertTrue(_is_half_day(record, self.employee))

    def test_punching_in_again_puts_the_day_back_on_duty(self):
        self.punch("check_in", at(9))
        self.punch("check_out", at(11))
        record = self.punch("check_in", at(14))
        self.assertIsNone(record.check_out_at)
        self.assertEqual(record.worked(at(15)), timedelta(hours=3))

    def test_a_provider_replaying_events_does_not_reopen_the_day(self):
        self.punch("check_in", at(9), own=False)
        self.punch("check_out", at(11), own=False)
        record = self.punch("check_in", at(14), own=False)
        self.assertEqual(record.check_out_at, at(11))
        self.assertEqual(record.breaks.count(), 0)

    def test_an_old_check_out_does_not_end_the_new_spell(self):
        self.punch("check_in", at(9))
        self.punch("check_out", at(11))
        self.punch("check_in", at(14))
        record = self.punch("check_out", at(11), own=False)
        self.assertIsNone(record.check_out_at)

    def test_recording_follows_the_latest_punch_in(self):
        now = timezone.now()
        record = EmployeeGpsAttendance.objects.create(
            employee=self.employee, date=timezone.localtime(now - timedelta(hours=20)).date(),
            check_in_at=now - timedelta(hours=20))
        record.breaks.create(out_at=now - timedelta(hours=18), in_at=now - timedelta(hours=1))
        self.assertEqual(app_tracking.open_shift(self.employee), record)
        windows = app_tracking._shift_windows(self.employee, now)

        def kept(moment):
            return any(start <= moment <= end for start, end in windows)

        self.assertTrue(kept(now - timedelta(hours=19)))
        self.assertFalse(kept(now - timedelta(hours=10)))
        self.assertTrue(kept(now - timedelta(minutes=30)))

    def test_distance_is_not_counted_across_a_break(self):
        def ping(when, lat):
            EmployeeLocationHistory.objects.create(
                employee=self.employee, recorded_at=when,
                latitude=Decimal(lat), longitude=Decimal("82.530000"))

        record = EmployeeGpsAttendance.objects.create(
            employee=self.employee, date=self.day, check_in_at=at(9), check_out_at=at(17))
        record.breaks.create(out_at=at(11), in_at=at(14))
        ping(at(10, 0), "26.430000")
        ping(at(10, 1), "26.435000")
        # Punched in again about 55 km away.
        ping(at(14, 5), "26.930000")
        ping(at(14, 6), "26.935000")
        RouteBuilder().rebuild(self.employee, self.day)
        route = EmployeeRoute.objects.get(employee=self.employee, date=self.day)
        self.assertAlmostEqual(float(route.total_distance_km), 1.11, delta=0.05)
        self.assertLessEqual(route.travel_time, timedelta(minutes=2))
        legs = EmployeeRoutePoint.objects.filter(route=route, point_type="travel")
        self.assertEqual(legs.count(), 2)
        self.assertLess(max(float(leg.distance_from_previous_km) for leg in legs), 1)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class SeveralPunchesFromThePhoneTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("worker", password="x")
        group = Group.objects.create(name="Staff")
        self.user.groups.add(group)
        GroupTabPermission.objects.create(group=group, tab_code="self_attendance", can_view=True)
        self.employee = Employee.objects.create(full_name="A Kumar", user=self.user)
        settings = TrackingSettings.get_solo()
        settings.selfie_mode = "optional"
        settings.save()

    def headers(self):
        return {"HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(self.user)}"}

    def punch(self, event):
        return self.client.post(f"/api/v1/hr/my-attendance/{event}",
                                {"latitude": "26.43", "longitude": "82.53"}, **self.headers())

    def read(self):
        return self.client.get("/api/v1/hr/my-attendance", **self.headers()).json()["data"]

    def test_in_out_in_out(self):
        self.assertEqual(self.punch("check_in").status_code, 200)
        self.assertEqual(self.punch("check_in").status_code, 400)
        self.assertEqual(self.punch("check_out").status_code, 200)
        self.assertEqual(self.punch("check_out").status_code, 400)
        between = self.read()
        self.assertTrue(between["can_check_in"])
        self.assertFalse(between["can_check_out"])

        self.assertEqual(self.punch("check_in").status_code, 200)
        again = self.read()
        self.assertFalse(again["can_check_in"])
        self.assertTrue(again["can_check_out"])
        self.assertEqual(again["today"]["check_out_at"], None)
        self.assertIn("worked_seconds", again["today"])
        self.assertTrue(again["today"]["since"])

        self.assertEqual(self.punch("check_out").status_code, 200)
        record = EmployeeGpsAttendance.objects.get(employee=self.employee)
        self.assertEqual(record.breaks.count(), 1)
        self.assertLessEqual(record.check_in_at, record.breaks.get().out_at)

    def test_the_web_page_lets_them_punch_in_again(self):
        self.punch("check_in")
        self.client.force_login(self.user)
        self.assertContains(self.client.get("/self-attendance/"), 'id="sa-checkin-btn" disabled')
        self.punch("check_out")
        self.assertNotContains(self.client.get("/self-attendance/"), 'id="sa-checkin-btn" disabled')
