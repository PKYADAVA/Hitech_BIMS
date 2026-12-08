"""Leave Register, Payroll Register and Employee Master as native phone reports.

They were web pages the phone opened in a browser. Each reads the web page's own data.
"""
from datetime import date
from decimal import Decimal

from api.tests.test_attendance_phone_reports import AttendanceTestCase
from hr.models import (EmployeeLeave, LeaveSelectedDate, LeaveType, Payroll, PayrollPeriod)
from user.services import mobile_access


class LeaveRegisterTests(AttendanceTestCase):
    def setUp(self):
        super().setUp()
        self.casual = LeaveType.objects.create(code="FEST", name="Festival Leave",
                                               annual_entitlement=Decimal("12"))
        self.year = self.today.year

    def leave(self, employee, status, *days):
        request = EmployeeLeave.objects.create(
            employee=employee, status=status, leave_type="Full Day",
            leave_category=self.casual, reason="Family")
        for day in days:
            LeaveSelectedDate.objects.create(leave_request=request, date=day)
        return request

    def test_this_year_by_default_with_the_web_filters(self):
        self.leave(self.me, "Approved", date(self.year, 3, 4), date(self.year, 3, 5))
        self.leave(self.mate, "Pending", date(self.year, 4, 1))
        self.leave(self.mate, "Approved", date(self.year - 1, 4, 1))
        data = self.data("leave-register")
        self.assertEqual((data["totals"]["Requests"], data["totals"]["Days"]), (2, 3))
        row = next(r for r in data["rows"] if r["employee"] == "Asha Verma")
        self.assertEqual((row["days"], row["paid"], row["dates"]), ("2", "Paid", "04 Mar, 05 Mar"))
        filters = self.filters(data)
        self.assertEqual(filters["from_date"]["value"], f"{self.year}-01-01")
        self.assertEqual(filters["to_date"]["value"], f"{self.year}-12-31")
        only = self.data("leave-register", status="Pending")
        self.assertEqual([r["employee"] for r in only["rows"]], ["Bala Singh"])

    def test_one_person_shows_their_balance(self):
        self.leave(self.me, "Approved", date(self.year, 3, 4))
        self.assertEqual(self.data("leave-register")["note"], "")
        data = self.data("leave-register", employee=str(self.me.id))
        self.assertIn("Festival Leave: 12 entitled, 1 taken, 11 left", data["note"])


class PayrollRegisterTests(AttendanceTestCase):
    def setUp(self):
        super().setUp()
        for employee, net in ((self.me, "20000"), (self.mate, "125000")):
            Payroll.objects.create(employee=employee, month=6, year=2026, total_working_days=26,
                                   gross_salary=Decimal(net), payable_salary=Decimal(net),
                                   net_salary=Decimal(net))

    def test_a_month_with_its_totals(self):
        data = self.data("payroll-register", month="6", year="2026")
        self.assertEqual([r["employee"] for r in data["rows"]], ["Asha Verma", "Bala Singh"])
        self.assertEqual(data["rows"][1]["net_pay"], "1,25,000.00")
        self.assertEqual(data["totals"]["Net Pay"], "1,45,000.00")
        self.assertEqual(data["totals"]["Days worked"], "52")
        self.assertNotIn("locked", data["note"])

    def test_a_locked_month_says_so(self):
        PayrollPeriod.objects.create(year=2026, month=6, status="Locked")
        self.assertIn("locked", self.data("payroll-register", month="6", year="2026")["note"])

    def test_another_month_is_empty(self):
        self.assertEqual(self.data("payroll-register", month="5", year="2026")["rows"], [])


class EmployeeMasterTests(AttendanceTestCase):
    def test_serving_staff_unless_relieved_are_asked_for(self):
        data = self.data("employee-master")
        self.assertEqual((data["totals"]["Employees"], data["totals"]["Relieved"]), (3, 0))
        data = self.data("employee-master", include_relieved="1")
        self.assertEqual((data["totals"]["Employees"], data["totals"]["Relieved"]), (4, 1))
        row = next(r for r in data["rows"] if r["employee"] == "Dev Left")
        self.assertEqual(row["status"], "Relieved")

    def test_department_filter(self):
        data = self.data("employee-master", department=str(self.office.id))
        self.assertEqual([r["employee"] for r in data["rows"]], ["Asha Verma"])


class RegistryTests(AttendanceTestCase):
    def test_the_three_are_native_and_no_longer_web_pages(self):
        reports = dict(mobile_access.PHONE_REPORTS)
        for key, tab in (("leave-register", "hr_leave_report"),
                         ("payroll-register", "hr_payroll_report"),
                         ("employee-master", "hr_employee_report")):
            self.assertEqual(reports[key], tab)
            self.assertNotIn(tab, mobile_access.WEB_SCREEN_TABS)
