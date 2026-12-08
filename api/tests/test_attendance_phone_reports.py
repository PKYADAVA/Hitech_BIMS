"""Team Attendance, Daily Attendance and the Attendance Register as native phone reports.

They were web pages the phone opened in a browser. Each reads the web page's own data.
"""
from datetime import time, timedelta
from importlib import import_module

from django.apps import apps
from django.urls import reverse
from django.utils import timezone

from api.tests.test_money_phone_reports import PhoneMixin
from hr.models import Attendance, Department, Employee
from tracking.models import EmployeeGpsAttendance
from user.models import GroupMobileTabPermission, GroupTabPermission
from user.services import mobile_access
from user.tests.test_record_reach import ReachTestCase


class AttendanceTestCase(PhoneMixin, ReachTestCase):
    def setUp(self):
        super().setUp()
        self.office = Department.objects.create(name="Office")
        self.me = Employee.objects.create(full_name="Asha Verma", user=self.user,
                                          branch_name="North", department=self.office)
        self.mate = Employee.objects.create(full_name="Bala Singh", branch_name="North")
        self.away = Employee.objects.create(full_name="Chand Ali", branch_name="South")
        self.gone = Employee.objects.create(full_name="Dev Left", branch_name="North",
                                            relieve=True)
        self.phone = self.phone_for(self.user)

    def mark(self, employee, status="Present", date=None, **extra):
        return Attendance.objects.create(employee=employee, date=date or self.today,
                                         status=status, **extra)


class DailyAttendanceTests(AttendanceTestCase):
    def test_everyone_serving_is_listed_marked_or_not(self):
        self.mark(self.me, check_in_time=time(9, 5), check_out_time=time(18, 0),
                  working_minutes=535)
        self.mark(self.mate, status="Absent")
        data = self.data("daily-attendance")
        rows = {r["employee"]: r for r in data["rows"]}
        self.assertEqual(set(rows), {"Asha Verma", "Bala Singh", "Chand Ali"})
        self.assertEqual(rows["Asha Verma"]["check_in"], "09:05 AM")
        self.assertEqual(rows["Asha Verma"]["working_hours"], "08:55")
        self.assertEqual(rows["Chand Ali"]["status"], "Not marked")
        self.assertEqual((data["totals"]["Employees"], data["totals"]["Present"],
                          data["totals"]["Absent"]), (3, 1, 1))

    def test_date_and_department_filters(self):
        yesterday = self.today - timedelta(days=1)
        self.mark(self.me, status="Half Day", date=yesterday)
        data = self.data("daily-attendance", date=yesterday.isoformat(),
                         department=self.office.id)
        self.assertEqual([(r["employee"], r["status"]) for r in data["rows"]],
                         [("Asha Verma", "Half Day")])
        self.assertEqual(self.filters(data)["date"]["value"], yesterday.isoformat())

    def test_the_web_page_still_draws(self):
        self.mark(self.me)
        self.client.force_login(self.admin_user())
        for name in ("daily_attendance", "mark_attendance"):
            with self.subTest(page=name):
                response = self.client.get(reverse(name))
                self.assertContains(response, "Asha Verma")

    def admin_user(self):
        from django.contrib.auth.models import User

        return User.objects.create_superuser("att-admin", password="x")


class TeamAttendanceTests(AttendanceTestCase):
    def test_only_my_branch_and_who_has_checked_in(self):
        EmployeeGpsAttendance.objects.create(employee=self.mate, date=self.today,
                                             check_in_at=timezone.now())
        data = self.data("team-attendance")
        rows = {r["employee"]: r for r in data["rows"]}
        self.assertEqual(set(rows), {"Asha Verma (you)", "Bala Singh"})
        self.assertEqual(rows["Bala Singh"]["status"], "On Duty")
        self.assertIn("check_in", rows["Bala Singh"])
        self.assertEqual(rows["Asha Verma (you)"]["status"], "Absent")
        self.assertNotIn("check_in", rows["Asha Verma (you)"])
        self.assertEqual(data["totals"], {"Team": 2, "Checked in": 1, "Absent": 1})
        self.assertIn("North", data["note"])

    def test_a_login_with_no_employee_sees_nobody(self):
        Employee.objects.filter(pk=self.me.pk).update(user=None)
        self.phone = self.phone_for(type(self.user).objects.get(pk=self.user.pk))
        data = self.data("team-attendance")
        self.assertEqual(data["rows"], [])
        self.assertIn("not linked", data["empty"])


class AttendanceRegisterTests(AttendanceTestCase):
    def test_days_are_listed_against_each_mark(self):
        first = self.today.replace(year=2026, month=6, day=1)     # a Monday
        for day, status in ((1, "Present"), (2, "Present"), (3, "Absent"), (4, "Half Day")):
            self.mark(self.me, status=status, date=first.replace(day=day),
                      working_minutes=480 if status == "Present" else 0)
        data = self.data("attendance-register", month="6", year="2026",
                         employee=str(self.me.id))
        [row] = data["rows"]
        self.assertEqual(row["present_on"], "1, 2")
        self.assertEqual(row["absent_on"], "3")
        self.assertEqual(row["half_day_on"], "4")
        self.assertEqual((row["present_days"], row["worked_hours"]), ("2.5", "16"))
        self.assertEqual(data["totals"]["Present days"], "2.5")
        self.assertIn("June 2026", data["note"])

    def test_relieved_staff_join_only_on_request(self):
        names = {r["employee"] for r in self.data("attendance-register")["rows"]}
        self.assertNotIn("Dev Left", names)
        names = {r["employee"] for r in
                 self.data("attendance-register", include_relieved="1")["rows"]}
        self.assertIn("Dev Left", names)


class RegistryTests(ReachTestCase):
    def test_the_three_are_native_and_no_longer_web_pages(self):
        reports = dict(mobile_access.PHONE_REPORTS)
        for key, tab in (("team-attendance", "team_attendance"),
                         ("daily-attendance", "daily_attendance"),
                         ("attendance-register", "hr_attendance_report")):
            self.assertEqual(reports[key], tab)
            self.assertNotIn(tab, mobile_access.WEB_SCREEN_TABS)
        # Mark Attendance and My Attendance are screens of the app too.
        self.assertEqual(dict(mobile_access.PHONE_SCREENS)["hr-mark-attendance"], "mark_attendance")
        self.assertNotIn("mark_attendance", mobile_access.WEB_SCREEN_TABS)
        self.assertEqual(mobile_access.screen_actions("mark_attendance"), ["view", "edit"])
        self.assertEqual(dict(mobile_access.PHONE_SCREENS)["hr-my-attendance"], "self_attendance")
        self.assertNotIn("self_attendance", mobile_access.WEB_SCREEN_TABS)
        self.assertEqual(mobile_access.screen_actions("self_attendance"), ["view"])


class MarkAttendanceTests(AttendanceTestCase):
    URL = "/api/v1/hr/mark-attendance"

    def save(self, *rows, date=None):
        return self.phone.post(self.URL, {"date": date or self.today.isoformat(), "rows": list(rows)},
                               format="json")

    def row(self, employee, status="Present", **extra):
        return {"employee_id": employee.id, "status": status, **extra}

    def test_the_grid_lists_everyone_serving(self):
        self.mark(self.me, check_in_time=time(9, 5), remarks="Gate")
        data = self.phone.get(self.URL).json()["data"]
        rows = {r["name"]: r for r in data["rows"]}
        self.assertEqual(set(rows), {"Asha Verma", "Bala Singh", "Chand Ali"})
        self.assertEqual((rows["Asha Verma"]["status"], rows["Asha Verma"]["check_in"],
                          rows["Asha Verma"]["remarks"]), ("Present", "09:05", "Gate"))
        self.assertEqual(rows["Bala Singh"]["status"], "")
        self.assertEqual(data["date"], self.today.isoformat())

    def test_saving_writes_only_the_rows_sent(self):
        self.mark(self.mate, status="Absent")
        response = self.save(self.row(self.me, check_in="09:00", check_out="17:30", remarks="Ok"))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["data"]["saved"], 1)
        mine = Attendance.objects.get(employee=self.me, date=self.today)
        self.assertEqual((mine.status, mine.working_minutes, mine.remarks, mine.attendance_source),
                         ("Present", 510, "Ok", "Manual"))
        self.assertEqual(Attendance.objects.get(employee=self.mate).status, "Absent")
        self.assertEqual(Attendance.objects.count(), 2)

    def test_a_second_save_changes_the_same_record_and_away_has_no_times(self):
        self.save(self.row(self.me, check_in="09:00"))
        self.save(self.row(self.me, status="On Leave", check_in="09:00"))
        [record] = Attendance.objects.filter(employee=self.me)
        self.assertEqual((record.status, record.check_in_time), ("On Leave", None))

    def test_bad_rows_save_nothing(self):
        good = self.row(self.me)
        for bad in ({"employee_id": 999999, "status": "Present"},
                    self.row(self.mate, status="Maybe"),
                    self.row(self.mate, check_in="25:00"),
                    self.row(self.mate, shift_id=999999),
                    self.row(self.mate, remarks="x" * 300)):
            with self.subTest(bad=bad):
                self.assertEqual(self.save(good, bad).status_code, 400)
        self.assertEqual(self.save().status_code, 400)
        self.assertEqual(self.save(good, date="2026-02-30").status_code, 400)
        self.assertFalse(Attendance.objects.exists())

    def test_viewing_does_not_allow_saving(self):
        GroupTabPermission.objects.filter(group=self.role, tab_code="mark_attendance").update(
            can_edit=False, can_add=False)
        self.phone = self.phone_for(type(self.user).objects.get(pk=self.user.pk))
        self.assertEqual(self.phone.get(self.URL).status_code, 200)
        self.assertEqual(self.save(self.row(self.me)).status_code, 403)
        self.assertFalse(Attendance.objects.exists())

    def test_no_right_at_all_sees_nothing(self):
        GroupTabPermission.objects.filter(group=self.role, tab_code="mark_attendance").delete()
        self.phone = self.phone_for(type(self.user).objects.get(pk=self.user.pk))
        self.assertEqual(self.phone.get(self.URL).status_code, 403)


class PhoneEditCarriedOverTests(ReachTestCase):
    """Migration 0027: whoever could save on the web page keeps saving from the app."""

    def carry(self):
        migration = import_module("user.migrations.0027_phone_mark_attendance_edit")
        migration.carry_edit(apps, None)

    def phone_row(self, **flags):
        return GroupMobileTabPermission.objects.create(
            group=self.role, tab_code="mark_attendance", **{"can_view": True, "can_edit": False, **flags})

    def web(self, **flags):
        GroupTabPermission.objects.filter(group=self.role, tab_code="mark_attendance").update(**flags)

    def test_web_edit_becomes_phone_edit(self):
        row = self.phone_row()
        self.carry()
        row.refresh_from_db()
        self.assertTrue(row.can_edit)

    def test_without_web_edit_or_update_nothing_is_given(self):
        row = self.phone_row()
        for flags in ({"can_edit": False}, {"can_edit": True, "can_update": False}):
            with self.subTest(flags=flags):
                self.web(**flags)
                self.carry()
                row.refresh_from_db()
                self.assertFalse(row.can_edit)

    def test_a_screen_switched_off_on_the_phone_stays_off(self):
        row = self.phone_row(can_view=False)
        self.carry()
        row.refresh_from_db()
        self.assertFalse(row.can_edit)
