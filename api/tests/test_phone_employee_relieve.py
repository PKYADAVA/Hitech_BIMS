"""Relieving an employee from the phone: the web Employee list's Relieve button, behind Edit."""
from hr.models import Employee

from .test_phone_receipt_form import _HrCase


class EmployeeRelieveTests(_HrCase):
    def url(self, employee):
        return f"/api/v1/hr/employees/{employee.id}/relieve"

    def test_edit_on_the_list_relieves_the_employee(self):
        self.grant("employee_list", "view", "edit")
        done = self.phone.post(self.url(self.worker))
        self.assertEqual(done.status_code, 200, done.content)
        self.worker.refresh_from_db()
        self.assertTrue(self.worker.relieve)

    def test_without_edit_it_is_refused_and_nothing_changes(self):
        self.grant("employee_list", "view", "add")
        self.assertEqual(self.phone.post(self.url(self.worker)).status_code, 403)
        self.worker.refresh_from_db()
        self.assertFalse(self.worker.relieve)

    def test_an_employee_already_relieved_says_so(self):
        self.grant("employee_list", "view", "edit")
        refused = self.phone.post(self.url(self.gone))
        self.assertEqual(refused.status_code, 400)
        self.assertIn("already relieved", refused.content.decode())

    def test_an_unknown_employee_is_not_found(self):
        self.grant("employee_list", "view", "edit")
        self.assertEqual(self.phone.post("/api/v1/hr/employees/999999/relieve").status_code, 404)
