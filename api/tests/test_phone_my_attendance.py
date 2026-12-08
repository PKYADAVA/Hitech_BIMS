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
        settings = TrackingSettings.get_solo()
        settings.selfie_required_for_attendance = required
        settings.save()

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

        self.assertEqual(self.punch("check_in").status_code, 400)
        self.assertEqual(self.punch("check_out").status_code, 200)
        self.assertFalse(self.read()["can_check_out"])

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
