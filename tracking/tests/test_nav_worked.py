# pylint: disable=no-member
"""The time worked today, shown on the top bar of every page."""
from datetime import date, datetime, time as dt_time, timedelta
from unittest import mock

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.utils import timezone

from hr.models import Employee
from tracking.models import EmployeeGpsAttendance
from user.models import GroupTabPermission

DAY = date(2026, 3, 10)


def moment(hour, minute=0):
    return timezone.make_aware(datetime.combine(DAY, dt_time(hour, minute)))


class NavWorkedTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("clock", password="x")
        group = Group.objects.create(name="Staff")
        self.user.groups.add(group)
        self.employee = Employee.objects.create(full_name="Clock", user=self.user)
        GroupTabPermission.objects.create(group=group, tab_code="self_attendance", can_view=True)
        self.client.force_login(self.user)

    def page(self, when):
        with mock.patch("django.utils.timezone.now", return_value=when):
            return self.client.get("/self-attendance/")

    def test_nothing_before_punching_in(self):
        self.assertNotContains(self.page(moment(9)), 'id="navWorked"')

    def test_running_clock_starts_from_the_time_worked_so_far(self):
        EmployeeGpsAttendance.objects.create(employee=self.employee, date=DAY, check_in_at=moment(9))
        page = self.page(moment(11, 30))
        self.assertContains(page, 'id="navWorked"')
        self.assertContains(page, 'data-ms="%d"' % (150 * 60 * 1000))
        self.assertContains(page, 'data-running="1"')

    def test_stands_still_after_punching_out_and_leaves_breaks_out(self):
        record = EmployeeGpsAttendance.objects.create(
            employee=self.employee, date=DAY, check_in_at=moment(9), check_out_at=moment(17))
        record.breaks.create(out_at=moment(12), in_at=moment(13))
        page = self.page(moment(18))
        self.assertContains(page, 'data-ms="%d"' % (7 * 3600 * 1000))
        self.assertContains(page, 'data-running="0"')
