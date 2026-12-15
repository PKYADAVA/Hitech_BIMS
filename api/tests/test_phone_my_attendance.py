"""The phone's My Attendance: one's own check-in, by the web page's rules."""
import tempfile

from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

from hr.models import Employee
from tracking.models import EmployeeGpsAttendance, TrackingSettings
from user.models import GroupTabPermission

PATH = "/api/v1/hr/my-attendance"


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class MyAttendanceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("worker", password="x")
        self.group = Group.objects.create(name="Staff")
        self.user.groups.add(self.group)
        self.employee = Employee.objects.create(full_name="A Kumar", user=self.user, branch_name="Akbarpur")
        self.grant(can_view=True)
        self.require_selfie(False)

    def grant(self, **flags):
        GroupTabPermission.objects.update_or_create(
            group=self.group, tab_code="self_attendance", defaults=flags)

    def require_selfie(self, required):
        self.selfie("mandatory" if required else "optional")

    def selfie(self, mode):
        settings = TrackingSettings.get_solo()
        settings.selfie_mode = mode
        settings.save()

    def photo(self):
        return SimpleUploadedFile("me.jpg", b"\xff\xd8\xff\xe0" + b"0" * 32, content_type="image/jpeg")

    def headers(self):
        return {"HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(self.user)}"}

    def read(self):
        answer = self.client.get(PATH, **self.headers())
        self.assertEqual(answer.status_code, 200, answer.content)
        return answer.json()["data"]

    def punch(self, event, **fields):
        body = {"latitude": "26.43", "longitude": "82.53", **fields}
        return self.client.post(f"{PATH}/{event}", body, **self.headers())

    def test_checking_in_and_out(self):
        before = self.read()
        self.assertTrue(before["can_check_in"])
        self.assertFalse(before["can_check_out"])
        self.assertEqual(before["today"]["status"], "Not Checked In")

        done = self.punch("check_in", attendance_type="field_duty", remarks="At the farm")
        self.assertEqual(done.status_code, 200, done.content)
        after = self.read()
        self.assertFalse(after["can_check_in"])
        self.assertTrue(after["can_check_out"])
        record = EmployeeGpsAttendance.objects.get(employee=self.employee, date=timezone.localdate())
        self.assertEqual(record.attendance_type, "field_duty")
        self.assertEqual(after["today"]["attendance_type"], "field_duty")  # shown as fixed

        self.assertEqual(self.punch("check_in").status_code, 400)
        self.assertEqual(self.punch("check_out").status_code, 200)
        self.assertFalse(self.read()["can_check_out"])

    def test_exact_times_for_counting_seconds(self):
        before = self.read()
        self.assertIsNone(before["today"]["check_in_at"])
        self.assertTrue(before["now"])
        self.punch("check_in")
        self.punch("check_out")
        record = EmployeeGpsAttendance.objects.get(employee=self.employee, date=timezone.localdate())
        today = self.read()["today"]
        self.assertEqual(today["check_in_at"], record.check_in_at.isoformat())
        self.assertEqual(today["check_out_at"], record.check_out_at.isoformat())

    def test_location_is_required(self):
        self.assertEqual(self.punch("check_in", latitude="").status_code, 400)
        self.assertFalse(EmployeeGpsAttendance.objects.exists())

    def test_the_selfie_rule_and_a_selfie_without_the_upload_right(self):
        self.require_selfie(True)
        self.assertTrue(self.read()["selfie_required"])
        self.assertEqual(self.punch("check_in").status_code, 400)
        self.grant(can_view=True, can_upload=False)
        photo = SimpleUploadedFile("me.jpg", b"\xff\xd8\xff\xe0" + b"0" * 32, content_type="image/jpeg")
        done = self.punch("check_in", photo=photo)
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual([p["label"] for p in self.read()["today"]["photos"]], ["Check In"])

    def test_an_optional_selfie_may_be_sent_or_left_out(self):
        self.selfie("optional")
        rule = self.read()
        self.assertEqual((rule["selfie_mode"], rule["selfie_required"]), ("optional", False))
        self.assertEqual(self.punch("check_in").status_code, 200)
        self.assertEqual(self.punch("check_out", photo=self.photo()).status_code, 200)
        self.assertEqual([p["label"] for p in self.read()["today"]["photos"]], ["Check Out"])

    def test_with_the_selfie_off_a_photo_sent_anyway_is_not_kept(self):
        self.selfie("off")
        self.assertEqual(self.read()["selfie_mode"], "off")
        self.assertEqual(self.punch("check_in", photo=self.photo()).status_code, 200)
        self.assertEqual(self.read()["today"]["photos"], [])

    def test_the_selfie_setting_is_saved_from_the_settings_screen(self):
        self.client.force_login(User.objects.create_superuser("boss", "boss@example.com", "x"))
        saved = self.client.post("/api/tracking/settings/", {"selfie_mode": "mandatory"},
                                 content_type="application/json")
        self.assertEqual(saved.status_code, 200, saved.content)
        self.assertEqual(saved.json()["selfie_mode"], "mandatory")
        self.assertTrue(TrackingSettings.get_solo().selfie_required_for_attendance)
        refused = self.client.post("/api/tracking/settings/", {"selfie_mode": "sometimes"},
                                   content_type="application/json")
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(TrackingSettings.get_solo().selfie_mode, "mandatory")

    def test_the_web_page_follows_the_selfie_setting(self):
        self.client.force_login(self.user)
        for mode in ("off", "optional", "mandatory"):
            self.selfie(mode)
            page = self.client.get("/self-attendance/")
            self.assertContains(page, f'const SELFIE_MODE = "{mode}";')
            self.assertContains(page, f'data-selfie="{mode}"')

    def test_without_view_there_is_no_screen_and_no_punch(self):
        self.grant(can_view=False)
        GroupTabPermission.objects.create(group=self.group, tab_code="items", can_view=True)
        self.assertEqual(self.client.get(PATH, **self.headers()).status_code, 403)
        self.assertEqual(self.punch("check_in").status_code, 403)
        self.assertFalse(EmployeeGpsAttendance.objects.exists())

    def test_a_login_with_no_employee_is_told_so(self):
        self.employee.user = None
        self.employee.save()
        self.user = User.objects.get(pk=self.user.pk)
        self.assertTrue(self.read()["no_employee"])
        self.assertEqual(self.punch("check_in").status_code, 400)

    def test_an_unknown_action_is_not_a_punch(self):
        self.assertEqual(self.punch("delete").status_code, 404)

    def test_the_web_page_still_draws(self):
        self.client.force_login(self.user)
        page = self.client.get("/self-attendance/")
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "A Kumar")
        self.assertContains(page, "Monthly Present Rate")
