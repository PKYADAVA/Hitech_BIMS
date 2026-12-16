# pylint: disable=no-member
"""BIMS stays closed until Punch In, for the people HR ticks: website and phone."""
import json
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from hr.models import Attendance, EmployeeLeave, LeaveSelectedDate
from tracking.models import AppTrackingSettings, EmployeeGpsAttendance
from tracking.services import punch_gate
from user.models import GroupAccessProfile

from .test_website_punch import PHONE, Base

PAGE = {"HTTP_ACCEPT": "text/html"}


class GateBase(Base):
    def tick(self, on=True):
        AppTrackingSettings.get_solo().gate_employees.set([self.employee] if on else [])

    def home(self):
        return self.client.get(reverse("home"), **PAGE)

    def phone_get(self, path, **extra):
        return self.client.get(path, **self.phone, **extra)


class WhoIsHeldTests(GateBase):
    def test_nobody_is_held_until_ticked(self):
        self.assertFalse(punch_gate.must_punch_in(self.user))

    def test_a_ticked_person_is_held_until_they_punch_in(self):
        self.tick()
        self.assertTrue(punch_gate.must_punch_in(self.user))
        self.assertEqual(self.on_phone("check_in").status_code, 200)
        self.assertFalse(punch_gate.must_punch_in(self.user))

    def test_punching_out_does_not_shut_it_again(self):
        self.tick()
        self.on_phone("check_in")
        self.on_phone("check_out")
        self.assertFalse(punch_gate.must_punch_in(self.user))

    def test_admins_are_never_held(self):
        self.tick()
        self.user.is_superuser = True
        self.user.save()
        self.assertFalse(punch_gate.must_punch_in(self.user))

    def test_an_admin_role_is_never_held(self):
        self.tick()
        GroupAccessProfile.objects.create(group=self.user.groups.get(), access_type="admin")
        self.assertFalse(punch_gate.must_punch_in(self.user))

    def test_someone_who_cannot_open_my_attendance_is_not_locked_out(self):
        self.tick()
        self.user.groups.get().tab_permissions.all().delete()
        self.user.groups.get().tab_permissions.create(tab_code="items", can_view=True)
        self.assertFalse(punch_gate.must_punch_in(self.user))

    def test_approved_leave_opens_the_day(self):
        self.tick()
        leave = EmployeeLeave.objects.create(employee=self.employee, status="Pending")
        LeaveSelectedDate.objects.create(leave_request=leave, date=timezone.localdate())
        self.assertTrue(punch_gate.must_punch_in(self.user))
        leave.status = "Approved"
        leave.save()
        self.assertFalse(punch_gate.must_punch_in(self.user))

    def test_a_day_hr_marked_by_hand_opens_it_unless_absent(self):
        self.tick()
        record = Attendance.objects.create(
            employee=self.employee, date=timezone.localdate(), status="Absent")
        self.assertTrue(punch_gate.must_punch_in(self.user))
        record.status = "Present"
        record.save()
        self.assertFalse(punch_gate.must_punch_in(self.user))

    def test_yesterdays_punch_does_not_open_today(self):
        self.tick()
        then = timezone.now() - timedelta(days=1)
        EmployeeGpsAttendance.objects.create(
            employee=self.employee, date=timezone.localdate(then), check_in_at=then,
            check_out_at=then)
        self.assertTrue(punch_gate.must_punch_in(self.user))


    def test_a_shift_just_punched_out_leaves_time_to_finish_entries(self):
        self.tick()
        now = timezone.now()
        record = EmployeeGpsAttendance.objects.create(
            employee=self.employee, date=timezone.localdate() - timedelta(days=1),
            check_in_at=now - timedelta(hours=9), check_out_at=now - timedelta(hours=1))
        self.assertFalse(punch_gate.must_punch_in(self.user))
        record.check_out_at = now - timedelta(hours=5)
        record.save()
        self.assertTrue(punch_gate.must_punch_in(self.user))


class WebsiteTests(GateBase):
    def test_a_page_leads_to_my_attendance(self):
        self.tick()
        answer = self.home()
        self.assertRedirects(answer, reverse("self_attendance"), fetch_redirect_response=False)
        page = self.client.get(reverse("self_attendance"), **PAGE)
        self.assertContains(page, "<span>Punch in to use BIMS.</span>")

    def test_a_request_behind_a_page_is_refused(self):
        self.tick()
        answer = self.client.get(reverse("home"), HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(answer.status_code, 403)

    def test_punch_in_and_log_out_stay_open(self):
        self.tick()
        self.assertEqual(self.web("self_attendance_check_in").status_code, 200)
        self.assertEqual(self.home().status_code, 200)
        self.assertNotEqual(self.client.post(reverse("logout")).status_code, 403)

    def test_everyone_else_is_untouched(self):
        self.tick(on=False)
        self.assertEqual(self.home().status_code, 200)


class PhoneTests(GateBase):
    def test_other_screens_are_refused_and_the_punch_is_not(self):
        self.tick()
        refused = self.phone_get("/api/v1/dashboard-panels")
        self.assertEqual(refused.status_code, 403)
        self.assertEqual(refused.json()["error"]["code"], "punch_in_required")
        mine = self.phone_get(PHONE)
        self.assertEqual(mine.status_code, 200)
        self.assertTrue(mine.json()["data"]["punch_required"])
        self.assertEqual(self.phone_get("/api/v1/auth/permissions").status_code, 200)
        self.assertEqual(self.on_phone("check_in").status_code, 200)
        self.assertFalse(self.phone_get(PHONE).json()["data"]["punch_required"])
        self.assertNotEqual(self.phone_get("/api/v1/dashboard-panels").status_code, 403)

    def test_an_entry_saved_earlier_still_arrives(self):
        self.tick()
        answer = self.phone_get("/api/v1/dashboard-panels", HTTP_X_SYNC_ORIGIN="offline-queue")
        self.assertNotEqual(answer.status_code, 403)


class SettingPageTests(GateBase):
    def test_hr_ticks_who_it_applies_to(self):
        boss = self.client_class()
        self.user.is_superuser = True
        self.user.save()
        boss.force_login(self.user)
        url = reverse("api_tracking_app_tracking")
        answer = boss.post(url, json.dumps({
            "enabled": False, "employee_ids": [], "gate_ids": [self.employee.pk]}),
            content_type="application/json")
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertTrue(answer.json()["employees"][0]["punch_gate"])
        self.assertTrue(AppTrackingSettings.get_solo().gate_employees.filter(
            pk=self.employee.pk).exists())
