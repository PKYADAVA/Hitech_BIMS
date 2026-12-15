"""A driver punches in before starting their own trip."""
import tempfile

from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

from hr.models import Employee, SupervisorTrip
from tracking.models import EmployeeGpsAttendance
from user.models import GroupTabPermission

PATH = "/api/v1/hr/trips/save"


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class TripNeedsPunchInTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("driver", password="x")
        self.group = Group.objects.create(name="Drivers")
        self.user.groups.add(self.group)
        self.employee = Employee.objects.create(full_name="D Singh", user=self.user)
        self.allow("supervisor_trip_report", can_view=True, can_add=True)
        self.allow("self_attendance", can_view=True)

    def allow(self, tab, **flags):
        GroupTabPermission.objects.update_or_create(group=self.group, tab_code=tab, defaults=flags)

    def start(self, **extra):
        photo = SimpleUploadedFile("s.jpg", b"\xff\xd8\xff\xe0" + b"0" * 32, content_type="image/jpeg")
        return self.client.post(
            PATH, {"date": timezone.localdate().isoformat(), "start_photo": photo,
                   "start_latitude": "26.43", "start_longitude": "82.53",
                   "start_odometer": "100", **extra},
            HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}")

    def punch_in(self, **extra):
        EmployeeGpsAttendance.objects.create(
            employee=self.employee, date=timezone.localdate(), check_in_at=timezone.now(), **extra)

    def test_refused_until_punched_in(self):
        answer = self.start()
        self.assertEqual(answer.status_code, 400, answer.content)
        self.assertIn(b"Punch In first", answer.content)
        self.assertFalse(SupervisorTrip.objects.exists())

        self.punch_in()
        self.assertEqual(self.start().status_code, 201)

    def test_a_start_that_arrives_after_punch_out_is_kept(self):
        self.punch_in(check_out_at=timezone.now())
        self.assertEqual(self.start().status_code, 201)

    def test_without_my_attendance_nobody_is_locked_out(self):
        self.allow("self_attendance", can_view=False)
        self.assertEqual(self.start().status_code, 201)
