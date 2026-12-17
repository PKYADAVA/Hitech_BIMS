"""The website refused location: who is shown the box, and whose phone is told."""
from unittest import mock

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from hr.models import Attendance, Employee
from notification.models import DeviceToken
from tracking.models import AppTrackingSettings, EmployeeGpsAttendance, TrackingSettings
from user.models import GroupTabPermission

PUSH = "tracking.services.location_notice.send_push"


class LocationNoticeTests(TestCase):
    def setUp(self):
        group = Group.objects.create(name="Field staff")
        GroupTabPermission.objects.update_or_create(
            group=group, tab_code="self_attendance", defaults={"can_view": True})
        self.user = User.objects.create_user("worker", password="x")
        self.user.groups.add(group)
        self.employee = Employee.objects.create(user=self.user, full_name="Worker")
        DeviceToken.objects.create(user=self.user, token="ExponentPushToken[a]")
        self.client.force_login(self.user)

    def refused(self, punching=True):
        return self.client.post(reverse("self_attendance_location_blocked"),
                                {"punch": "1"} if punching else {}).json()

    def test_every_refused_punch_in_shows_the_box_and_tells_the_phone(self):
        with mock.patch(PUSH, return_value={"sent": 1}) as push:
            self.assertEqual(self.refused(), {"popup": True, "notified": True})
            self.assertEqual(self.refused(), {"popup": True, "notified": True})
        self.assertEqual(push.call_count, 2)
        self.assertEqual(push.call_args.args[0], ["ExponentPushToken[a]"])

    def test_opening_a_page_shows_the_box_once_a_sign_in_and_tells_nobody(self):
        with mock.patch(PUSH) as push:
            self.assertEqual(self.refused(punching=False), {"popup": True, "notified": False})
            self.assertFalse(self.refused(punching=False)["popup"])
            self.client.logout()
            self.client.force_login(self.user)
            self.assertTrue(self.refused(punching=False)["popup"])
        push.assert_not_called()

    def test_nothing_sent_is_not_claimed(self):
        with mock.patch(PUSH, return_value={"sent": 0}):
            self.assertEqual(self.refused(), {"popup": True, "notified": False})

    def quiet(self):
        with mock.patch(PUSH) as push:
            self.assertEqual(self.refused(), {"popup": False, "notified": False})
        push.assert_not_called()

    def test_not_an_admin(self):
        self.user.is_superuser = True
        self.user.save()
        self.quiet()

    def test_not_once_punched_in(self):
        EmployeeGpsAttendance.objects.create(
            employee=self.employee, date=timezone.localdate(), check_in_at=timezone.now())
        self.quiet()

    def test_not_a_day_hr_has_marked(self):
        Attendance.objects.create(employee=self.employee, date=timezone.localdate(), status="Present")
        self.quiet()

    def test_not_someone_who_punches_in_on_the_phone(self):
        TrackingSettings.objects.update_or_create(pk=1, defaults={"enabled": True})
        config = AppTrackingSettings.get_solo()
        config.enabled = True
        config.save()
        config.employees.add(self.employee)
        self.quiet()

    def test_not_an_administrator_viewing_as_the_person(self):
        session = self.client.session
        session["impersonator_id"] = 999
        session.save()
        with mock.patch(PUSH) as push:
            self.client.post(reverse("self_attendance_location_blocked"))
        push.assert_not_called()

    def test_open_to_a_person_held_until_punch_in(self):
        AppTrackingSettings.get_solo().gate_employees.add(self.employee)
        with mock.patch(PUSH, return_value={"sent": 1}):
            self.assertTrue(self.refused()["popup"])

    def test_get_is_refused(self):
        self.assertEqual(self.client.get(reverse("self_attendance_location_blocked")).status_code, 405)

    def test_the_page_carries_the_script(self):
        page = self.client.get(reverse("self_attendance"))
        self.assertContains(page, "js/location_notice.js")
