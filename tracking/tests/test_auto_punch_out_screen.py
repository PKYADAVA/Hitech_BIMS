# pylint: disable=no-member
"""What the person sees when the day is about to be closed by itself, and answering "still working"."""
from datetime import date, datetime, time as dt_time, timedelta
from unittest import mock

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

from hr.models import Employee
from tracking.models import EmployeeGpsAttendance, TrackingSettings
from user.models import GroupTabPermission

DAY = date(2026, 3, 10)


def moment(day, hour, minute=0):
    return timezone.make_aware(datetime.combine(day, dt_time(hour, minute)))


class StillWorkingTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("onduty", password="x")
        group = Group.objects.create(name="Staff")
        self.user.groups.add(group)
        self.employee = Employee.objects.create(full_name="On Duty", user=self.user)
        GroupTabPermission.objects.create(
            group=group, tab_code="self_attendance", can_view=True, can_add=True, can_edit=True)
        rules = TrackingSettings.get_solo()
        rules.auto_punch_out_enabled = True
        rules.save()
        self.record = EmployeeGpsAttendance.objects.create(
            employee=self.employee, date=DAY, check_in_at=moment(DAY, 9))

    def headers(self):
        return {"HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(self.user)}"}

    def at(self, when):
        return mock.patch("django.utils.timezone.now", return_value=when)

    def screen(self):
        return self.client.get("/api/v1/hr/my-attendance", **self.headers()).json()["data"]

    def warn(self):
        """The day is told at 00:35, 25 minutes before the 16 hours are up."""
        self.record.auto_close_warned_at = moment(DAY + timedelta(days=1), 0, 35)
        self.record.save()

    def test_no_notice_until_the_person_has_been_told(self):
        with self.at(moment(DAY, 12)):
            self.assertEqual(self.screen()["auto_punch_out"], {})

    def test_the_notice_says_when_the_day_closes(self):
        self.warn()
        with self.at(moment(DAY + timedelta(days=1), 0, 40)):
            data = self.screen()
        self.assertEqual(data["auto_punch_out"]["closes_display"], "01:05 AM")  # 9:00 + 16 h

    def test_no_notice_when_the_setting_is_off(self):
        self.warn()
        rules = TrackingSettings.get_solo()
        rules.auto_punch_out_enabled = False
        rules.save()
        with self.at(moment(DAY + timedelta(days=1), 0, 40)):
            self.assertEqual(self.screen()["auto_punch_out"], {})

    def test_still_working_keeps_the_day_open_and_clears_the_notice(self):
        self.warn()
        now = moment(DAY + timedelta(days=1), 0, 40)
        with self.at(now):
            answer = self.client.post("/api/v1/hr/my-attendance/still-working", **self.headers())
            self.assertEqual(answer.status_code, 200)
            self.assertEqual(self.screen()["auto_punch_out"], {})
        self.record.refresh_from_db()
        self.assertEqual(self.record.still_working_at, now)
        self.assertIsNone(self.record.auto_close_warned_at)
        self.assertIsNone(self.record.check_out_at)

    def test_still_working_needs_an_open_day(self):
        self.record.check_out_at = moment(DAY, 17)
        self.record.save()
        with self.at(moment(DAY, 18)):
            answer = self.client.post("/api/v1/hr/my-attendance/still-working", **self.headers())
        self.assertEqual(answer.status_code, 400)

    def test_the_web_page_shows_the_question_and_the_button_answers_it(self):
        self.warn()
        self.client.force_login(self.user)
        with self.at(moment(DAY + timedelta(days=1), 0, 40)):
            page = self.client.get("/self-attendance/")
            self.assertContains(page, 'id="sa-still-working-btn"')
            self.assertContains(page, "01:05 AM")
            answer = self.client.post("/self-attendance/still-working/")
            self.assertEqual(answer.status_code, 200)
            self.assertNotContains(self.client.get("/self-attendance/"), 'id="sa-still-working-btn"')
