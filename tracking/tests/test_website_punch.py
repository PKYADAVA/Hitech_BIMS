# pylint: disable=no-member
"""Where a person punches in: the phone, when their route is recorded there.

The website turns that Punch In away (the phone starts the recording itself);
everyone else punches in on the website as before, and either side's punch
shows on the other."""
from django.contrib.auth.models import Group, User
from django.test import RequestFactory, TestCase
from django.urls import reverse
from rest_framework_simplejwt.tokens import AccessToken

from hr.context_processors import self_attendance_status
from hr.models import Employee
from tracking.models import (
    AppTrackingSettings,
    EmployeeGpsAttendance,
    EmployeeProviderMapping,
    TrackingProvider,
    TrackingSettings,
)
from user.models import GroupTabPermission

PHONE = "/api/v1/hr/my-attendance"
STATUS = "/api/v1/tracking/app-status"
FIX = {"latitude": "12.9", "longitude": "77.6"}


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("worker", password="x")
        group = Group.objects.create(name="Staff")
        self.user.groups.add(group)
        GroupTabPermission.objects.create(group=group, tab_code="self_attendance", can_view=True)
        self.employee = Employee.objects.create(full_name="A Kumar", user=self.user)
        self.phone = {"HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(self.user)}"}
        self.client.force_login(self.user)

    def record_route(self, on=True):
        module = TrackingSettings.get_solo()
        module.enabled = on
        module.save()
        config = AppTrackingSettings.get_solo()
        config.enabled = on
        config.save()
        config.employees.set([self.employee] if on else [])

    def web(self, name):
        return self.client.post(reverse(name), FIX)

    def on_phone(self, event):
        return self.client.post(f"{PHONE}/{event}", FIX, **self.phone)

    def today_on_phone(self):
        answer = self.client.get(PHONE, **self.phone)
        self.assertEqual(answer.status_code, 200, answer.content)
        return answer.json()["data"]["today"]

    def tracking(self):
        return self.client.get(STATUS, **self.phone).json()["data"]

    def website_bar(self):
        request = RequestFactory().get("/")
        request.user = self.user
        return self_attendance_status(request)


class WhereToPunchInTests(Base):
    def test_a_recorded_person_is_turned_away_on_the_website(self):
        self.record_route()
        answer = self.web("self_attendance_check_in")
        self.assertEqual(answer.status_code, 400)
        self.assertEqual(answer.json()["error"], "Punch in from the BIMS phone app.")
        self.assertFalse(EmployeeGpsAttendance.objects.exists())

    def test_a_recorded_person_punches_in_on_the_phone(self):
        self.record_route()
        self.assertEqual(self.on_phone("check_in").status_code, 200)
        self.assertTrue(self.tracking()["track"])

    def test_a_recorded_person_punches_out_on_the_phone_too(self):
        self.record_route()
        self.on_phone("check_in")
        answer = self.web("self_attendance_check_out")
        self.assertEqual(answer.status_code, 400)
        self.assertEqual(answer.json()["error"], "Punch out from the BIMS phone app.")
        self.assertTrue(self.tracking()["track"])
        self.assertEqual(self.on_phone("check_out").status_code, 200)
        self.assertFalse(self.tracking()["track"])

    def test_someone_allowed_to_punch_out_on_the_website_does_so_there(self):
        self.record_route()
        AppTrackingSettings.get_solo().web_punch_out_employees.set([self.employee])
        self.on_phone("check_in")
        self.assertEqual(self.web("self_attendance_check_out").status_code, 200)

    def test_punch_in_and_punch_out_are_allowed_separately(self):
        self.record_route()
        settings = AppTrackingSettings.get_solo()
        settings.web_punch_employees.set([self.employee])  # in on the website, out on the phone
        self.assertEqual(self.web("self_attendance_check_in").status_code, 200)
        answer = self.web("self_attendance_check_out")
        self.assertEqual((answer.status_code, answer.json()["error"]),
                         (400, "Punch out from the BIMS phone app."))
        settings.web_punch_employees.set([])
        settings.web_punch_out_employees.set([self.employee])  # in on the phone, out on the website
        self.assertEqual(self.web("self_attendance_check_out").status_code, 200)

    def test_anyone_not_recorded_punches_in_on_the_website(self):
        self.record_route(on=False)
        self.assertEqual(self.web("self_attendance_check_in").status_code, 200)

    def test_a_person_the_provider_tracks_punches_in_on_the_website(self):
        self.record_route()
        provider = TrackingProvider.objects.create(name="Vendor", api_url="https://example.invalid")
        EmployeeProviderMapping.objects.create(provider=provider, employee=self.employee, external_id="EM1")
        self.assertEqual(self.web("self_attendance_check_in").status_code, 200)


class PageTests(Base):
    def test_my_attendance_says_where_to_punch_in(self):
        self.record_route()
        page = self.client.get(reverse("self_attendance")).content.decode()
        self.assertIn("Punch in from the BIMS phone app", page)
        self.assertRegex(page, r'id="sa-checkin-btn"[^>]*disabled')

    def test_my_attendance_says_where_to_punch_out(self):
        self.record_route()
        self.on_phone("check_in")
        page = self.client.get(reverse("self_attendance")).content.decode()
        self.assertIn("Punch out from the BIMS phone app", page)
        self.assertRegex(page, r'id="sa-checkout-btn"[^>]*disabled')

    def test_my_attendance_is_unchanged_for_everyone_else(self):
        self.record_route(on=False)
        page = self.client.get(reverse("self_attendance")).content.decode()
        self.assertNotIn("Punch in from the BIMS phone app", page)
        self.assertNotRegex(page, r'id="sa-checkin-btn"[^>]*disabled')

    def test_the_top_bar_button_is_off_for_a_recorded_person(self):
        self.record_route()
        self.assertTrue(self.website_bar()["nav_route_from_app"])
        self.record_route(on=False)
        self.assertFalse(self.website_bar()["nav_route_from_app"])


class WebAndPhoneAgreeTests(Base):
    """One attendance, two doors: what is punched on either shows on the other."""

    def test_a_website_punch_in_shows_on_the_phone(self):
        self.record_route(on=False)
        self.assertEqual(self.web("self_attendance_check_in").status_code, 200)
        today = self.today_on_phone()
        self.assertTrue(today["check_in_at"])
        self.assertFalse(today["check_out_at"])
        self.assertTrue(today["since"])

    def test_a_phone_punch_in_shows_on_the_website_bar(self):
        self.record_route()
        self.assertEqual(self.on_phone("check_in").status_code, 200)
        record = self.website_bar()["nav_attendance"]
        self.assertIsNotNone(record.check_in_at)
        self.assertIsNone(record.check_out_at)

    def test_a_punch_out_on_the_phone_closes_it_on_both(self):
        self.record_route()
        self.on_phone("check_in")
        self.assertEqual(self.on_phone("check_out").status_code, 200)
        today = self.today_on_phone()
        self.assertTrue(today["check_out_at"])
        self.assertFalse(today["since"])
        self.assertFalse(self.tracking()["track"])
        self.assertIsNotNone(self.website_bar()["nav_attendance"].check_out_at)

    def test_a_punch_out_on_the_website_closes_it_on_the_phone(self):
        self.record_route(on=False)
        self.web("self_attendance_check_in")
        self.assertEqual(self.web("self_attendance_check_out").status_code, 200)
        today = self.today_on_phone()
        self.assertTrue(today["check_out_at"])
        self.assertFalse(today["since"])


class HrAllowanceTests(Base):
    """HR may let one recorded person punch in on the website as well."""

    def test_an_allowed_person_punches_in_on_the_website(self):
        self.record_route()
        AppTrackingSettings.get_solo().web_punch_employees.set([self.employee])
        self.assertEqual(self.web("self_attendance_check_in").status_code, 200)
        self.assertFalse(self.website_bar()["nav_route_from_app"])
        self.assertTrue(self.tracking()["track"])  # still recorded, from the phone

    def test_hr_sets_the_allowance_on_the_settings_screen(self):
        import json

        self.record_route()
        User.objects.filter(pk=self.user.pk).update(is_superuser=True)
        self.client.force_login(User.objects.get(pk=self.user.pk))
        url = reverse("api_tracking_app_tracking")
        body = {"enabled": True, "employee_ids": [self.employee.pk], "web_punch_ids": [self.employee.pk]}
        answer = self.client.post(url, json.dumps(body), content_type="application/json")
        self.assertEqual(answer.status_code, 200, answer.content)
        row = next(r for r in answer.json()["employees"] if r["id"] == self.employee.pk)
        self.assertTrue(row["web_punch"])
        # A page saving without the list leaves what was set.
        del body["web_punch_ids"]
        self.client.post(url, json.dumps(body), content_type="application/json")
        self.assertEqual(AppTrackingSettings.get_solo().web_punch_employees.count(), 1)

    def test_hr_sets_the_punch_out_allowance_on_its_own(self):
        import json

        self.record_route()
        User.objects.filter(pk=self.user.pk).update(is_superuser=True)
        self.client.force_login(User.objects.get(pk=self.user.pk))
        url = reverse("api_tracking_app_tracking")
        body = {"enabled": True, "employee_ids": [self.employee.pk], "web_punch_out_ids": [self.employee.pk]}
        answer = self.client.post(url, json.dumps(body), content_type="application/json")
        self.assertEqual(answer.status_code, 200, answer.content)
        row = next(r for r in answer.json()["employees"] if r["id"] == self.employee.pk)
        self.assertTrue(row["web_punch_out"])
        self.assertFalse(row["web_punch"])
        self.assertEqual(AppTrackingSettings.get_solo().web_punch_employees.count(), 0)
