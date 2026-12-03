"""Phone data whose reading is open to any login, but not its changing."""
import datetime

from django.contrib.auth.models import Group, User
from django.test import TestCase
from rest_framework.test import APIClient

from hr.models import Department, Employee, EmployeeVehicle, Shift
from purchase.models import CreditTerm, Supplier, SupplierShippingAddress
from sales.models import Customer, CustomerShippingAddress
from user.access import ALL_TAB_CODES
from user.models import GroupAccessProfile, GroupTabPermission

LISTS = ("hr/departments", "hr/shifts", "hr/trips", "hr/trip-visits", "hr/vehicles",
         "purchase/credit-terms", "purchase/shipping-addresses",
         "sales/shipping-addresses")


class OpenDataTestCase(TestCase):
    def setUp(self):
        self.role = Group.objects.create(name="Phone Role")
        GroupAccessProfile.objects.create(group=self.role)   # set up, nothing ticked
        self.user = User.objects.create_user("phone", password="pw")
        self.user.groups.add(self.role)
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)

    def grant(self, tab, *actions):
        GroupTabPermission.objects.update_or_create(
            group=self.role, tab_code=tab,
            defaults={"can_%s" % action: True for action in actions})


class ReadingStaysOpenTests(OpenDataTestCase):
    def test_every_list_still_opens_with_no_rights(self):
        for name in LISTS:
            with self.subTest(list=name):
                self.assertEqual(self.phone.get("/api/v1/%s/" % name).status_code, 200)


class WritingNeedsTheOwningScreenTests(OpenDataTestCase):
    def setUp(self):
        super().setUp()
        self.department = Department.objects.create(name="Accounts")
        self.shift = Shift.objects.create(name="Day", start_time=datetime.time(9),
                                          end_time=datetime.time(17))
        self.term = CreditTerm.objects.create(term="30 days")
        self.supplier_address = SupplierShippingAddress.objects.create(
            supplier=Supplier.objects.create(name="S"), label="Yard", address="x")
        self.customer_address = CustomerShippingAddress.objects.create(
            customer=Customer.objects.create(name="C", mobile="9000000001"),
            label="Shop", address="x")
        self.records = (
            ("hr/departments", self.department, "employee_list"),
            ("hr/shifts", self.shift, "employee_list"),
            ("purchase/credit-terms", self.term, "supplier"),
            ("purchase/shipping-addresses", self.supplier_address, "supplier"),
            ("sales/shipping-addresses", self.customer_address, "customer"),
        )

    def test_the_screens_named_exist(self):
        from api.permissions import WRITE_TABS

        for tab in WRITE_TABS.values():
            with self.subTest(tab=tab):
                self.assertIn(tab, ALL_TAB_CODES)

    def test_no_rights_deletes_nothing(self):
        for name, record, _tab in self.records:
            with self.subTest(record=name):
                url = "/api/v1/%s/%d/" % (name, record.pk)
                self.assertEqual(self.phone.delete(url).status_code, 403)
                self.assertTrue(type(record).objects.filter(pk=record.pk).exists())

    def test_the_owning_screens_delete_right_deletes(self):
        for name, record, tab in self.records:
            with self.subTest(record=name):
                self.grant(tab, "view", "delete")
                url = "/api/v1/%s/%d/" % (name, record.pk)
                self.assertEqual(self.phone.delete(url).status_code, 204)

    def test_adding_needs_add_on_that_screen(self):
        url = "/api/v1/hr/departments/"
        self.assertEqual(self.phone.post(url, {"name": "New"}).status_code, 403)
        self.grant("supplier", "view", "add")                    # another screen
        self.assertEqual(self.phone.post(url, {"name": "New"}).status_code, 403)
        self.grant("employee_list", "view", "add")
        self.assertEqual(self.phone.post(url, {"name": "New"}).status_code, 201)


class VehicleTests(OpenDataTestCase):
    URL = "/api/v1/hr/vehicles/"

    def setUp(self):
        super().setUp()
        self.me = Employee.objects.create(full_name="Me", user=self.user)
        self.colleague = Employee.objects.create(full_name="Colleague")
        self.theirs = EmployeeVehicle.objects.create(employee=self.colleague,
                                                     registration="UP-2")

    def add(self, registration, **extra):
        return self.phone.post(self.URL, dict(
            {"registration": registration, "vehicle_type": "Two Wheeler"}, **extra))

    def test_registering_keeping_and_removing_ones_own_needs_no_right(self):
        response = self.add("UP-1")
        self.assertEqual(response.status_code, 201, response.content)
        mine = EmployeeVehicle.objects.get(registration="UP-1")
        self.assertEqual(mine.employee, self.me)
        url = "%s%d/" % (self.URL, mine.pk)
        self.assertEqual(self.phone.patch(url, {"nickname": "Old faithful"}).status_code, 200)
        self.assertEqual(self.phone.delete(url).status_code, 204)

    def test_not_one_in_somebody_elses_name(self):
        self.assertEqual(self.add("UP-3", employee=self.colleague.pk).status_code, 403)
        self.assertFalse(EmployeeVehicle.objects.filter(registration="UP-3").exists())

    def test_not_handing_ones_own_to_somebody_else(self):
        mine = EmployeeVehicle.objects.create(employee=self.me, registration="UP-4")
        response = self.phone.patch("%s%d/" % (self.URL, mine.pk),
                                    {"employee": self.colleague.pk})
        self.assertEqual(response.status_code, 403)
        mine.refresh_from_db()
        self.assertEqual(mine.employee, self.me)

    def test_a_colleagues_cannot_be_removed(self):
        response = self.phone.delete("%s%d/" % (self.URL, self.theirs.pk))
        self.assertIn(response.status_code, (403, 404))
        self.assertTrue(EmployeeVehicle.objects.filter(pk=self.theirs.pk).exists())

    def test_the_office_with_the_right_may_register_for_anyone(self):
        self.me.delete()                     # a login that is nobody's own
        self.assertEqual(self.add("UP-5", employee=self.colleague.pk).status_code, 403)
        self.grant("supervisor_trip_report", "view", "add")
        response = self.add("UP-5", employee=self.colleague.pk)
        self.assertEqual(response.status_code, 201, response.content)
