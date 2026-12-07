"""Customer notes, Chick Receipt, Employee Payment/Advance and GC Payment on the phone API.

These were web pages the phone opened in a browser; they are native, read-only registers now. They move
money, and the web books them with rules a generic form cannot repeat, so the phone only lists and opens
them: every write must be refused, each must answer to its own web tab, and a limited user must see only
what the web register would show them.
"""
import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from account.models import ChartOfAccount
from api.permissions import MODEL_TABS
from broiler.models import FarmerGCPayment, FarmerGCPaymentLine
from hatchery.models import ChickSaleReceipt
from hr.models import Employee, EmployeeAdvance, EmployeePayment, EmployeePaymentLine
from inventory.models import Warehouse
from sales.models import Customer, CustomerCreditNote, CustomerDebitNote
from user.services import mobile_access

REGISTERS = {
    # api path -> (model label, web tab)
    "sales/customer-debit-notes": ("sales.CustomerDebitNote", "customer_debit_note_list"),
    "sales/customer-credit-notes": ("sales.CustomerCreditNote", "customer_credit_note_list"),
    "hatchery/chick-sale-receipts": ("hatchery.ChickSaleReceipt", "chick_sale_receipt_list"),
    "hr/employee-payments": ("hr.EmployeePayment", "employee_payment_list"),
    "hr/employee-advances": ("hr.EmployeeAdvance", "employee_advance_list"),
    "broiler/gc-payments": ("broiler.FarmerGCPayment", "farmer_gc_payment"),
}
LINES = {
    "hr/employee-payment-lines": ("hr.EmployeePaymentLine", "employee_payment_list"),
    "broiler/gc-payment-lines": ("broiler.FarmerGCPaymentLine", "farmer_gc_payment"),
}


def rows(resp):
    body = resp.json()
    data = body.get("data", body) if isinstance(body, dict) else body
    if isinstance(data, dict):
        data = data.get("results", data)
    return data


class Base(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser("batch2", "b2@x.com", "Str0ngPass!")
        self.client.force_login(self.admin)
        self.today = datetime.date(2026, 12, 7)
        self.store = Warehouse.objects.create(name="Gorakhpur Store")
        self.cash = ChartOfAccount.objects.create(code="CASH-1", description="Cash in hand")
        self.customer = Customer.objects.create(name="Ramesh Traders", mobile="9000000001")
        self.employee = Employee.objects.create(full_name="Sunita Devi")

    def get(self, path, **params):
        return self.client.get(f"/api/v1/{path}/", params)


class WiringTests(TestCase):
    def test_each_register_answers_to_its_web_tab(self):
        for path, (label, tab) in {**REGISTERS, **LINES}.items():
            self.assertEqual(MODEL_TABS[label], tab, path)

    def test_they_are_phone_screens_not_browser_pages(self):
        for _path, (_label, tab) in REGISTERS.items():
            self.assertIn(tab, mobile_access.SCREEN_TABS, tab)
            self.assertNotIn(tab, mobile_access.WEB_SCREEN_TABS, tab)

    def test_a_line_is_never_a_tab_of_its_own(self):
        # A line is reached through its voucher, so it must borrow the voucher's tab.
        self.assertEqual(MODEL_TABS["hr.EmployeePaymentLine"], MODEL_TABS["hr.EmployeePayment"])
        self.assertEqual(MODEL_TABS["broiler.FarmerGCPaymentLine"], MODEL_TABS["broiler.FarmerGCPayment"])


class ReadOnlyTests(Base):
    def test_nothing_can_be_written_through_the_phone(self):
        for path in {**REGISTERS, **LINES}:
            create = self.client.post(f"/api/v1/{path}/", {}, content_type="application/json")
            self.assertEqual(create.status_code, 405, (path, "create", create.content))
            patch = self.client.patch(f"/api/v1/{path}/1/", {}, content_type="application/json")
            self.assertIn(patch.status_code, (404, 405), (path, "patch", patch.content))
            delete = self.client.delete(f"/api/v1/{path}/1/")
            self.assertIn(delete.status_code, (404, 405), (path, "delete", delete.content))

    def test_a_row_survives_a_delete_attempt(self):
        note = CustomerDebitNote.objects.create(customer=self.customer, date=self.today, amount=500)
        resp = self.client.delete(f"/api/v1/sales/customer-debit-notes/{note.pk}/")
        self.assertEqual(resp.status_code, 405)
        self.assertTrue(CustomerDebitNote.objects.filter(pk=note.pk).exists())


class ListTests(Base):
    def test_customer_notes_list_with_their_customer_and_amount(self):
        CustomerDebitNote.objects.create(customer=self.customer, date=self.today, amount=1250, sector=self.store)
        CustomerCreditNote.objects.create(customer=self.customer, date=self.today, amount=300)
        debit = rows(self.get("sales/customer-debit-notes"))
        credit = rows(self.get("sales/customer-credit-notes"))
        self.assertEqual(len(debit), 1)
        self.assertEqual(len(credit), 1)
        self.assertTrue(debit[0]["note_no"].startswith("CDN-"))
        self.assertTrue(credit[0]["note_no"].startswith("CCN-"))
        self.assertEqual(debit[0]["customer_label"], "Ramesh Traders")
        self.assertEqual(Decimal(debit[0]["amount"]), Decimal("1250"))

    def test_chick_receipt_lists_with_its_mode_and_customer(self):
        ChickSaleReceipt.objects.create(
            date=self.today, location=self.store, customer=self.customer, mode="UPI",
            receipt_account=self.cash, amount=4000)
        got = rows(self.get("hatchery/chick-sale-receipts"))
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["mode"], "UPI")
        self.assertEqual(got[0]["customer_label"], "Ramesh Traders")
        self.assertTrue(got[0]["receipt_no"].startswith("CRC-"))

    def test_employee_advance_carries_what_is_left_to_recover(self):
        EmployeeAdvance.objects.create(
            date=self.today, employee=self.employee, location=self.store, amount=5000,
            recovered=2000, pay_account=self.cash)
        got = rows(self.get("hr/employee-advances"))
        self.assertEqual(len(got), 1)
        self.assertTrue(got[0]["employee_label"].startswith("Sunita Devi"))
        self.assertEqual(Decimal(got[0]["amount"]) - Decimal(got[0]["recovered"]), Decimal("3000"))

    def test_employee_payment_shows_the_total_of_its_lines(self):
        pay = EmployeePayment.objects.create(date=self.today, location=self.store)
        for amount in (1000, 2500):
            EmployeePaymentLine.objects.create(
                payment=pay, employee=self.employee, pay_account=self.cash, amount=amount)
        got = rows(self.get("hr/employee-payments"))
        self.assertEqual(len(got), 1)
        self.assertEqual(Decimal(got[0]["total_amount"]), Decimal("3500"))
        self.assertEqual(got[0]["line_count"], 2)
        lines = rows(self.get("hr/employee-payment-lines", payment=pay.pk))
        self.assertEqual(sorted(Decimal(line["amount"]) for line in lines), [Decimal("1000"), Decimal("2500")])
        self.assertTrue(all(line["employee_label"].startswith("Sunita Devi") for line in lines))

    def test_a_voucher_total_costs_one_query_for_the_page_not_one_per_row(self):
        for _ in range(5):
            pay = EmployeePayment.objects.create(date=self.today, location=self.store)
            EmployeePaymentLine.objects.create(
                payment=pay, employee=self.employee, pay_account=self.cash, amount=10)
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        self.get("hr/employee-payments")  # warm the permission cache so only the page's own queries differ
        with CaptureQueriesContext(connection) as small:
            self.get("hr/employee-payments")
        for _ in range(15):
            pay = EmployeePayment.objects.create(date=self.today, location=self.store)
            EmployeePaymentLine.objects.create(
                payment=pay, employee=self.employee, pay_account=self.cash, amount=10)
        with CaptureQueriesContext(connection) as big:
            self.get("hr/employee-payments")
        self.assertEqual(len(small), len(big))

    def test_gc_payment_shows_its_total_and_the_farm_on_each_line(self):
        from broiler.models import BroilerFarm, Branch, Farmer, Region, Supervisor

        region = Region.objects.create(description="East")
        branch = Branch.objects.create(branch_name="Gorakhpur", region=region, prefix="GKP")
        supervisor = Supervisor.objects.create(name="Sup", branch=branch)
        farmer = Farmer.objects.create(farmer_name="Hari")
        farm = BroilerFarm.objects.create(
            farm_name="Hari Farm", region=region, branch=branch, supervisor=supervisor, farmer=farmer)
        pay = FarmerGCPayment.objects.create(date=self.today)
        FarmerGCPaymentLine.objects.create(payment=pay, farm=farm, pay_account=self.cash, amount=7000)
        FarmerGCPaymentLine.objects.create(
            payment=pay, farm=farm, pay_account=self.cash, amount=500, pay_type="Advance Pay")
        got = rows(self.get("broiler/gc-payments"))
        self.assertEqual(len(got), 1)
        self.assertEqual(Decimal(got[0]["total_amount"]), Decimal("7500"))
        self.assertEqual(got[0]["line_count"], 2)
        lines = rows(self.get("broiler/gc-payment-lines", payment=pay.pk))
        self.assertTrue(all(line["farm_label"].startswith("Hari Farm") for line in lines))
        self.assertEqual({line["pay_type"] for line in lines}, {"GC Pay", "Advance Pay"})

    def test_search_finds_a_note_by_customer_name(self):
        CustomerDebitNote.objects.create(customer=self.customer, date=self.today, amount=1)
        other = Customer.objects.create(name="Someone Else", mobile="9000000002")
        CustomerDebitNote.objects.create(customer=other, date=self.today, amount=2)
        got = rows(self.get("sales/customer-debit-notes", search="Ramesh"))
        self.assertEqual([r["customer_label"] for r in got], ["Ramesh Traders"])


class AccessTests(Base):
    def test_someone_without_the_tab_is_refused(self):
        from django.contrib.auth.models import Group
        from django.core.cache import cache
        from user.models import GroupTabPermission

        cache.clear()
        plain = get_user_model().objects.create_user("nobody", "n@x.com", "Str0ngPass!")
        group = Group.objects.create(name="Items Only")
        plain.groups.add(group)
        GroupTabPermission.objects.create(group=group, tab_code="items", can_view=True)
        self.client.force_login(plain)
        for path in REGISTERS:
            self.assertEqual(self.get(path).status_code, 403, path)



class ScopeTests(Base):
    """A user limited to one store sees that store's money, as the web register would show them."""

    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import Group
        from django.core.cache import cache
        from user.models import GroupAccessProfile, GroupTabPermission

        cache.clear()
        self.other_store = Warehouse.objects.create(name="Far Store")
        self.user = get_user_model().objects.create_user("limited", "l@x.com", "Str0ngPass!")
        group = Group.objects.create(name="One Store")
        self.user.groups.add(group)
        for tab in ("chick_sale_receipt_list", "employee_payment_list", "employee_advance_list",
                    "customer_debit_note_list", "customer_credit_note_list", "farmer_gc_payment"):
            GroupTabPermission.objects.create(group=group, tab_code=tab, can_view=True)
        profile = GroupAccessProfile.objects.create(group=group, all_sectors=False)
        profile.sectors.add(self.store)
        self.client.force_login(self.user)

    def test_chick_receipts_are_narrowed_by_store(self):
        mine = ChickSaleReceipt.objects.create(
            date=self.today, location=self.store, customer=self.customer, receipt_account=self.cash, amount=1)
        ChickSaleReceipt.objects.create(
            date=self.today, location=self.other_store, customer=self.customer, receipt_account=self.cash, amount=2)
        self.assertEqual([r["id"] for r in rows(self.get("hatchery/chick-sale-receipts"))], [mine.pk])

    def test_employee_payments_and_advances_are_narrowed_by_store(self):
        mine = EmployeePayment.objects.create(date=self.today, location=self.store)
        EmployeePayment.objects.create(date=self.today, location=self.other_store)
        self.assertEqual([r["id"] for r in rows(self.get("hr/employee-payments"))], [mine.pk])
        advance = EmployeeAdvance.objects.create(
            date=self.today, employee=self.employee, location=self.store, amount=1, pay_account=self.cash)
        EmployeeAdvance.objects.create(
            date=self.today, employee=self.employee, location=self.other_store, amount=1, pay_account=self.cash)
        self.assertEqual([r["id"] for r in rows(self.get("hr/employee-advances"))], [advance.pk])

    def test_a_note_with_no_sector_is_not_hidden(self):
        # Optional on the model, and the web keeps such a note for everyone: hiding it would make it unreachable.
        unplaced = CustomerDebitNote.objects.create(customer=self.customer, date=self.today, amount=1)
        mine = CustomerDebitNote.objects.create(
            customer=self.customer, date=self.today, amount=2, sector=self.store)
        CustomerDebitNote.objects.create(
            customer=self.customer, date=self.today, amount=3, sector=self.other_store)
        got = {r["id"] for r in rows(self.get("sales/customer-debit-notes"))}
        self.assertEqual(got, {unplaced.pk, mine.pk})


class FarmScopeTests(Base):
    """GC payments are scoped by the farms on their lines, as the web register does."""

    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import Group
        from django.core.cache import cache
        from broiler.models import Branch, BroilerFarm, Farmer, Region, Supervisor
        from user.models import GroupAccessProfile, GroupTabPermission

        cache.clear()
        region = Region.objects.create(description="East")
        branch = Branch.objects.create(branch_name="Gorakhpur", region=region, prefix="GKP")
        supervisor = Supervisor.objects.create(name="Sup", branch=branch)
        farmer = Farmer.objects.create(farmer_name="Hari")
        make = lambda name: BroilerFarm.objects.create(  # noqa: E731
            farm_name=name, region=region, branch=branch, supervisor=supervisor, farmer=farmer)
        self.mine, self.theirs = make("Near Farm"), make("Far Farm")
        self.user = get_user_model().objects.create_user("farmlimited", "f@x.com", "Str0ngPass!")
        group = Group.objects.create(name="One Farm")
        self.user.groups.add(group)
        GroupTabPermission.objects.create(group=group, tab_code="farmer_gc_payment", can_view=True)
        profile = GroupAccessProfile.objects.create(group=group, all_farms=False)
        profile.farms.add(self.mine)
        self.client.force_login(self.user)

    def pay(self, *farms):
        payment = FarmerGCPayment.objects.create(date=self.today)
        for farm in farms:
            FarmerGCPaymentLine.objects.create(payment=payment, farm=farm, pay_account=self.cash, amount=100)
        return payment

    def test_a_payment_to_my_farm_is_listed_and_one_to_another_is_not(self):
        mine, _theirs = self.pay(self.mine), self.pay(self.theirs)
        self.assertEqual([r["id"] for r in rows(self.get("broiler/gc-payments"))], [mine.pk])

    def test_a_voucher_covering_my_farm_and_another_is_listed_once(self):
        both = self.pay(self.mine, self.theirs)
        self.assertEqual([r["id"] for r in rows(self.get("broiler/gc-payments"))], [both.pk])



class WriteBase(Base):
    def send(self, method, path, body=None, pk=None):
        url = f"/api/v1/{path}/save" + (f"/{pk}" if pk else "")
        return getattr(self.client, method)(url, body or {}, content_type="application/json")

    def data(self, resp):
        return resp.json().get("data", resp.json())


class ChickReceiptWriteTests(WriteBase):
    path = "hatchery/chick-sale-receipts"

    def row(self, **extra):
        return {"date": "2026-12-01", "location": self.store.id, "customer": self.customer.id,
                "mode": "UPI", "receipt_account": self.cash.id, "amount": "750", **extra}

    def test_a_receipt_can_be_added_edited_and_deleted(self):
        made = self.send("post", self.path, {"rows": [self.row(), self.row(amount="250")]})
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(ChickSaleReceipt.objects.count(), 2)
        receipt = ChickSaleReceipt.objects.order_by("id").first()
        self.assertEqual(self.send("put", self.path, self.row(amount="900"), pk=receipt.pk).status_code, 200)
        receipt.refresh_from_db()
        self.assertEqual(receipt.amount, Decimal("900"))
        loaded = self.client.get(f"/api/v1/{self.path}/save/{receipt.pk}")
        self.assertEqual(self.data(loaded)["items"][0]["amount"], "900.00")
        self.assertEqual(self.send("delete", self.path, pk=receipt.pk).status_code, 200)
        self.assertFalse(ChickSaleReceipt.objects.filter(pk=receipt.pk).exists())

    def test_a_receipt_with_no_customer_is_refused(self):
        resp = self.send("post", self.path, {"rows": [self.row(customer="")]})
        self.assertGreaterEqual(resp.status_code, 400)
        self.assertEqual(ChickSaleReceipt.objects.count(), 0)


class CustomerNoteWriteTests(WriteBase):
    def row(self, **extra):
        return {"date": "2026-12-01", "sector": self.store.id, "customer": self.customer.id,
                "against_bill": "INV-9", "amount": "1500", **extra}

    def test_notes_are_added_edited_and_deleted_for_both_kinds(self):
        for path, model in (("sales/customer-debit-notes", CustomerDebitNote),
                            ("sales/customer-credit-notes", CustomerCreditNote)):
            made = self.send("post", path, {"rows": [self.row(), self.row(amount="20")]})
            self.assertEqual(made.status_code, 201, made.content)
            self.assertEqual(model.objects.count(), 2)
            note = model.objects.order_by("id").first()
            self.assertEqual(self.send("put", path, self.row(amount="99"), pk=note.pk).status_code, 201)
            note.refresh_from_db()
            self.assertEqual(note.amount, Decimal("99"))
            self.assertEqual(self.send("delete", path, pk=note.pk).status_code, 200)
            self.assertEqual(model.objects.count(), 1)

    def test_the_webs_row_rules_apply(self):
        for bad, why in ((self.row(amount="0"), "amount above zero"),
                         (self.row(customer=""), "a customer")):
            resp = self.send("post", "sales/customer-debit-notes", {"rows": [bad]})
            self.assertEqual(resp.status_code, 400, why)
        self.assertEqual(CustomerDebitNote.objects.count(), 0)

    def test_one_bad_row_saves_none(self):
        resp = self.send("post", "sales/customer-debit-notes",
                         {"rows": [self.row(), self.row(amount="0")]})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(CustomerDebitNote.objects.count(), 0)


class EmployeeAdvanceWriteTests(WriteBase):
    path = "hr/employee-advances"

    def row(self, **extra):
        return {"date": "2026-12-01", "location": self.store.id, "employee": self.employee.id,
                "mode": "Cash", "pay_account": self.cash.id, "amount": "3000", **extra}

    def test_add_edit_delete_runs_the_webs_posting_hooks(self):
        from unittest import mock

        with mock.patch("hr.services.payroll_posting.post_advance_if_enabled") as post, \
                mock.patch("hr.services.payroll_posting.reverse") as reverse:
            made = self.send("post", self.path, {"rows": [self.row()]})
            self.assertEqual(made.status_code, 201, made.content)
            advance = EmployeeAdvance.objects.get()
            self.assertTrue(advance.advance_no.startswith("ADV-"))
            self.assertEqual(post.call_count, 1)
            self.assertEqual(self.send("put", self.path, self.row(amount="3500"), pk=advance.pk).status_code, 201)
            self.assertEqual(post.call_count, 2)
            self.assertEqual(self.send("delete", self.path, pk=advance.pk).status_code, 200)
            self.assertEqual(reverse.call_count, 1)
        self.assertFalse(EmployeeAdvance.objects.exists())

    def test_amount_must_be_above_zero(self):
        resp = self.send("post", self.path, {"rows": [self.row(amount="0")]})
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(EmployeeAdvance.objects.exists())

    def test_an_advance_payroll_has_recovered_cannot_be_changed_or_deleted(self):
        advance = EmployeeAdvance.objects.create(
            date=datetime.date(2026, 12, 1), employee=self.employee, location=self.store,
            amount=5000, recovered=1000, pay_account=self.cash)
        self.assertEqual(self.send("put", self.path, self.row(amount="1"), pk=advance.pk).status_code, 400)
        self.assertEqual(self.send("delete", self.path, pk=advance.pk).status_code, 400)
        advance.refresh_from_db()
        self.assertEqual(advance.amount, Decimal("5000"))


class EmployeePaymentWriteTests(WriteBase):
    path = "hr/employee-payments"

    def body(self, *amounts):
        return {"date": "2026-12-01", "location": self.store.id, "narration": "Nov wages",
                "lines": [{"employee": self.employee.id, "mode": "Cash", "pay_account": self.cash.id,
                           "amount": str(a)} for a in amounts]}

    def test_add_edit_delete_runs_the_webs_posting_hooks(self):
        from unittest import mock

        with mock.patch("hr.services.payroll_posting.post_payment_if_enabled") as post, \
                mock.patch("hr.services.payroll_posting.reverse") as reverse:
            made = self.send("post", self.path, self.body(1000, 2000))
            self.assertEqual(made.status_code, 201, made.content)
            pay = EmployeePayment.objects.get()
            self.assertEqual(pay.lines.count(), 2)
            self.assertEqual(post.call_count, 1)
            self.assertEqual(self.send("put", self.path, self.body(500), pk=pay.pk).status_code, 201)
            self.assertEqual(pay.lines.count(), 1)
            self.assertEqual(post.call_count, 2)
            self.assertEqual(self.send("delete", self.path, pk=pay.pk).status_code, 200)
            self.assertEqual(reverse.call_count, 1)
        self.assertFalse(EmployeePayment.objects.exists())

    def test_a_payment_with_no_lines_is_refused_and_leaves_nothing(self):
        resp = self.send("post", self.path, {**self.body(), "lines": []})
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(EmployeePayment.objects.exists())

    def test_the_form_loads_what_was_saved(self):
        self.send("post", self.path, self.body(1200))
        pay = EmployeePayment.objects.get()
        got = self.data(self.client.get(f"/api/v1/{self.path}/save/{pay.pk}"))
        self.assertEqual(got["header"]["narration"], "Nov wages")
        self.assertEqual(got["items"][0]["amount"], "1200.00")


class GCPaymentWriteTests(WriteBase):
    path = "broiler/gc-payments"

    def setUp(self):
        super().setUp()
        from broiler.models import Branch, BroilerFarm, Farmer, Region, Supervisor

        region = Region.objects.create(description="East")
        branch = Branch.objects.create(branch_name="Gorakhpur", region=region, prefix="GKP")
        supervisor = Supervisor.objects.create(name="Sup", branch=branch)
        farmer = Farmer.objects.create(farmer_name="Hari")
        self.farm = BroilerFarm.objects.create(
            farm_name="Hari Farm", region=region, branch=branch, supervisor=supervisor, farmer=farmer)

    def line(self, amount, **extra):
        return {"farm": self.farm.id, "pay_type": "GC Pay", "mode": "Cash",
                "pay_account": self.cash.id, "amount": str(amount), **extra}

    def test_each_row_becomes_a_payment_of_its_own_like_the_web(self):
        made = self.send("post", self.path, {"date": "2026-12-01", "lines": [self.line(100), self.line(200)]})
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(FarmerGCPayment.objects.count(), 2)
        self.assertEqual(len(self.data(made)["payment_nos"]), 2)
        self.assertEqual(len(set(FarmerGCPayment.objects.values_list("payment_no", flat=True))), 2)

    def test_edit_keeps_the_payment_number_and_delete_unposts_first(self):
        from unittest import mock

        self.send("post", self.path, {"date": "2026-12-01", "lines": [self.line(100)]})
        pay = FarmerGCPayment.objects.get()
        number = pay.payment_no
        edit = self.send("put", self.path, {"date": "2026-12-02", "lines": [self.line(450)]}, pk=pay.pk)
        self.assertEqual(edit.status_code, 201, edit.content)
        pay.refresh_from_db()
        self.assertEqual(pay.payment_no, number)
        self.assertEqual(pay.lines.get().amount, Decimal("450"))
        with mock.patch("broiler.services.gc_posting.reverse_if_posted") as reverse:
            self.assertEqual(self.send("delete", self.path, pk=pay.pk).status_code, 200)
            self.assertEqual(reverse.call_count, 1)
        self.assertFalse(FarmerGCPayment.objects.exists())

    def test_no_lines_is_refused(self):
        resp = self.send("post", self.path, {"date": "2026-12-01", "lines": []})
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(FarmerGCPayment.objects.exists())


class WritePermissionTests(WriteBase):
    def test_view_only_users_cannot_write_and_adders_can(self):
        from django.contrib.auth.models import Group
        from django.core.cache import cache
        from user.models import GroupTabPermission

        cache.clear()
        user = get_user_model().objects.create_user("viewer", "v@x.com", "Str0ngPass!")
        group = Group.objects.create(name="Viewers")
        user.groups.add(group)
        perm = GroupTabPermission.objects.create(group=group, tab_code="chick_sale_receipt_list", can_view=True)
        self.client.force_login(user)
        body = {"rows": [{"date": "2026-12-01", "location": self.store.id, "customer": self.customer.id,
                          "receipt_account": self.cash.id, "amount": "10"}]}
        self.assertEqual(self.send("post", "hatchery/chick-sale-receipts", body).status_code, 403)
        self.assertEqual(ChickSaleReceipt.objects.count(), 0)
        perm.can_add = True
        perm.save()
        cache.clear()
        self.assertEqual(self.send("post", "hatchery/chick-sale-receipts", body).status_code, 201)


class BankCashPickerTests(Base):
    """Pay / Receipt Account offers only the Bank/Cash master ledgers, as the web does.

    The phone's account picker used to list the whole chart, group heads included, so a
    clerk could post a receipt into "Assets". ?bank_cash=1 is the web's own shortlist.
    """

    def setUp(self):
        super().setUp()
        from django.contrib.contenttypes.models import ContentType

        from account.models import BankCashMaster

        self.till = BankCashMaster.objects.create(name="Shop Till", is_cash=True)
        ct = ContentType.objects.get_for_model(BankCashMaster)
        # The signal normally books the ledger; make sure one exists in a bare test database.
        self.till_ledger = ChartOfAccount.objects.filter(
            source_content_type=ct, source_object_id=self.till.pk).first() or \
            ChartOfAccount.objects.create(
                code="CASH-9", description="Shop Till",
                source_content_type=ct, source_object_id=self.till.pk)
        self.head = ChartOfAccount.objects.create(code="ASSETS-9", description="Assets")

    def ids(self, **params):
        return {r["id"] for r in rows(self.get("accounts", **params))}

    def test_without_the_flag_every_account_is_listed(self):
        self.assertIn(self.head.id, self.ids())
        self.assertIn(self.till_ledger.id, self.ids())

    def test_with_the_flag_only_bank_cash_ledgers_are_listed(self):
        got = self.ids(bank_cash=1)
        self.assertIn(self.till_ledger.id, got)
        self.assertNotIn(self.head.id, got)
        self.assertNotIn(self.cash.id, got)
