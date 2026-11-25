"""Layer documents in the shared Sales customer screens.

The Customer Ledger, Customer Balance, the customer list's closing balance, the dated
timelines and the balance shown on receipt forms all add each module's sales and receipts
separately. These tests pin that Layer's egg sales, spent-hen sales, returns and receipts
are in every one of them, with the same figures Layer's own report gives.
"""
from datetime import date
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from layer import workflow
from layer.models import (LayerBirdSale, LayerCustomerReceipt, LayerEggRate, LayerEggSale, LayerEggSaleLine,
                          LayerEggSaleReturn, LayerEggSaleReturnLine)
from layer.services import customer_feed
from layer.tests.factories import make_customer, post, sales_world


class LayerInTheSharedCustomerScreens(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]
        self.customer = self.w["customer"]
        self.client.force_login(self.admin)
        m, l = self.w["grades"]["M"], self.w["grades"]["L"]
        sale = LayerEggSale.objects.create(date=date(2026, 5, 4), farm=self.w["farm"], customer=self.customer)
        for g, n in ((m, 500), (l, 200)):
            LayerEggSaleLine.objects.create(sale=sale, grade=g, quantity=n,
                                            rate=LayerEggRate.rate_for(g, self.customer, date(2026, 5, 4)))
        sale.recalculate()
        sale.save()
        self.sale = post(sale, self.admin)                                         # 3,700 owed
        post(LayerBirdSale.objects.create(date=date(2026, 5, 4), flock=self.w["flock"], shed=self.w["shed_a"],
                                          customer=self.customer, birds=10, rate=Decimal("100"),
                                          tax_percent=Decimal("5")), self.admin)    # 1,000 + 50 tax = 1,050 owed
        ret = LayerEggSaleReturn.objects.create(date=date(2026, 5, 6), sale=self.sale)
        LayerEggSaleReturnLine.objects.create(sale_return=ret, grade=m, quantity=50)
        ret.recalculate()
        ret.save()
        post(ret, self.admin)                                                       # 250 back
        from account.models import AccountType, ChartOfAccount, CompanyProfile
        atype = AccountType.objects.first() or AccountType.objects.create(code="AST", name="Asset")
        bank = ChartOfAccount.objects.create(company=CompanyProfile.get_solo(), code="199002",
                                             description="Cash", account_type=atype)
        post(LayerCustomerReceipt.objects.create(date=date(2026, 5, 10), farm=self.w["farm"], customer=self.customer,
                                                 amount=Decimal("1000"), account=bank), self.admin)   # 1,000 paid
        self.expected = Decimal("3700") + Decimal("1050") - Decimal("250") - Decimal("1000")   # 3,500

    # -- the adapter itself ---------------------------------------------------------------
    def test_the_adapter_lists_posted_documents_only_with_their_kind(self):
        kinds = sorted((e.doc_type, e.kind) for e in customer_feed.events(customer=self.customer))
        self.assertEqual(kinds, [("Egg Sale", "debit"), ("Egg Sale Return", "credit"),
                                 ("Layer Receipt", "credit"), ("Spent Hen Sale", "debit")])
        LayerEggSale.objects.create(date=date(2026, 5, 5), farm=self.w["farm"], customer=self.customer)   # a draft
        self.assertEqual(len(customer_feed.events(customer=self.customer)), 4)

    def test_net_balance_and_its_date_window(self):
        self.assertEqual(customer_feed.net_balance(self.customer), self.expected)
        self.assertEqual(customer_feed.net_balance(self.customer, upto=date(2026, 5, 5)), Decimal("4750"))
        self.assertEqual(customer_feed.net_balance(self.customer, before=date(2026, 5, 5)), Decimal("4750"))

    def test_a_cancelled_document_drops_out(self):
        receipt = LayerCustomerReceipt.objects.get()
        workflow.transition(receipt, "cancel", self.admin, reason="Cheque bounced")
        self.assertEqual(customer_feed.net_balance(self.customer), self.expected + Decimal("1000"))
        self.assertEqual(len(customer_feed.events(customer=self.customer)), 3)

    # -- the shared screens ------------------------------------------------------------------
    def test_current_balance_on_the_receipt_forms(self):
        from sales.views import _customer_current_balance
        self.assertEqual(_customer_current_balance(self.customer.pk), self.expected)

    def test_closing_balance_in_the_customer_list(self):
        from sales.views import _customer_closing_balances
        row = _customer_closing_balances([self.customer])[self.customer.pk]
        self.assertEqual((row["debit"], row["credit"]), (self.expected, Decimal("0.00")))

    def test_dated_timelines(self):
        from sales.views import customer_balance_as_of, customer_balance_timelines
        timeline = customer_balance_timelines([self.customer.pk])[self.customer.pk]
        self.assertEqual(customer_balance_as_of(timeline, date(2026, 5, 5))["debit"], Decimal("4750.00"))
        self.assertEqual(customer_balance_as_of(timeline, date(2026, 5, 7))["debit"], Decimal("4500.00"))
        self.assertEqual(customer_balance_as_of(timeline, date(2026, 5, 31))["debit"], self.expected)

    def test_the_period_row_of_the_customer_balance_report(self):
        from sales.views import _customer_balance_row
        row = _customer_balance_row(self.customer, date(2026, 5, 5), date(2026, 5, 31), date(2026, 5, 31))
        self.assertEqual(row["opening"], Decimal("4750.00"))                       # the two sales, before the window
        self.assertEqual(row["receipt"], Decimal("1250.00"))                       # return 250 + receipt 1,000
        self.assertEqual(row["amount"], Decimal("0.00"))
        self.assertEqual(row["debit"], self.expected)
        whole = _customer_balance_row(self.customer, None, None, date(2026, 5, 31))
        self.assertEqual((whole["amount"], whole["receipt"], whole["quantity"]),
                         (Decimal("4750.00"), Decimal("1250.00"), Decimal("10.00")))     # 10 birds sold

    def test_the_customer_ledger_statement_lists_each_layer_document(self):
        resp = self.client.get(reverse("customer_ledger"), {"customer": self.customer.pk})
        self.assertEqual(resp.status_code, 200)
        rows = [r for g in resp.context["groups"] for r in g["rows"]]
        self.assertEqual(sorted(r["type"] for r in rows),
                         ["Egg Sale", "Egg Sale Return", "Layer Receipt", "Spent Hen Sale"])
        self.assertEqual((resp.context["closing"], resp.context["closing_cr_dr"]), (self.expected, "Dr"))
        self.assertEqual((resp.context["kpi"]["sale_count"], resp.context["kpi"]["receipt_count"]), (2, 1))
        self.assertEqual(resp.context["totals"]["debit"], Decimal("4750.00"))
        self.assertEqual(resp.context["totals"]["credit"], Decimal("1250.00"))

    def test_the_statement_carries_an_opening_balance_for_a_later_window(self):
        resp = self.client.get(reverse("customer_ledger"), {"customer": self.customer.pk, "from_date": "2026-05-08"})
        self.assertEqual((resp.context["prev_balance"], resp.context["prev_cr_dr"]), (Decimal("4500.00"), "Dr"))
        self.assertEqual([r["type"] for g in resp.context["groups"] for r in g["rows"]], ["Layer Receipt"])
        self.assertEqual(resp.context["closing"], self.expected)

    def test_the_statement_exports_with_layer_rows(self):
        for fmt in ("excel", "pdf"):
            resp = self.client.get(reverse("customer_ledger"), {"customer": self.customer.pk, "export": fmt})
            self.assertEqual(resp.status_code, 200, fmt)

    def test_the_customer_balance_report_page(self):
        resp = self.client.get(reverse("customer_balance"))
        self.assertEqual(resp.status_code, 200)

    def test_a_customer_with_no_layer_documents_is_unchanged(self):
        from sales.views import _customer_closing_balances, _customer_current_balance
        stranger = make_customer()
        self.assertEqual(_customer_current_balance(stranger.pk), Decimal("0"))
        row = _customer_closing_balances([stranger])[stranger.pk]
        self.assertEqual((row["debit"], row["credit"]), (Decimal("0.00"), Decimal("0.00")))
        resp = self.client.get(reverse("customer_ledger"), {"customer": stranger.pk})
        self.assertEqual([r for g in resp.context["groups"] for r in g["rows"]], [])

    def test_layer_matches_the_layer_outstanding_report(self):
        from layer.views import customer_balances
        mine = [b for b in customer_balances(self.admin) if b["customer"] == self.customer][0]
        self.assertEqual(mine["balance"], self.expected)
        from sales.views import _customer_current_balance
        self.assertEqual(_customer_current_balance(self.customer.pk), mine["balance"])
