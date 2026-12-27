# pylint: disable=no-member
"""A day's remarks must never be the reason a Punch Out is refused.

Found in the phone test on 22-12-2026: every Punch Out sent late adds a note of
about 44 characters to the day's remarks, and both columns that hold them,
tracking and hr.Attendance, are 255 characters. The sixth late Punch Out in one
day answered 500 for ever, so the phone kept it and kept trying, and it could
not sign out.
"""
import json
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from alerts.models import AuditLog
from hr.models import Attendance
from tracking.dtos import AttendanceEvent
from tracking.models import EmployeeGpsAttendance, TrackingSettings
from tracking.services.attendance_service import (
    AttendanceIntegrationService, REMARKS_LIMIT, join_remarks,
)

from . import test_shift_events as shift

PUNCH_OUT = shift.PUNCH
WHERE = {"latitude": "26.43", "longitude": "82.53"}
NOTE = "Punched Out Offline, Received 22 Dec 13:02"


class JoinRemarksTests(shift.ShiftBase):
    """The rule on its own."""

    def test_it_is_the_width_of_both_columns(self):
        self.assertEqual(REMARKS_LIMIT, EmployeeGpsAttendance._meta.get_field("remarks").max_length)
        self.assertEqual(REMARKS_LIMIT, Attendance._meta.get_field("remarks").max_length)

    def test_what_fits_is_joined_as_before(self):
        self.assertEqual(join_remarks("", "a"), "a")
        self.assertEqual(join_remarks("a", "b"), "a | b")
        self.assertEqual(join_remarks("a", ""), "a")
        self.assertEqual(join_remarks("", ""), "")

    def test_the_newest_note_is_whole_and_older_ones_go_whole_with_a_count(self):
        text = ""
        for n in range(1, 9):
            text = join_remarks(text, "%s %d" % (NOTE, n))
            self.assertLessEqual(len(text), REMARKS_LIMIT)
            self.assertTrue(text.endswith("%s %d" % (NOTE, n)), text)
        self.assertTrue(text.startswith("["), text)
        # Eight notes were added: the ones shown plus the count at the front say so.
        shown = text.count(NOTE)
        self.assertEqual(int(text[1:text.index(" earlier]")]) + shown, 8, text)

    def test_the_count_keeps_adding_up(self):
        text = ""
        for n in range(40):
            text = join_remarks(text, "note %02d of forty, long enough to push the others out" % n)
        self.assertLessEqual(len(text), REMARKS_LIMIT)
        shown = text.count(" of forty")
        self.assertEqual(int(text[1:text.index(" earlier]")]) + shown, 40, text)
        self.assertTrue(text.endswith("note 39 of forty, long enough to push the others out"))

    def test_a_long_typed_remark_keeps_its_beginning_and_says_it_was_shortened(self):
        typed = "Field duty at the Basti farm: " + "x" * 220
        text = join_remarks(typed, NOTE)
        self.assertLessEqual(len(text), REMARKS_LIMIT)
        self.assertTrue(text.startswith("Field duty at the Basti farm: "), text)
        self.assertIn("…", text)
        self.assertTrue(text.endswith(" | " + NOTE), text)

    def test_one_note_longer_than_the_column_is_cut_visibly_never_silently(self):
        text = join_remarks("", "y" * 400)
        self.assertEqual(len(text), REMARKS_LIMIT)
        self.assertTrue(text.endswith("…"))
        text = join_remarks("earlier", "z" * 400)
        self.assertLessEqual(len(text), REMARKS_LIMIT)
        self.assertIn("…", text)

    def test_what_was_shortened_is_not_written_to_the_application_logs(self):
        # Remarks are personal and the application logs go to the console and logs/info.log.
        secret = "Meeting Mr Zed At Gate 7 " + "q" * 225
        with self.assertLogs("tracking.attendance", level="INFO") as logged:
            join_remarks(secret, NOTE)
        written = "\n".join(logged.output)
        self.assertNotIn("Zed", written)
        self.assertNotIn("qqqq", written)
        self.assertIn("Remarks shortened to fit %d characters" % REMARKS_LIMIT, written)   # sizes only


class RepeatedLatePunchOutTests(shift.ShiftBase):
    """The real route: the phone's Punch Out with its time, several times in one day."""

    CYCLES = 9

    def setUp(self):
        super().setUp()
        self.pin_clock()   # ten hours back plus six of punch-outs must not cross local midnight
        self.select()
        config = TrackingSettings.get_solo()
        config.attendance_auto_approve = True      # so that the HR row mirrors the day, as in the live test
        config.save()
        self.start = timezone.now() - timedelta(hours=10)
        self.record = self.check_in()

    def punch_out(self, made, remarks=""):
        data = {**WHERE, "occurred_at": made.isoformat()}
        if remarks:
            data["remarks"] = remarks
        answer = self.client.post(PUNCH_OUT, data, **self.headers())
        self.assertEqual(answer.status_code, 200, answer.content)
        return json.loads(answer.content)["data"]

    def punch_in_again(self, at):
        AttendanceIntegrationService().apply_event(
            self.employee, None,
            AttendanceEvent(external_employee_id=str(self.employee.pk), event="check_in", occurred_at=at,
                            latitude=Decimal("26.43"), longitude=Decimal("82.53")),
            own_punch=True)

    def hr_row(self):
        return Attendance.objects.get(employee=self.employee, date=self.record.date)

    def test_many_late_punch_outs_in_one_day_are_all_accepted(self):
        last = None
        for n in range(self.CYCLES):
            out = self.start + timedelta(minutes=40 * n + 30)
            body = self.punch_out(out)
            # What the phone needs before it lets go of the Punch Out is still all there.
            self.assertEqual(body["message"], "Checked out.")
            self.assertEqual(body["attendance_id"], self.record.pk)
            self.assertTrue(body["punch_ref"] == "" and body["user"] == str(self.user.pk))
            self.record.refresh_from_db()
            self.assertLessEqual(len(self.record.remarks), REMARKS_LIMIT)
            self.assertEqual(self.hr_row().remarks, self.record.remarks)
            self.assertEqual(self.record.check_out_at, out)
            last = out
            self.punch_in_again(out + timedelta(minutes=10))
        self.assertEqual(EmployeeGpsAttendance.objects.filter(employee=self.employee).count(), 1)
        # Nine notes were written: the count at the front plus the ones shown account for all of them.
        # Saved remarks are Title-Cased (Hitech_BIMS/text_format.py), so compare without case.
        text = self.record.remarks.lower()
        self.assertTrue(text.startswith("["), text)
        shown = text.count("punched out offline")
        self.assertEqual(int(text[1:text.index(" earlier]")]) + shown, self.CYCLES, text)
        self.assertIsNotNone(last)

    def test_a_long_remark_typed_at_punch_in_does_not_stop_a_late_punch_out(self):
        self.record.remarks = "Field duty at the Basti farm. " + "x" * 215
        self.record.save()
        out = self.start + timedelta(minutes=30)
        self.punch_out(out)
        self.record.refresh_from_db()
        self.assertLessEqual(len(self.record.remarks), REMARKS_LIMIT)
        saved = self.record.remarks.lower()      # saved remarks are Title-Cased
        self.assertTrue(saved.startswith("field duty at the basti farm."), saved)
        self.assertIn("…", saved)                                      # visibly shortened
        self.assertRegex(saved, r"punched out offline, received \d\d \w{3} \d\d:\d\d$")   # this Punch Out's note, whole
        self.assertEqual(self.record.check_out_at, out)

    def test_a_repeat_of_an_accepted_punch_out_still_adds_nothing(self):
        out = self.start + timedelta(minutes=30)
        self.punch_out(out)
        self.record.refresh_from_db()
        saved = (self.record.check_out_at, self.record.remarks)
        for _ in range(3):
            self.punch_out(out)
        self.record.refresh_from_db()
        self.assertEqual((self.record.check_out_at, self.record.remarks), saved)

    def test_the_audit_trail_keeps_the_notes_that_gave_way(self):
        # Nothing is lost when older notes give way: the audit trail holds every before and after.
        self.record.remarks = "Meeting Mr Zed At Gate 7"
        self.record.save()
        for n in range(self.CYCLES):
            out = self.start + timedelta(minutes=40 * n + 30)
            self.punch_out(out)
            self.punch_in_again(out + timedelta(minutes=10))
        self.record.refresh_from_db()
        self.assertNotIn("zed", self.record.remarks.lower())      # gave way to the newer notes
        self.assertIn("earlier]", self.record.remarks.lower())
        rows = AuditLog.objects.filter(model_name__iendswith="EmployeeGpsAttendance", object_id=str(self.record.pk))
        kept = " ".join(str((row.before or {}).get("remarks", "")) + str((row.after or {}).get("remarks", ""))
                        for row in rows)
        self.assertIn("zed", kept.lower())
