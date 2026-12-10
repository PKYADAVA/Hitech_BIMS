"""The lookups the phone's Sales Receipt and Chick Receipt screens are filled from."""
from django.core.cache import cache
from rest_framework.test import APIClient

from sales.models import Customer, SalesReceipt
from user.models import GroupTabPermission
from user.tests.test_record_reach import ReachTestCase

NOTE_FORMS = {"customer_debit_note_list": "/api/v1/sales/customer-debit-note-form",
              "customer_credit_note_list": "/api/v1/sales/customer-credit-note-form"}
FORMS = {"sales_receipt_list": "/api/v1/sales/receipt-form",
         "chick_sale_receipt_list": "/api/v1/hatchery/chick-sale-receipt-form"}


class _PhoneCase(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)
        self.customer = Customer.objects.create(
            name="Metro Traders", contact_type="Customer", address="Bazar", mobile="9000000000")

    def grant(self, tab, *actions):
        GroupTabPermission.objects.filter(group=self.role, tab_code=tab).delete()
        if actions:
            GroupTabPermission.objects.create(
                group=self.role, tab_code=tab, **{"can_%s" % a: True for a in actions})
        cache.clear()


class ReceiptFormTests(_PhoneCase):
    def test_each_form_offers_locations_customers_modes_and_codes(self):
        for tab, url in FORMS.items():
            self.grant(tab, "view")
            data = self.phone.get(url).json()["data"]
            self.assertTrue(any(c["id"] == self.customer.id for c in data["customers"]), tab)
            self.assertEqual({"locations", "modes", "mode_codes", "accounts", "balance"} - set(data), set(), tab)
            self.assertIsNone(data["balance"])

    def test_a_named_customer_comes_back_with_the_ledger_balance(self):
        self.grant("sales_receipt_list", "view")
        data = self.phone.get(FORMS["sales_receipt_list"], {"customer": self.customer.id}).json()["data"]
        self.assertIsNotNone(data["balance"])
        float(data["balance"])

    def test_the_form_needs_the_view_right(self):
        for tab, url in FORMS.items():
            self.grant(tab)
            self.assertEqual(self.phone.get(url).status_code, 403, tab)

    def test_a_receipt_outside_reach_is_not_found(self):
        self.grant("sales_receipt_list", "view")
        self.assertEqual(self.phone.get(FORMS["sales_receipt_list"], {"record": 999999}).status_code, 404)


class CustomerNoteFormTests(_PhoneCase):
    """The debit and credit note forms: the next number, customers, accounts and sectors; and a
    saved note reads back with the date and sector the web grid keeps on each row."""

    def test_each_note_form_offers_its_lookups(self):
        for tab, url in NOTE_FORMS.items():
            self.grant(tab, "view")
            data = self.phone.get(url).json()["data"]
            self.assertTrue(data["next_no"], tab)
            self.assertTrue(any(c["id"] == self.customer.id for c in data["customers"]), tab)
            self.assertEqual({"accounts", "sectors"} - set(data), set(), tab)

    def test_the_note_forms_need_the_view_right(self):
        for tab, url in NOTE_FORMS.items():
            self.grant(tab)
            self.assertEqual(self.phone.get(url).status_code, 403, tab)

    def test_a_saved_note_reads_back_with_its_row_date_and_sector(self):
        self.grant("customer_debit_note_list", "view", "add")
        saved = self.phone.post("/api/v1/sales/customer-debit-notes/save", {"rows": [{
            "date": self.today.isoformat(), "customer": str(self.customer.id), "amount": "150",
            "against_bill": "INV-1", "remarks": "short",
        }]}, format="json")
        self.assertEqual(saved.status_code, 201, saved.content)
        note_id = saved.json()["data"]["ids"][0]
        item = self.phone.get(f"/api/v1/sales/customer-debit-notes/save/{note_id}").json()["data"]["items"][0]
        self.assertEqual(item["date"], self.today.isoformat())
        self.assertEqual(item["against_bill"], "INV-1")
        self.assertTrue(item["note_no"])


class PurchaseNoteFormTests(_PhoneCase):
    """Purchase Debit / Credit Notes use the same grid, with a supplier in place of the customer."""

    def setUp(self):
        super().setUp()
        from purchase.models import Supplier
        self.supplier = Supplier.objects.create(name="Feed Mill", mobile="9111111111")

    def test_the_form_offers_suppliers_in_place_of_customers(self):
        for tab, url in (("debit_note_list", "/api/v1/purchase/debit-note-form"),
                         ("credit_note_list", "/api/v1/purchase/credit-note-form")):
            self.grant(tab, "view")
            data = self.phone.get(url).json()["data"]
            self.assertTrue(data["next_no"], tab)
            self.assertTrue(any(p["id"] == self.supplier.id for p in data["parties"]), tab)
            self.assertEqual(data["customers"], [], tab)

    def test_a_saved_purchase_note_reads_back_with_its_supplier(self):
        self.grant("debit_note_list", "view", "add")
        saved = self.phone.post("/api/v1/purchase/debit-notes/save", {"rows": [{
            "date": self.today.isoformat(), "supplier": str(self.supplier.id), "amount": "75",
            "against_bill": "PB-7",
        }]}, format="json")
        self.assertEqual(saved.status_code, 201, saved.content)
        note_id = saved.json()["data"]["ids"][0]
        item = self.phone.get(f"/api/v1/purchase/debit-notes/save/{note_id}").json()["data"]["items"][0]
        self.assertEqual(item["supplier"], str(self.supplier.id))
        self.assertEqual(item["against_bill"], "PB-7")
        self.assertNotIn("customer", item)

    def test_a_note_with_no_supplier_is_refused(self):
        self.grant("credit_note_list", "view", "add")
        response = self.phone.post("/api/v1/purchase/credit-notes/save", {"rows": [{
            "date": self.today.isoformat(), "amount": "10"}]}, format="json")
        self.assertEqual(response.status_code, 400)


class SupplierPaymentFormTests(_PhoneCase):
    def setUp(self):
        super().setUp()
        from purchase.models import Supplier
        self.supplier = Supplier.objects.create(name="Feed Mill", mobile="9111111111")

    def test_the_form_offers_the_numbers_suppliers_modes_and_codes(self):
        self.grant("payment_list", "view")
        data = self.phone.get("/api/v1/purchase/supplier-payment-form").json()["data"]
        self.assertTrue(data["next_payment_no"])
        self.assertTrue(any(s["id"] == self.supplier.id for s in data["suppliers"]))
        self.assertEqual({"locations", "modes", "mode_codes", "accounts"} - set(data), set())

    def test_the_form_needs_the_view_right(self):
        self.grant("payment_list")
        self.assertEqual(self.phone.get("/api/v1/purchase/supplier-payment-form").status_code, 403)

    def test_a_payment_saved_with_lines_reads_back_whole(self):
        self.grant("payment_list", "view", "add")
        from django.contrib.contenttypes.models import ContentType

        from account.models import BankCashMaster, ChartOfAccount
        till = BankCashMaster.objects.create(name="Shop Till", is_cash=True)
        ct = ContentType.objects.get_for_model(BankCashMaster)
        # The signal normally books the ledger; make sure one exists in a bare test database.
        if not ChartOfAccount.objects.filter(source_content_type=ct, source_object_id=till.pk).exists():
            ChartOfAccount.objects.create(code="CASH-9", description="Shop Till",
                                          source_content_type=ct, source_object_id=till.pk)
        data = self.phone.get("/api/v1/purchase/supplier-payment-form").json()["data"]
        self.assertTrue(data["accounts"], "a Bank/Cash master should offer a code")
        self.assertTrue(data["locations"], "the user should be offered a location")
        body = {"date": self.today.isoformat(), "location": str(data["locations"][0]["id"]),
                "lines": [{"supplier": str(self.supplier.id), "mode": "Cash",
                           "pay_account": str(data["accounts"][0]["id"]), "amount": "500",
                           "bank_charges": "0", "reference_no": "R1", "remarks": ""}]}
        saved = self.phone.post("/api/v1/purchase/supplier-payments/save", body, format="json")
        self.assertEqual(saved.status_code, 201, saved.content)
        pid = saved.json()["data"]["id"]
        read = self.phone.get(f"/api/v1/purchase/supplier-payments/save/{pid}").json()["data"]
        self.assertEqual(read["items"][0]["reference_no"], "R1")


class _HrCase(_PhoneCase):
    def setUp(self):
        super().setUp()
        from hr.models import Employee
        self.worker = Employee.objects.create(full_name="Ravi Kumar")
        self.gone = Employee.objects.create(full_name="Left Long Ago", relieve=True)

    def make_till(self):
        from django.contrib.contenttypes.models import ContentType

        from account.models import BankCashMaster, ChartOfAccount
        till = BankCashMaster.objects.create(name="HR Till", is_cash=True)
        ct = ContentType.objects.get_for_model(BankCashMaster)
        if not ChartOfAccount.objects.filter(source_content_type=ct, source_object_id=till.pk).exists():
            ChartOfAccount.objects.create(code="CASH-8", description="HR Till",
                                          source_content_type=ct, source_object_id=till.pk)


class EmployeePaymentFormTests(_HrCase):
    def test_the_form_offers_the_number_working_employees_modes_and_codes(self):
        self.grant("employee_payment_list", "view")
        data = self.phone.get("/api/v1/hr/employee-payment-form").json()["data"]
        self.assertTrue(data["next_payment_no"])
        ids = [e["id"] for e in data["employees"]]
        self.assertIn(self.worker.id, ids)
        self.assertNotIn(self.gone.id, ids)
        self.assertEqual({"locations", "modes", "mode_codes", "accounts"} - set(data), set())

    def test_the_form_needs_the_view_right(self):
        self.grant("employee_payment_list")
        self.assertEqual(self.phone.get("/api/v1/hr/employee-payment-form").status_code, 403)

    def test_a_payment_with_a_narration_reads_back_whole(self):
        self.grant("employee_payment_list", "view", "add")
        self.make_till()
        data = self.phone.get("/api/v1/hr/employee-payment-form").json()["data"]
        self.assertTrue(data["accounts"])
        self.assertTrue(data["locations"])
        body = {"date": self.today.isoformat(), "location": str(data["locations"][0]["id"]),
                "narration": "Salary advance", "lines": [{
                    "employee": str(self.worker.id), "mode": "Cash",
                    "pay_account": str(data["accounts"][0]["id"]), "amount": "700",
                    "bank_charges": "0", "reference_no": "R9", "remarks": ""}]}
        saved = self.phone.post("/api/v1/hr/employee-payments/save", body, format="json")
        self.assertEqual(saved.status_code, 201, saved.content)
        read = self.phone.get(f"/api/v1/hr/employee-payments/save/{saved.json()['data']['id']}").json()["data"]
        self.assertEqual(read["header"]["narration"], "Salary advance")
        self.assertEqual(read["items"][0]["employee"], str(self.worker.id))


class EmployeeAdvanceFormTests(_HrCase):
    def test_the_form_offers_the_number_working_employees_modes_and_codes(self):
        self.grant("employee_advance_list", "view")
        data = self.phone.get("/api/v1/hr/employee-advance-form").json()["data"]
        self.assertTrue(data["next_advance_no"])
        ids = [e["id"] for e in data["employees"]]
        self.assertIn(self.worker.id, ids)
        self.assertNotIn(self.gone.id, ids)
        self.assertEqual({"locations", "modes", "mode_codes", "accounts"} - set(data), set())

    def test_the_form_needs_the_view_right(self):
        self.grant("employee_advance_list")
        self.assertEqual(self.phone.get("/api/v1/hr/employee-advance-form").status_code, 403)

    def test_an_advance_saved_as_one_row_reads_back(self):
        self.grant("employee_advance_list", "view", "add")
        self.make_till()
        data = self.phone.get("/api/v1/hr/employee-advance-form").json()["data"]
        row = {"date": self.today.isoformat(), "employee": str(self.worker.id),
               "location": str(data["locations"][0]["id"]), "amount": "250", "mode": "Cash",
               "pay_account": str(data["accounts"][0]["id"]), "reference_no": "A1", "remarks": "boots"}
        saved = self.phone.post("/api/v1/hr/employee-advances/save", {"rows": [row]}, format="json")
        self.assertEqual(saved.status_code, 201, saved.content)
        read = self.phone.get(f"/api/v1/hr/employee-advances/save/{saved.json()['data']['ids'][0]}").json()["data"]
        self.assertEqual(read["items"][0]["reference_no"], "A1")
