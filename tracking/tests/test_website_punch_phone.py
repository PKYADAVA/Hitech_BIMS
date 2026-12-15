# pylint: disable=no-member
"""A Punch In or Out made on the website is told to the person's phone."""
from unittest import mock

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from hr.models import Employee
from notification.models import DeviceToken
from tracking.models import AppTrackingSettings, EmployeeProviderMapping, TrackingProvider, TrackingSettings
from user.models import GroupTabPermission

SEND = "tracking.services.app_tracking._send_in_background"
PHONE_PUNCH = "/api/v1/hr/my-attendance/check_in"


class WebsitePunchPhoneTests(TestCase):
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
        DeviceToken.objects.create(user=self.user, token="ExponentPushToken[abc]", platform="android")
        self.client.force_login(self.user)

    def punch(self, name):
        return self.client.post(reverse(name), {"latitude": "12.9", "longitude": "77.6"})

    def test_a_website_punch_in_messages_the_phone(self):
        with mock.patch(SEND) as send:
            answer = self.punch("self_attendance_check_in")
        self.assertEqual(answer.status_code, 200, answer.content)
        send.assert_called_once()
        tokens, title, body, data = send.call_args.args
        self.assertEqual(tokens, ["ExponentPushToken[abc]"])
        self.assertIn("Punched in", title)
        self.assertEqual(data, {"type": "attendance", "event": "check_in"})

    def test_a_website_punch_out_messages_the_phone(self):
        with mock.patch(SEND) as send:
            self.punch("self_attendance_check_in")
            send.reset_mock()
            answer = self.punch("self_attendance_check_out")
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(send.call_args.args[3], {"type": "attendance", "event": "check_out"})

    def test_a_refused_punch_sends_nothing(self):
        with mock.patch(SEND) as send:
            answer = self.punch("self_attendance_check_out")  # not punched in
        self.assertEqual(answer.status_code, 400)
        send.assert_not_called()

    def test_nobody_is_told_whose_route_is_not_recorded(self):
        AppTrackingSettings.get_solo().employees.clear()
        with mock.patch(SEND) as send:
            answer = self.punch("self_attendance_check_in")
        self.assertEqual(answer.status_code, 200, answer.content)
        send.assert_not_called()

    def test_nobody_is_told_while_the_provider_tracks_them(self):
        provider = TrackingProvider.objects.create(name="Vendor", api_url="https://example.invalid")
        EmployeeProviderMapping.objects.create(provider=provider, employee=self.employee, external_id="EM1")
        with mock.patch(SEND) as send:
            self.punch("self_attendance_check_in")
        send.assert_not_called()

    def test_a_person_with_no_phone_registered_is_not_a_problem(self):
        DeviceToken.objects.all().delete()
        with mock.patch(SEND) as send:
            answer = self.punch("self_attendance_check_in")
        self.assertEqual(answer.status_code, 200, answer.content)
        send.assert_not_called()

    def test_a_message_that_fails_never_spoils_the_punch(self):
        with mock.patch(SEND, side_effect=RuntimeError("down")):
            answer = self.punch("self_attendance_check_in")
        self.assertEqual(answer.status_code, 200, answer.content)

    def test_a_punch_from_the_phone_is_not_messaged_back(self):
        from rest_framework_simplejwt.tokens import AccessToken

        with mock.patch(SEND) as send:
            answer = self.client.post(
                PHONE_PUNCH, {"latitude": "12.9", "longitude": "77.6"},
                HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}")
        self.assertEqual(answer.status_code, 200, answer.content)
        send.assert_not_called()
