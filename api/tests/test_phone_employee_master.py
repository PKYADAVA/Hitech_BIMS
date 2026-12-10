"""The Employee master on the phone: the web's Add/Edit Employee, with the web's own checks."""
from django.contrib.auth import get_user_model

from hr.models import Employee, EmployeeVehicle
from inventory.models import Warehouse

from .test_phone_receipt_form import _HrCase

URL = "/api/v1/hr/employees/"


class EmployeeMasterTests(_HrCase):
    def setUp(self):
        super().setUp()
        self.branch = Warehouse.objects.create(name="Employee Branch")
        self.grant("employee_list", "view", "add", "edit", "delete")

    def body(self, **extra):
        return {"full_name": "Sunita Devi", "warehouse": self.branch.id, **extra}

    def test_a_new_employee_is_saved_with_a_generated_id(self):
        done = self.phone.post(URL, self.body(father_name="Ram", salary="12000"), format="json")
        self.assertEqual(done.status_code, 201, done.content)
        employee = Employee.objects.get(full_name="Sunita Devi")
        self.assertTrue(employee.employee_id)
        self.assertEqual(employee.warehouse_id, self.branch.id)

    def test_a_warehouse_and_a_name_are_required_as_on_the_web(self):
        no_branch = self.phone.post(URL, {"full_name": "No Branch"}, format="json")
        self.assertEqual(no_branch.status_code, 400)
        self.assertIn("Warehouse is required", no_branch.content.decode())
        no_name = self.phone.post(URL, {"warehouse": self.branch.id}, format="json")
        self.assertEqual(no_name.status_code, 400)

    def test_the_webs_checks_apply_in_the_webs_words(self):
        for extra, words in (({"aadhar_number": "123"}, "Aadhar number must be 12 digits"),
                             ({"pan_card": "ABC"}, "PAN card number must be 10 characters"),
                             ({"personal_contact": 12345}, "Invalid personal contact number"),
                             ({"salary": "-5"}, "Salary cannot be negative")):
            with self.subTest(extra=extra):
                refused = self.phone.post(URL, self.body(**extra), format="json")
                self.assertEqual(refused.status_code, 400, refused.content)
                self.assertIn(words, refused.content.decode())

    def test_the_marital_status_the_website_offers_is_accepted(self):
        done = self.phone.post(URL, self.body(marital_status="Single"), format="json")
        self.assertEqual(done.status_code, 201, done.content)
        self.assertEqual(Employee.objects.get(full_name="Sunita Devi").marital_status, "Single")

    def test_an_edit_changes_what_was_sent_and_keeps_the_rest(self):
        made = self.phone.post(URL, self.body(father_name="Ram", bank_name="SBI"), format="json").json()["data"]
        done = self.phone.patch(f"{URL}{made['id']}/", {"bank_name": "HDFC"}, format="json")
        self.assertEqual(done.status_code, 200, done.content)
        employee = Employee.objects.get(pk=made["id"])
        self.assertEqual((employee.bank_name, employee.father_name), ("HDFC", "Ram"))

    def test_an_edit_that_breaks_a_rule_is_refused_and_changes_nothing(self):
        made = self.phone.post(URL, self.body(), format="json").json()["data"]
        refused = self.phone.patch(f"{URL}{made['id']}/", {"aadhar_number": "12"}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertFalse(Employee.objects.get(pk=made["id"]).aadhar_number)

    def test_relieving_is_not_a_form_box(self):
        made = self.phone.post(URL, self.body(relieve=True), format="json").json()["data"]
        self.assertFalse(Employee.objects.get(pk=made["id"]).relieve)
        self.phone.patch(f"{URL}{made['id']}/", {"relieve": True}, format="json")
        self.assertFalse(Employee.objects.get(pk=made["id"]).relieve)

    def test_a_licence_number_is_dropped_without_a_licence(self):
        made = self.phone.post(URL, self.body(driving_license=False, driving_license_no="DL-1"),
                               format="json").json()["data"]
        self.assertIsNone(Employee.objects.get(pk=made["id"]).driving_license_no)
        kept = self.phone.post(URL, self.body(full_name="Licensed", driving_license=True,
                                              driving_license_no="DL-2"), format="json").json()["data"]
        self.assertEqual(Employee.objects.get(pk=kept["id"]).driving_license_no, "DL-2")

    def test_a_login_another_employee_holds_cannot_be_taken(self):
        login = get_user_model().objects.create_user("held_login", password="Str0ngPass!")
        Employee.objects.create(full_name="Holder", user=login)
        refused = self.phone.post(URL, self.body(user=login.id), format="json")
        self.assertEqual(refused.status_code, 400)
        # The database's own one-to-one rule answers first; either way the login stays with its holder.
        self.assertIn("user", refused.json()["error"]["fields"])
        self.assertEqual(Employee.objects.get(full_name="Holder").user_id, login.id)

    def test_the_logins_offered_are_the_free_ones_and_the_employees_own(self):
        User = get_user_model()
        free = User.objects.create_user("free_login", password="Str0ngPass!")
        taken = User.objects.create_user("taken_login", password="Str0ngPass!")
        owner = Employee.objects.create(full_name="Owner", user=taken)
        names = lambda response: {row["username"] for row in response.json()["data"]}
        offered = names(self.phone.get("/api/v1/hr/employee-logins"))
        self.assertIn("free_login", offered)
        self.assertNotIn("taken_login", offered)
        own = names(self.phone.get("/api/v1/hr/employee-logins", {"record": owner.id}))
        self.assertIn("taken_login", own)
        self.assertEqual(free.username, "free_login")

    def test_without_the_add_right_nothing_is_created(self):
        self.grant("employee_list", "view")
        self.assertEqual(self.phone.post(URL, self.body(), format="json").status_code, 403)
        self.assertFalse(Employee.objects.filter(full_name="Sunita Devi").exists())

    def test_a_new_employee_can_be_deleted_but_one_with_records_cannot(self):
        fresh = self.phone.post(URL, self.body(), format="json").json()["data"]
        self.assertEqual(self.phone.delete(f"{URL}{fresh['id']}/").status_code, 204)
        EmployeeVehicle.objects.create(employee=self.worker, registration="UP53 AB 1234")
        refused = self.phone.delete(f"{URL}{self.worker.id}/")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("Relieve the employee instead", refused.content.decode())
        self.assertTrue(Employee.objects.filter(pk=self.worker.id).exists())
