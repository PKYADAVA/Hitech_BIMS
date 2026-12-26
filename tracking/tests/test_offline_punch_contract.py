# pylint: disable=no-member
"""What the phone relies on before it deletes a Punch Out it kept
(mobile/src/attendance/pendingPunch.ts, confirmsPunchOut).  Changing the reply's
shape, or how a repeat is answered, strands or duplicates punches."""
import json
from datetime import datetime, timedelta, timezone as dt_timezone
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import override_settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from api.models import IdempotencyRecord
from hr.models import Employee
from tracking.models import (
    EmployeeGeofence, EmployeeGpsAttendance, PunchPlaceRule, TrackingSettings,
)
from user.models import GroupTabPermission

from . import test_shift_events as shift

PUNCH_IN = "/api/v1/hr/my-attendance/check_in"
PUNCH_OUT = shift.PUNCH
WHERE = {"latitude": "26.43", "longitude": "82.53"}


class OfflinePunchContractTests(shift.ShiftBase):
    def setUp(self):
        super().setUp()
        self.pin_clock()   # the shift below must sit inside one local day at any hour
        self.select()
        self.start = timezone.now() - timedelta(hours=3)
        self.record = self.check_in()
        config = TrackingSettings.get_solo()
        config.selfie_mode = "optional"
        config.save()
        self.made = timezone.now() - timedelta(hours=1)

    def punch_out(self, made, user=None, expect=200):
        answer = self.client.post(PUNCH_OUT, {**WHERE, "occurred_at": made.isoformat()},
                                  **self.headers(user))
        self.assertEqual(answer.status_code, expect, answer.content)
        return json.loads(answer.content)

    def assert_confirms(self, body, made):
        self.assertIs(body["success"], True)
        local = timezone.localtime(made)
        self.assertEqual(
            {key: body["data"][key] for key in ("message", "time", "date")},
            {"message": "Checked out.", "time": local.strftime("%I:%M %p"),
             "date": local.strftime("%d %b %Y")})

    def test_the_reply_names_the_minute_of_the_punch(self):
        self.assert_confirms(self.punch_out(self.made), self.made)

    def test_a_repeat_is_answered_the_same_and_adds_nothing(self):
        first = self.punch_out(self.made)
        self.record.refresh_from_db()
        saved = (self.record.check_out_at, self.record.remarks)
        for _ in range(3):
            again = self.punch_out(self.made)
            self.assert_confirms(again, self.made)
            self.assertEqual(again["data"]["time"], first["data"]["time"])
        self.record.refresh_from_db()
        self.assertEqual((self.record.check_out_at, self.record.remarks), saved)
        self.assertEqual(EmployeeGpsAttendance.objects.count(), 1)
        self.assertEqual(self.record.breaks.count(), 0)

    def test_a_repeat_after_punching_in_again_leaves_the_new_spell_open(self):
        self.punch_out(self.made)
        self.assertEqual(self.client.post(PUNCH_IN, WHERE, **self.headers()).status_code, 200)
        self.assert_confirms(self.punch_out(self.made), self.made)
        self.record.refresh_from_db()
        self.assertIsNone(self.record.check_out_at)
        self.assertEqual(self.record.breaks.count(), 1)

    def test_a_clock_a_little_ahead_is_answered_with_an_earlier_time_within_five_minutes(self):
        made = timezone.now() + timedelta(minutes=3)
        for _ in range(2):
            data = self.punch_out(made)["data"]
            times = {timezone.localtime(made - timedelta(minutes=back)).strftime("%I:%M %p")
                     for back in range(6)}
            self.assertIn(data["time"], times)

    def test_it_closes_only_the_senders_own_shift(self):
        other = User.objects.create_user("other", password="x")
        other.groups.add(self.group)
        Employee.objects.create(full_name="Someone Else", user=other)
        body = self.punch_out(self.made, user=other, expect=400)
        self.assertIs(body["success"], False)
        self.record.refresh_from_db()
        self.assertIsNone(self.record.check_out_at)

    def test_a_refusal_is_a_400_validation_error(self):
        body = self.punch_out(timezone.now() - timedelta(days=8), expect=400)
        self.assertIs(body["success"], False)
        self.assertEqual(body["error"]["code"], "validation_error")

    def test_no_right_to_attendance_is_a_403(self):
        # A group with no rows at all is unrestricted, so the tick is what is taken away.
        GroupTabPermission.objects.update(can_view=False)
        body = self.punch_out(self.made, expect=403)
        self.assertEqual(body["error"]["code"], "permission_denied")
        self.record.refresh_from_db()
        self.assertIsNone(self.record.check_out_at)

    # -- who and what the reply names ------------------------------------

    def send(self, ref=None, expect=200, user=None, **body):
        extra = {"HTTP_IDEMPOTENCY_KEY": ref} if ref else {}
        answer = self.client.post(PUNCH_OUT, {**WHERE, **body}, **self.headers(user), **extra)
        self.assertEqual(answer.status_code, expect, answer.content)
        return answer

    def assert_names(self, data, ref):
        self.record.refresh_from_db()
        self.assertEqual(
            (data["user"], data["employee_id"], data["attendance_id"], data["punch_ref"]),
            (str(self.user.pk), self.record.employee_id, self.record.pk, ref))
        at = parse_datetime(data["check_out_at"])
        self.assertIsNotNone(at.utcoffset())
        return at

    def test_an_online_punch_names_the_person_the_record_and_the_request(self):
        before = timezone.now()
        data = self.send("punch-out-1").json()["data"]
        at = self.assert_names(data, "punch-out-1")
        self.assertEqual(at, self.record.check_out_at)
        self.assertGreaterEqual(at, before)
        # Stamped here, as a punch made on the spot: no note of it being late.
        self.assertNotIn("offline", self.record.remarks)

    def test_a_lost_reply_and_a_retry_leave_one_record(self):
        tapped = timezone.now()
        first = self.send("punch-out-1")
        self.record.refresh_from_db()
        saved = (self.record.check_out_at, self.record.remarks)
        # The phone never saw that reply: it asks again, now saying when.
        again = self.send("punch-out-1", occurred_at=tapped.isoformat())
        self.assertEqual(again["Idempotent-Replay"], "true")
        self.assertEqual(again.json(), first.json())
        self.record.refresh_from_db()
        self.assertEqual((self.record.check_out_at, self.record.remarks), saved)
        self.assertEqual(EmployeeGpsAttendance.objects.count(), 1)
        self.assertEqual(self.record.breaks.count(), 0)

    def test_a_retry_after_the_server_has_forgotten_the_request_names_the_same_record(self):
        tapped = timezone.now()
        self.send("punch-out-1")
        IdempotencyRecord.objects.all().delete()
        data = self.send("punch-out-2", occurred_at=tapped.isoformat()).json()["data"]
        self.assert_names(data, "punch-out-2")
        self.assertEqual(EmployeeGpsAttendance.objects.count(), 1)

    def test_a_retry_after_punching_in_again_names_the_record_with_the_break(self):
        self.send("punch-out-1", occurred_at=self.made.isoformat())
        self.assertEqual(self.client.post(PUNCH_IN, WHERE, **self.headers()).status_code, 200)
        data = self.send("punch-out-2", occurred_at=self.made.isoformat()).json()["data"]
        self.assertEqual(self.assert_names(data, "punch-out-2"), self.made)
        self.assertIsNone(self.record.check_out_at)

    def test_the_next_shift_is_its_own_punch(self):
        first = self.send("punch-out-1").json()["data"]
        self.assertEqual(self.client.post(PUNCH_IN, WHERE, **self.headers()).status_code, 200)
        second = self.send("punch-out-2").json()["data"]
        self.assert_names(second, "punch-out-2")
        self.assertGreater(second["check_out_at"], first["check_out_at"])
        self.assertEqual(self.record.breaks.count(), 1)

    def test_an_older_app_sends_no_name_and_is_answered_as_before(self):
        data = self.send().json()["data"]
        self.assertEqual(data["message"], "Checked out.")
        self.assertEqual(data["punch_ref"], "")

    def test_punch_in_and_refusals_name_nothing_new(self):
        self.send("punch-out-1")
        answer = self.client.post(PUNCH_IN, WHERE, **self.headers(), HTTP_IDEMPOTENCY_KEY="in-1")
        self.assertNotIn("attendance_id", answer.json()["data"])
        answer = self.client.post(PUNCH_IN, WHERE, **self.headers(), HTTP_IDEMPOTENCY_KEY="in-2")
        self.assertEqual(answer.status_code, 400)
        self.assertNotIn("punch_ref", answer.json()["error"])

    def test_a_refusal_names_the_person_and_the_request(self):
        refused = self.send("punch-out-1", expect=400,
                            occurred_at=(timezone.now() - timedelta(days=8)).isoformat()).json()
        self.assertEqual((refused["success"], refused["data"]), (False, None))
        error = refused["error"]
        self.assertEqual(
            (error["code"], error["user"], error["punch_ref"], error["place_refused"]),
            ("validation_error", str(self.user.pk), "punch-out-1", False))

    def test_a_punch_place_refusal_is_marked_and_repeated_to_the_same_request(self):
        rule = PunchPlaceRule.objects.create(employee=self.employee, when_outside=PunchPlaceRule.REFUSE,
                                             on_punch_out=True)
        rule.places.add(EmployeeGeofence.objects.create(
            name="Office", center_latitude=Decimal("28.000000"), center_longitude=Decimal("77.000000"),
            radius_m=100))
        first = self.send("punch-out-1", expect=400).json()["error"]
        self.assertIs(first["place_refused"], True)
        # The phone lost that reply and asks again as an offline punch.
        again = self.send("punch-out-1", expect=400, occurred_at=timezone.now().isoformat())
        self.assertEqual(again["Idempotent-Replay"], "true")
        self.assertEqual(again.json()["error"], first)
        self.record.refresh_from_db()
        self.assertIsNone(self.record.check_out_at)

    def test_the_time_carries_its_offset_whatever_zone_the_server_is_in(self):
        for zone in ("Asia/Kolkata", "UTC", "America/New_York"):
            with self.subTest(zone=zone), override_settings(TIME_ZONE=zone):
                IdempotencyRecord.objects.all().delete()
                data = self.send("punch-out-1", occurred_at=self.made.isoformat()).json()["data"]
                at = self.assert_names(data, "punch-out-1")
                self.assertEqual(at, self.made)
                self.assertEqual(at.utcoffset(), timezone.localtime(self.made).utcoffset())

    def test_a_punch_just_after_midnight_in_india(self):
        # 00:10 on the 16th in India is 18:40 on the 15th in UTC.
        now = datetime(2026, 12, 15, 19, 0, tzinfo=dt_timezone.utc)
        made = datetime(2026, 12, 15, 18, 40, tzinfo=dt_timezone.utc)
        self.record.check_in_at = made - timedelta(hours=2)
        self.record.date = made.date()
        self.record.save()
        with override_settings(TIME_ZONE="Asia/Kolkata"), patch("django.utils.timezone.now", return_value=now):
            data = self.send("punch-out-1", occurred_at="2026-12-15T13:40:00-05:00").json()["data"]
        self.assertEqual(data["date"], "16 Dec 2026")
        self.assertEqual(data["check_out_at"], "2026-12-16T00:10:00+05:30")
