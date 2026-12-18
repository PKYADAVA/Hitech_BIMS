# pylint: disable=no-member
"""A night shift: punched in one evening, punched out the next morning."""
import tempfile
from datetime import date, datetime, time as dt_time, timedelta
from unittest import mock

from django.contrib.auth.models import Group, User
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

from hr.models import Attendance, Employee
from tracking.models import EmployeeGpsAttendance, TrackingSettings
from user.models import GroupTabPermission

EVENING = date(2026, 3, 10)
NEXT = EVENING + timedelta(days=1)


def moment(day, hour, minute=0):
    return timezone.make_aware(datetime.combine(day, dt_time(hour, minute)))


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class NightShiftTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("guard", password="x")
        group = Group.objects.create(name="Night")
        self.user.groups.add(group)
        self.employee = Employee.objects.create(full_name="Night Guard", user=self.user)
        GroupTabPermission.objects.create(
            group=group, tab_code="self_attendance", can_view=True, can_add=True, can_edit=True)
        settings = TrackingSettings.get_solo()
        settings.selfie_mode = "optional"
        settings.attendance_auto_approve = True
        settings.early_check_out_time = dt_time(17, 0)
        settings.save()

    def at(self, day, hour, minute=0):
        return mock.patch("django.utils.timezone.now", return_value=moment(day, hour, minute))

    def headers(self):
        return {"HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(self.user)}"}

    def punch(self, event):
        return self.client.post(f"/api/v1/hr/my-attendance/{event}",
                                {"latitude": "26.43", "longitude": "82.53"}, **self.headers())

    def screen(self):
        return self.client.get("/api/v1/hr/my-attendance", **self.headers()).json()["data"]

    def test_punched_in_at_night_and_out_next_morning(self):
        with self.at(EVENING, 22, 30):
            self.assertEqual(self.punch("check_in").status_code, 200)
        with self.at(NEXT, 9):
            data = self.screen()
            self.assertEqual((data["can_check_out"], data["can_check_in"], data["blocked"]),
                             (True, False, ""))
            answer = self.punch("check_out")
            self.assertEqual(answer.status_code, 200, answer.content)
        record = EmployeeGpsAttendance.objects.get()
        self.assertEqual(record.date, EVENING)
        self.assertEqual(record.check_out_at, moment(NEXT, 9))
        self.assertEqual(record.worked(), timedelta(hours=10, minutes=30))
        self.assertFalse(record.is_early_exit)
        row = Attendance.objects.get()
        self.assertEqual((row.date, row.check_out_time), (EVENING, dt_time(9, 0)))

    def test_the_next_day_starts_fresh_after_it(self):
        with self.at(EVENING, 22, 30):
            self.punch("check_in")
        with self.at(NEXT, 9):
            self.punch("check_out")
            data = self.screen()
            self.assertEqual((data["can_check_in"], data["can_check_out"], data["blocked"]),
                             (True, False, ""))
        with self.at(NEXT, 22, 30):
            self.assertEqual(self.punch("check_in").status_code, 200)
        self.assertEqual(EmployeeGpsAttendance.objects.count(), 2)

    def test_no_second_punch_in_while_it_runs(self):
        with self.at(EVENING, 22, 30):
            self.punch("check_in")
        with self.at(NEXT, 2):
            answer = self.punch("check_in")
            self.assertEqual(answer.status_code, 400)
            self.assertIn(b"Punch Out of your Mar 10 shift first", answer.content)

    def test_past_sixteen_hours_a_forgotten_punch_out_does_not_lock_the_next_day(self):
        with self.at(EVENING, 9):
            self.punch("check_in")
        with self.at(NEXT, 9):
            data = self.screen()
            self.assertEqual((data["can_check_out"], data["can_check_in"], data["blocked"]),
                             (False, True, ""))
            # The old shift is too old to close from the phone; HR sets it.
            self.assertEqual(self.punch("check_out").status_code, 400)
            self.assertEqual(self.punch("check_in").status_code, 200)
        self.assertEqual(EmployeeGpsAttendance.objects.filter(check_out_at__isnull=True).count(), 2)
        self.assertEqual(EmployeeGpsAttendance.objects.get(date=NEXT).check_out_at, None)

    def test_the_setting_can_keep_the_old_block(self):
        settings = TrackingSettings.get_solo()
        settings.block_punch_in_after_missed_out = True
        settings.save()
        with self.at(EVENING, 9):
            self.punch("check_in")
        with self.at(NEXT, 9):
            data = self.screen()
            self.assertEqual((data["can_check_out"], data["can_check_in"]), (False, False))
            self.assertIn("You never checked out on Mar 10", data["blocked"])
            answer = self.punch("check_in")
            self.assertEqual(answer.status_code, 400)
            self.assertIn(b"You never checked out on Mar 10", answer.content)
            self.client.force_login(self.user)
            self.assertContains(self.client.get("/self-attendance/"), "Punch Out missed")

    def test_the_setting_is_in_the_tracking_settings_answer(self):
        self.assertIs(TrackingSettings.get_solo().block_punch_in_after_missed_out, False)

    def test_the_web_page_offers_the_punch_out(self):
        with self.at(EVENING, 22, 30):
            self.punch("check_in")
        with self.at(NEXT, 9):
            self.client.force_login(self.user)
            page = self.client.get("/self-attendance/")
            self.assertContains(page, 'id="sa-checkin-btn" disabled')
            self.assertNotContains(page, 'id="sa-checkout-btn" disabled')
