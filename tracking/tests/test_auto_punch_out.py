# pylint: disable=no-member
"""Auto Punch Out: closing a Punch In nobody punched out, only when Tracking Settings says so."""
from datetime import date, datetime, time as dt_time, timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from hr.models import Employee, Shift
from tracking.models import EmployeeGpsAttendance, TrackingSettings
from tracking.services import auto_punch_out

DAY = date(2026, 3, 10)


def moment(day, hour, minute=0):
    return timezone.make_aware(datetime.combine(day, dt_time(hour, minute)))


class AutoPunchOutTests(TestCase):
    def setUp(self):
        self.shift = Shift.objects.create(name="General", start_time=dt_time(9, 0), end_time=dt_time(18, 0))
        self.user = User.objects.create_user("forgetful", password="x")
        self.employee = Employee.objects.create(full_name="Forgetful", shift=self.shift, user=self.user)
        self.record = EmployeeGpsAttendance.objects.create(
            employee=self.employee, date=DAY, check_in_at=moment(DAY, 9, 5))

    def rules(self, **values):
        values.setdefault("auto_punch_out_warn_minutes", 0)
        rules = TrackingSettings.get_solo()
        for key, value in values.items():
            setattr(rules, key, value)
        rules.save()

    def test_off_by_default_changes_nothing(self):
        self.assertFalse(TrackingSettings.get_solo().auto_punch_out_enabled)
        self.assertEqual(auto_punch_out.close_forgotten(now=moment(DAY + timedelta(days=3), 9)), 0)
        self.record.refresh_from_db()
        self.assertIsNone(self.record.check_out_at)

    def test_closes_at_the_shift_end_once_the_hours_have_passed(self):
        self.rules(auto_punch_out_enabled=True)
        self.assertEqual(auto_punch_out.close_forgotten(now=moment(DAY, 20)), 0)  # 11 hours: not yet
        self.assertEqual(auto_punch_out.close_forgotten(now=moment(DAY + timedelta(days=1), 9)), 1)
        self.record.refresh_from_db()
        self.assertEqual(self.record.check_out_at, moment(DAY, 18))
        self.assertIn("Auto Punch Out", self.record.remarks)

    def test_closes_after_the_hours_when_chosen(self):
        self.rules(auto_punch_out_enabled=True, auto_punch_out_after_hours=12,
                   auto_punch_out_time=TrackingSettings.AUTO_AT_HOURS)
        auto_punch_out.close_forgotten(now=moment(DAY + timedelta(days=1), 9))
        self.record.refresh_from_db()
        self.assertEqual(self.record.check_out_at, moment(DAY, 21, 5))

    def test_a_person_with_no_shift_is_closed_after_the_hours(self):
        self.employee.shift = None
        self.employee.save()
        self.rules(auto_punch_out_enabled=True)
        auto_punch_out.close_forgotten(now=moment(DAY + timedelta(days=1), 9))
        self.record.refresh_from_db()
        self.assertEqual(self.record.check_out_at, moment(DAY, 9, 5) + timedelta(hours=16))

    def test_a_night_shift_ends_the_next_morning(self):
        self.shift.start_time, self.shift.end_time = dt_time(21, 0), dt_time(6, 0)
        self.shift.save()
        self.record.check_in_at = moment(DAY, 21, 10)
        self.record.save()
        self.rules(auto_punch_out_enabled=True, auto_punch_out_after_hours=12)
        auto_punch_out.close_forgotten(now=moment(DAY + timedelta(days=1), 12))
        self.record.refresh_from_db()
        self.assertEqual(self.record.check_out_at, moment(DAY + timedelta(days=1), 6))

    def test_a_closed_day_is_left_alone_and_closing_twice_is_harmless(self):
        done = EmployeeGpsAttendance.objects.create(
            employee=self.employee, date=DAY - timedelta(days=1),
            check_in_at=moment(DAY - timedelta(days=1), 9), check_out_at=moment(DAY - timedelta(days=1), 17))
        self.rules(auto_punch_out_enabled=True)
        now = moment(DAY + timedelta(days=2), 9)
        self.assertEqual(auto_punch_out.close_forgotten(now=now), 1)
        self.assertEqual(auto_punch_out.close_forgotten(now=now), 0)
        done.refresh_from_db()
        self.assertEqual(done.check_out_at, moment(DAY - timedelta(days=1), 17))

    def test_a_person_who_punched_in_again_is_not_closed_early(self):
        self.record.check_out_at = moment(DAY, 12)
        self.record.save()
        self.record.breaks.create(out_at=moment(DAY, 12), in_at=moment(DAY, 20))
        self.record.check_out_at = None
        self.record.save()
        self.rules(auto_punch_out_enabled=True)
        # 16 h after the first Punch In, but the running spell began at 20:00.
        self.assertEqual(auto_punch_out.close_forgotten(now=moment(DAY + timedelta(days=1), 10)), 0)

    def test_the_command_runs_it(self):
        self.rules(auto_punch_out_enabled=True)
        out = StringIO()
        call_command("auto_punch_out", stdout=out)
        self.assertIn("closed:", out.getvalue())


class WarnBeforeClosingTests(AutoPunchOutTests):
    """With a warning set, the person is told first and the day closes only afterwards."""

    def rules(self, **values):
        rules = TrackingSettings.get_solo()
        rules.auto_punch_out_enabled = True
        for key, value in values.items():
            setattr(rules, key, value)
        rules.save()

    # The parent's tests assume no warning; only the new ones run here.
    test_off_by_default_changes_nothing = None
    test_closes_at_the_shift_end_once_the_hours_have_passed = None
    test_closes_after_the_hours_when_chosen = None
    test_a_person_with_no_shift_is_closed_after_the_hours = None
    test_a_night_shift_ends_the_next_morning = None
    test_a_closed_day_is_left_alone_and_closing_twice_is_harmless = None
    test_a_person_who_punched_in_again_is_not_closed_early = None
    test_the_command_runs_it = None

    def tell(self, now):
        with mock.patch("notification.push.send_push", return_value={"sent": 1}) as push, \
                mock.patch("notification.models.DeviceToken.objects") as tokens:
            tokens.filter.return_value.values_list.return_value = ["ExponentPushToken[x]"]
            closed = auto_punch_out.close_forgotten(now=now)
        return closed, push

    def test_told_thirty_minutes_ahead_then_closed(self):
        self.rules()
        due = moment(DAY, 9, 5) + timedelta(hours=16)  # 01:05 next day
        self.assertEqual(self.tell(due - timedelta(minutes=40))[0], 0)       # too early to tell
        closed, push = self.tell(due - timedelta(minutes=25))               # inside the window
        self.assertEqual(closed, 0)
        self.assertEqual(push.call_count, 1)
        self.assertIn("Still working", push.call_args.args[1])
        self.assertIn("automatically at 01:10 AM", push.call_args.args[2])
        self.record.refresh_from_db()
        self.assertIsNotNone(self.record.auto_close_warned_at)
        closed, push = self.tell(due - timedelta(minutes=5))                # told once only
        self.assertEqual((closed, push.call_count), (0, 0))
        # Told at due - 25 min, so never closed before 30 minutes after that: due + 5 min.
        self.assertEqual(self.tell(due + timedelta(minutes=4))[0], 0)
        self.assertEqual(self.tell(due + timedelta(minutes=6))[0], 1)
        self.record.refresh_from_db()
        self.assertEqual(self.record.check_out_at, moment(DAY, 18))

    def test_a_late_clock_still_tells_before_it_closes(self):
        self.rules()
        late = moment(DAY, 9, 5) + timedelta(hours=20)                       # well past due
        closed, push = self.tell(late)
        self.assertEqual((closed, push.call_count), (0, 1))
        self.assertEqual(self.tell(late + timedelta(minutes=10))[0], 0)      # warning still running
        self.assertEqual(self.tell(late + timedelta(minutes=31))[0], 1)

    def test_still_working_starts_the_hours_again(self):
        self.rules()
        due = moment(DAY, 9, 5) + timedelta(hours=16)
        self.tell(due - timedelta(minutes=20))
        self.record.refresh_from_db()
        confirmed = due - timedelta(minutes=10)
        auto_punch_out.still_working(self.record, now=confirmed)
        self.assertEqual(self.tell(due + timedelta(minutes=5))[0], 0)       # not closed
        self.record.refresh_from_db()
        self.assertIsNone(self.record.check_out_at)
        self.assertIsNone(self.record.auto_close_warned_at)
        # The next round: told again before the new deadline, then closed.
        new_due = confirmed + timedelta(hours=16)
        self.assertEqual(self.tell(new_due - timedelta(minutes=20))[0], 0)
        closing = new_due + timedelta(minutes=11)
        self.assertEqual(self.tell(closing)[0], 1)
        self.record.refresh_from_db()
        # Confirmed as working, so no shift end any more: the hours after the confirmation.
        self.assertEqual(self.record.check_out_at, new_due)
