"""Punch Out from Signed-in Devices, beside Sign Out."""
from django.utils import timezone

from hr.models import Employee
from security.models import SecurityLog
from tracking.models import EmployeeGpsAttendance

from .base import Base, Phone


class PunchOutFromSessionsTests(Base):
    def setUp(self):
        super().setUp()
        self.employee = Employee.objects.create(full_name="Asha Rao", user=self.asha)
        Phone("asha-phone").sign_in()
        self.record = EmployeeGpsAttendance.objects.create(
            employee=self.employee, date=timezone.localdate(), check_in_at=timezone.now())
        self.admin_phone = self.admin()

    def signed_in(self, username, *codes):
        self.staff(username, *codes)
        phone = Phone(f"{username}-phone")
        self.assertEqual(phone.sign_in(username).status_code, 200)
        return phone

    def punch_out(self, phone=None):
        return (phone or self.admin_phone).post("security/sessions/punch-out", {"user_id": self.asha.pk})

    def test_the_list_says_who_is_punched_in(self):
        rows = self.data(self.admin_phone.get("security/sessions"))["rows"]
        mine = next(r for r in rows if r["username"] == "asha")
        self.assertTrue(mine["on_duty"])
        self.assertFalse(next(r for r in rows if r["username"] == "owner")["on_duty"])

    def test_punch_out_closes_the_day_and_says_who(self):
        self.assertEqual(self.punch_out().status_code, 200)
        self.record.refresh_from_db()
        self.assertIsNotNone(self.record.check_out_at)
        self.assertFalse(self.record.remarks)
        log = SecurityLog.objects.filter(action="punch_out").get()
        self.assertEqual((log.affected_user, log.performed_by), (self.asha, self.owner))
        rows = self.data(self.admin_phone.get("security/sessions"))["rows"]
        self.assertFalse(next(r for r in rows if r["username"] == "asha")["on_duty"])

    def test_a_second_punch_out_is_refused(self):
        self.punch_out()
        self.assertEqual(self.punch_out().status_code, 400)

    def test_it_needs_the_right_to_sign_a_session_out(self):
        helper = self.signed_in("viewer", "sessions.view")
        self.assertEqual(self.punch_out(helper).status_code, 403)
        self.record.refresh_from_db()
        self.assertIsNone(self.record.check_out_at)
        allowed = self.signed_in("signer", "sessions.logout")
        self.assertEqual(self.punch_out(allowed).status_code, 200)


class RevokedPhoneMessageTests(Base):
    """What a signed-in phone is told when its device is revoked."""

    def revoked_message(self, allow):
        from .base import why
        phone = Phone("phone-1")
        phone.sign_in()
        self.policy(allow_device_reregistration=allow)
        self.decide("revoke", self.device())
        response = phone.get("auth/me")
        self.assertIn(response.status_code, (401, 403))
        return why(response)

    def test_told_to_ask_again_when_policy_allows(self):
        self.assertEqual(self.revoked_message(True),
                         "Access from this device was removed. Sign in again to ask for approval.")

    def test_told_to_ask_the_administrator_otherwise(self):
        self.assertEqual(self.revoked_message(False),
                         "Access from this device was removed. Ask your administrator.")
