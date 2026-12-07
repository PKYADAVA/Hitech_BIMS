"""Transfer Charges, Petty Expense and Petty Cash Statement as native phone reports.

They were web pages the phone opened in a browser. Each reads the web report's own figures.
"""
from decimal import Decimal

from django.core.cache import cache
from django.urls import reverse
from rest_framework.test import APIClient

from account.models import CompanyProfile
from account.services import petty_expense as service
from account.test_petty_expense import TODAY, PettyExpenseTestCase
from inventory.models import ChargeType, TransferChargeHeader, TransferChargeLine
from user.services import mobile_access
from user.tests.test_record_reach import ReachTestCase


class PhoneMixin:
    def phone_for(self, user):
        cache.clear()
        phone = APIClient()
        phone.force_authenticate(user)
        return phone

    def data(self, name, **params):
        response = self.phone.get("/api/v1/reports/%s" % name, params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["data"]

    def filters(self, data):
        return {f["name"]: f for f in data["filters"]}


class TransferChargesTests(PhoneMixin, ReachTestCase):
    def setUp(self):
        super().setUp()
        self.phone = self.phone_for(self.user)
        self.charge("A", "DC-A", "1500")
        self.charge("B", "DC-B", "400")
        self.charge("A", "DC-DRAFT", "999", status=TransferChargeHeader.STATUS_DRAFT)

    def charge(self, side, dc_no, amount, status=TransferChargeHeader.STATUS_POSTED):
        transfer = self.transfer(side, side, "T-" + dc_no)
        header = TransferChargeHeader.objects.create(
            company=CompanyProfile.get_solo(), charge_date=self.today, dc_no=dc_no)
        header.stock_transfers.set([transfer])
        TransferChargeLine.objects.create(
            header=header, charge_type=ChargeType.objects.get(name="Transport"),
            charge_scope=TransferChargeLine.SCOPE_COMMON, total_amount=Decimal(amount))
        TransferChargeHeader.objects.filter(pk=header.pk).update(
            status=status, total_transport=Decimal(amount), total_charges=Decimal(amount))

    def test_posted_charges_only_with_totals(self):
        data = self.data("transfer-charges")
        self.assertEqual(sorted(r["transfer_no"] for r in data["rows"]), ["DC-A", "DC-B"])
        self.assertEqual(data["totals"]["Total Transfer Charges"], "1,900.00")
        self.assertEqual(data["totals"]["Transport"], "1,900.00")
        row = next(r for r in data["rows"] if r["transfer_no"] == "DC-A")
        self.assertEqual(row["from"], "Store A")
        self.assertEqual(row["date"], self.today.strftime("%d-%m-%Y"))

    def test_the_pages_breakdowns(self):
        by_type = self.data("transfer-charges", view="by_charge_type")["rows"]
        self.assertEqual(by_type, [{"name": "Transport", "amount": "1,900.00"}])
        months = self.data("transfer-charges", view="monthly_trend")["rows"]
        self.assertEqual(months[0]["name"], self.today.strftime("%B %Y"))

    def test_filters_and_the_users_farm(self):
        found = self.data("transfer-charges", transfer_no="DC-B")["rows"]
        self.assertEqual([r["transfer_no"] for r in found], ["DC-B"])
        self.limit("farm", "A")
        cache.clear()
        data = self.data("transfer-charges")
        self.assertEqual([r["transfer_no"] for r in data["rows"]], ["DC-A"])
        self.assertEqual([o["label"] for o in self.filters(data)["farm"]["options"]], ["Farm A"])

    def test_the_web_data_address_is_unchanged(self):
        page = self.client.get(reverse("transfer_charges_report_data")).json()
        self.assertEqual(Decimal(page["kpis"]["total_charges"]), Decimal("1900"))
        self.assertEqual(len(page["detail"]), 2)


class PettyTests(PhoneMixin, PettyExpenseTestCase):
    def setUp(self):
        self.phone = self.phone_for(self.user)
        self.client.force_login(self.user)
        self.fund_cash(5000)
        service.post(self.make(lines=((300, 1),)), user=self.user)
        self.make(lines=((70, 1),), paid_to_name="Draft Payee")

    def test_the_register_for_this_month(self):
        data = self.data("petty-expense")
        self.assertEqual(sorted(r["paid_to"] for r in data["rows"]), ["Draft Payee", "Tea Stall"])
        self.assertEqual(data["totals"]["Total Expenses (1 posted)"], "300.00")
        self.assertEqual(data["totals"]["Petty Cash Balance"], "4,700.00")
        filters = self.filters(data)
        self.assertEqual(filters["from"]["value"], str(TODAY.replace(day=1)))
        self.assertEqual(filters["to"]["value"], str(TODAY))
        self.assertNotIn("group_by", filters)

    def test_summary_grouped_one_way(self):
        data = self.data("petty-expense", view="summary", group_by="payee")
        self.assertEqual(data["rows"], [{"group": "Tea Stall", "amount": "300.00",
                                         "share": "100.0%", "expenses": "1", "lines": "1"}])
        self.assertIn("group_by", self.filters(data))

    def test_status_and_payee_filters_match_the_web(self):
        data = self.data("petty-expense", status="Draft")
        self.assertEqual([r["paid_to"] for r in data["rows"]], ["Draft Payee"])
        web = self.client.get(reverse("api_petty_expense_report"), {"status": "Draft"}).json()
        self.assertEqual([r["paid_to"] for r in web["rows"]], ["Draft Payee"])

    def test_the_cash_box_statement(self):
        data = self.data("petty-cash")
        self.assertEqual(self.filters(data)["box"]["value"], str(self.cash.pk))
        self.assertEqual(data["totals"], {"Opening": "0.00", "Received": "5,000.00",
                                          "Spent": "300.00", "Closing": "4,700.00"})
        self.assertEqual(len(data["rows"]), 2)
        daily = self.data("petty-cash", group="day")
        self.assertEqual([r["particulars"] for r in daily["rows"]], ["2 entries"])

    def test_a_bank_account_is_not_a_cash_box(self):
        data = self.data("petty-cash", box=str(self.bank.pk))
        self.assertEqual(data["rows"], [])
        self.assertEqual(data["totals"], {})


class MoneyPhoneTileTests(ReachTestCase):
    def test_native_reports_not_web_tiles(self):
        for key, tab in (("transfer-charges", "transfer_charges_report"),
                         ("petty-expense", "petty_expense_report"),
                         ("petty-cash", "petty_cash_statement")):
            self.assertIn((key, tab), mobile_access.PHONE_REPORTS)
            self.assertNotIn(tab, dict(mobile_access.WEB_SCREENS))
