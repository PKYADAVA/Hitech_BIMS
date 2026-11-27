"""Sales orders, the delivery challan, and tax and freight on sales."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from inventory.models import warehouse_item_stock
from layer import workflow
from layer.models import (LayerBirdSale, LayerEggRate, LayerEggSale, LayerEggSaleLine, LayerEggSaleReturn,
                          LayerEggSaleReturnLine, LayerPostingSettings, LayerSalesOrder, LayerSalesOrderLine,
                          WorkflowDocument)
from layer.services import costing, posting
from layer.tests.factories import make_chart, make_customer, plain_user, post, sales_world

DAY = date(2026, 5, 4)


def held(w, code):
    return warehouse_item_stock(w["grades"][code].item_id, w["egg_store"].pk)


def make_order(w, qty=None, customer=None):
    order = LayerSalesOrder.objects.create(date=date(2026, 5, 1), farm=w["farm"], customer=customer or w["customer"],
                                           delivery_date=date(2026, 5, 10))
    for code, n in (qty or {"M": 800, "L": 400}).items():
        g = w["grades"][code]
        LayerSalesOrderLine.objects.create(order=order, grade=g, quantity=n,
                                           rate=LayerEggRate.rate_for(g, order.customer, DAY))
    order.recalculate()
    order.save()
    return order


def make_sale(w, qty=None, order=None, tax=0, freight=None, freight_type="paid_by_customer", customer=None):
    sale = LayerEggSale.objects.create(date=DAY, farm=w["farm"], customer=customer or w["customer"], order=order,
                                       freight_amount=Decimal(str(freight or 0)), freight_type=freight_type)
    for code, n in (qty or {"M": 500}).items():
        g = w["grades"][code]
        LayerEggSaleLine.objects.create(sale=sale, grade=g, quantity=n, rate=LayerEggRate.rate_for(g, sale.customer, DAY),
                                        tax_percent=Decimal(str(tax)))
    sale.recalculate()
    sale.save()
    return sale


class SalesOrderTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]

    def test_an_order_is_confirmed_by_posting_and_moves_nothing(self):
        order = post(make_order(self.w), self.admin)
        self.assertEqual((order.status, order.total_eggs, order.total_amount),
                         (WorkflowDocument.POSTED, 1200, Decimal("6400.00")))           # 800x5 + 400x6
        self.assertEqual(held(self.w, "M"), Decimal("1500"))
        self.assertIn("1,200", order.narration)

    def test_an_order_with_no_lines_cannot_be_posted(self):
        empty = LayerSalesOrder.objects.create(date=date(2026, 5, 1), farm=self.w["farm"], customer=self.w["customer"])
        with self.assertRaises(ValidationError):
            post(empty, self.admin)

    def test_the_balance_falls_as_sales_are_posted_against_it(self):
        order = post(make_order(self.w), self.admin)
        post(make_sale(self.w, {"M": 500}, order=order), self.admin)
        rows = {r["grade"].pk: r for r in order.balance_rows()}
        m, l = rows[self.w["grades"]["M"].pk], rows[self.w["grades"]["L"].pk]
        self.assertEqual((m["supplied"], m["balance"]), (500, 300))
        self.assertEqual((l["supplied"], l["balance"]), (0, 400))
        self.assertFalse(order.fully_supplied)
        post(make_sale(self.w, {"M": 300, "L": 400}, order=order), self.admin)
        self.assertTrue(order.fully_supplied)

    def test_a_sale_cannot_supply_more_than_is_left_on_the_order(self):
        order = post(make_order(self.w), self.admin)
        post(make_sale(self.w, {"M": 500}, order=order), self.admin)
        with self.assertRaises(ValidationError) as ctx:
            post(make_sale(self.w, {"M": 301}, order=order), self.admin)
        self.assertIn("only 300 eggs are left", str(ctx.exception))
        self.assertEqual(held(self.w, "M"), Decimal("1000"))

    def test_a_grade_that_was_not_ordered_cannot_be_supplied_against_it(self):
        order = post(make_order(self.w, {"M": 100}), self.admin)
        with self.assertRaises(ValidationError):
            post(make_sale(self.w, {"L": 10}, order=order), self.admin)

    def test_the_sale_must_match_the_orders_customer(self):
        order = post(make_order(self.w), self.admin)
        sale = make_sale(self.w, {"M": 10}, order=order, customer=make_customer())
        with self.assertRaises(ValidationError):
            sale.full_clean()

    def test_an_unposted_order_cannot_be_supplied(self):
        draft = make_order(self.w)
        with self.assertRaises(ValidationError):
            post(make_sale(self.w, {"M": 10}, order=draft), self.admin)

    def test_an_order_with_a_live_sale_cannot_be_cancelled_but_a_free_one_can(self):
        order = post(make_order(self.w), self.admin)
        sale = post(make_sale(self.w, {"M": 100}, order=order), self.admin)
        with self.assertRaises(ValidationError):
            workflow.transition(order, "cancel", self.admin, reason="Customer changed mind")
        workflow.transition(sale, "cancel", self.admin, reason="Undone")
        done = workflow.transition(order, "cancel", self.admin, reason="Customer changed mind")
        self.assertEqual(done.status, WorkflowDocument.CANCELLED)

    def test_correcting_a_posted_sale_re_checks_it_against_the_order(self):
        order = post(make_order(self.w, {"M": 600}), self.admin)
        sale = post(make_sale(self.w, {"M": 500}, order=order), self.admin)
        self.client.force_login(self.admin)
        m = self.w["grades"]["M"]
        resp = self.client.post(reverse("layer_egg_sale_edit", args=[sale.pk]), {
            "date": "2026-05-04", "farm": self.w["farm"].pk, "customer": self.w["customer"].pk, "order": order.pk,
            f"qty_{m.pk}": 700, "freight_type": "paid_by_customer", "freight_amount": "0",
            "amend_reason": "Customer took more"}, follow=True)
        self.assertContains(resp, "only 600 eggs are left")
        sale.refresh_from_db()
        self.assertEqual(held(self.w, "M"), Decimal("1000"))

    def test_the_sale_form_starts_from_the_orders_balance(self):
        order = post(make_order(self.w), self.admin)
        post(make_sale(self.w, {"M": 500}, order=order), self.admin)
        self.client.force_login(self.admin)
        form = self.client.get(reverse("layer_egg_sale_add"), {"order": order.pk}).context["form"]
        self.assertEqual(form.initial["customer"], self.w["customer"].pk)
        self.assertEqual(form.fields[f"qty_{self.w['grades']['M'].pk}"].initial, 300)
        self.assertEqual(form.fields[f"qty_{self.w['grades']['L'].pk}"].initial, 400)

    def test_screens(self):
        self.client.force_login(self.admin)
        m = self.w["grades"]["M"]
        resp = self.client.post(reverse("layer_sales_order_add"), {
            "date": "2026-05-01", "farm": self.w["farm"].pk, "customer": self.w["customer"].pk,
            f"qty_{m.pk}": 250, "then": "post"})
        order = LayerSalesOrder.objects.get()
        self.assertEqual((resp.status_code, order.status, order.total_amount), (302, "posted", Decimal("1250.00")))
        html = self.client.get(reverse("layer_sales_order_detail", args=[order.pk])).content.decode()
        self.assertIn("Create egg sale from this order", html)
        self.assertIn(f"?order={order.pk}", html)
        self.assertEqual(self.client.get(reverse("layer_sales_order_list")).status_code, 200)
        resp = self.client.post(reverse("layer_sales_order_add"), {
            "date": "2026-05-01", "farm": self.w["farm"].pk, "customer": self.w["customer"].pk})
        self.assertContains(resp, "Enter the eggs ordered")


class ChallanTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)

    def test_a_posted_sale_prints_a_challan_without_prices(self):
        sale = post(make_sale(self.w, {"M": 500, "L": 200}), self.admin)
        sale.vehicle, sale.driver = "UP 32 AT 4471", "Ramesh"
        LayerEggSale.objects.filter(pk=sale.pk).update(vehicle="UP 32 AT 4471", driver="Ramesh")
        resp = self.client.get(reverse("layer_egg_sale_challan", args=[sale.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "DELIVERY CHALLAN")
        self.assertContains(resp, "UP 32 AT 4471")
        self.assertContains(resp, "700")
        self.assertNotContains(resp, "3,700")
        self.assertNotContains(resp, "5.0000")

    def test_a_draft_sale_has_no_challan_and_the_detail_offers_it_only_when_posted(self):
        draft = make_sale(self.w)
        resp = self.client.get(reverse("layer_egg_sale_challan", args=[draft.pk]), follow=True)
        self.assertContains(resp, "posted sale")
        self.assertNotContains(self.client.get(reverse("layer_egg_sale_detail", args=[draft.pk])), "Delivery challan")
        done = post(draft, self.admin)
        self.assertContains(self.client.get(reverse("layer_egg_sale_detail", args=[done.pk])), "Delivery challan")

    def test_other_units_cannot_open_the_challan(self):
        from layer.models import LayerBranchAccess
        from layer.tests.factories import make_branch
        from user.models import GroupTabPermission
        sale = post(make_sale(self.w), self.admin)
        group = Group.objects.create(name="Elsewhere")
        LayerBranchAccess.objects.create(group=group).branches.add(make_branch("Other Unit"))
        GroupTabPermission.objects.create(group=group, tab_code="layer_egg_sale_list", can_view=True)
        self.client.force_login(plain_user("outsider", [group]))
        self.assertEqual(self.client.get(reverse("layer_egg_sale_challan", args=[sale.pk])).status_code, 404)


class TaxAndFreightTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]

    def test_tax_is_charged_on_the_eggs_and_freight_billed_is_added(self):
        sale = make_sale(self.w, {"M": 500}, tax=5, freight=100, freight_type="include_in_bill")
        self.assertEqual((sale.taxable_amount, sale.tax_amount, sale.total_amount),
                         (Decimal("2500.00"), Decimal("125.00"), Decimal("2725.00")))
        self.assertEqual(sale.lines.get().tax_amount, Decimal("125.00"))

    def test_freight_the_customer_pays_himself_is_not_billed(self):
        sale = make_sale(self.w, {"M": 500}, tax=5, freight=100, freight_type="paid_by_customer")
        self.assertEqual(sale.total_amount, Decimal("2625.00"))
        self.assertEqual(sale.freight_billed, 0)

    def test_tax_can_differ_by_grade(self):
        sale = LayerEggSale.objects.create(date=DAY, farm=self.w["farm"], customer=self.w["customer"])
        for code, n, tax in (("M", 100, 0), ("L", 100, 12)):
            LayerEggSaleLine.objects.create(sale=sale, grade=self.w["grades"][code], quantity=n,
                                            rate=Decimal("10"), tax_percent=Decimal(tax))
        sale.recalculate()
        self.assertEqual((sale.taxable_amount, sale.tax_amount), (Decimal("2000.00"), Decimal("120.00")))

    def test_the_form_carries_tax_and_freight(self):
        self.client.force_login(self.admin)
        m = self.w["grades"]["M"]
        self.client.post(reverse("layer_egg_sale_add"), {
            "date": "2026-05-04", "farm": self.w["farm"].pk, "customer": self.w["customer"].pk,
            f"qty_{m.pk}": 400, f"tax_{m.pk}": "5", "freight_type": "include_in_bill", "freight_amount": "80",
            "then": "post"})
        sale = LayerEggSale.objects.get()
        self.assertEqual((sale.status, sale.taxable_amount, sale.tax_amount, sale.total_amount),
                         ("posted", Decimal("2000.00"), Decimal("100.00"), Decimal("2180.00")))
        self.assertIn("tax", self.client.get(reverse("layer_egg_sale_detail", args=[sale.pk])).content.decode().lower())

    def test_a_return_credits_the_tax_that_was_charged_on_those_eggs(self):
        sale = post(make_sale(self.w, {"M": 500}, tax=5), self.admin)
        ret = LayerEggSaleReturn.objects.create(date=date(2026, 5, 6), sale=sale)
        LayerEggSaleReturnLine.objects.create(sale_return=ret, grade=self.w["grades"]["M"], quantity=50)
        ret.recalculate()
        ret.save()
        self.assertEqual((ret.net_amount, ret.tax_amount, ret.total_amount),
                         (Decimal("250.00"), Decimal("12.50"), Decimal("262.50")))

    def test_spent_hens_carry_tax_and_freight_too(self):
        sale = LayerBirdSale.objects.create(date=DAY, flock=self.w["flock"], shed=self.w["shed_a"],
                                            customer=self.w["customer"], birds=10, rate=Decimal("100"),
                                            tax_percent=Decimal("5"), freight_amount=Decimal("200"),
                                            freight_type="include_in_bill")
        self.assertEqual((sale.amount, sale.tax_amount, sale.total_amount),
                         (Decimal("1000.00"), Decimal("50.00"), Decimal("1250.00")))

    def test_revenue_in_costing_is_before_tax_and_after_returns(self):
        sale = post(make_sale(self.w, {"M": 500}, tax=5, freight=100, freight_type="include_in_bill"), self.admin)
        self.assertEqual(costing.egg_revenue(self.w["flock"]), Decimal("2600.00"))      # 2,500 eggs + 100 freight
        ret = LayerEggSaleReturn.objects.create(date=date(2026, 5, 6), sale=sale)
        LayerEggSaleReturnLine.objects.create(sale_return=ret, grade=self.w["grades"]["M"], quantity=50)
        ret.recalculate()
        ret.save()
        post(ret, self.admin)
        self.assertEqual(costing.egg_revenue(self.w["flock"]), Decimal("2350.00"))      # less 250 net, not 262.50

    def test_what_the_customer_owes_includes_tax_and_freight(self):
        from layer.views import customer_balances
        post(make_sale(self.w, {"M": 500}, tax=5, freight=100, freight_type="include_in_bill"), self.admin)
        row = [r for r in customer_balances(self.admin) if r["customer"] == self.w["customer"]][0]
        self.assertEqual(row["eggs"], Decimal("2725.00"))


class TaxPostingTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]
        self.company = make_chart()
        from account.models import ChartOfAccount
        self.w["customer"].save()
        children = list(ChartOfAccount.objects.filter(company=self.company, parent__system_role="SALES",
                                                      is_postable=True).order_by("code")[:3])
        self.income, self.bird_income, self.returns = children
        self.ar = posting.customer_ledger(self.w["customer"], self.company)
        spare = list(ChartOfAccount.objects.filter(company=self.company, is_postable=True)
                     .exclude(pk__in=[a.pk for a in children] + [self.ar.pk]).order_by("code")[:2])
        self.tax, self.freight = spare
        cfg = LayerPostingSettings.get_solo()
        cfg.enabled = True
        cfg.egg_sales_account, cfg.bird_sales_account, cfg.returns_account = self.income, self.bird_income, self.returns
        cfg.tax_account, cfg.freight_account = self.tax, self.freight
        cfg.save()

    def _lines(self, doc):
        v = posting.vouchers_for(doc).filter(status="Posted").get()
        return {l.account_id: (l.debit, l.credit) for l in v.lines.all()}

    def test_a_sale_posts_income_tax_and_freight_to_their_own_accounts(self):
        sale = post(make_sale(self.w, {"M": 500}, tax=5, freight=100, freight_type="include_in_bill"), self.admin)
        lines = self._lines(sale)
        self.assertEqual(lines[self.ar.id], (Decimal("2725"), 0))
        self.assertEqual(lines[self.income.id], (0, Decimal("2500")))
        self.assertEqual(lines[self.tax.id], (0, Decimal("125")))
        self.assertEqual(lines[self.freight.id], (0, Decimal("100")))

    def test_a_return_debits_returns_and_tax_and_credits_the_customer(self):
        sale = post(make_sale(self.w, {"M": 500}, tax=5), self.admin)
        ret = LayerEggSaleReturn.objects.create(date=date(2026, 5, 6), sale=sale)
        LayerEggSaleReturnLine.objects.create(sale_return=ret, grade=self.w["grades"]["M"], quantity=50)
        ret.recalculate()
        ret.save()
        post(ret, self.admin)
        lines = self._lines(ret)
        self.assertEqual(lines[self.returns.id], (Decimal("250"), 0))
        self.assertEqual(lines[self.tax.id], (Decimal("12.50"), 0))
        self.assertEqual(lines[self.ar.id], (0, Decimal("262.50")))

    def test_spent_hens_post_tax_and_freight_too(self):
        sale = post(LayerBirdSale.objects.create(
            date=DAY, flock=self.w["flock"], shed=self.w["shed_a"], customer=self.w["customer"], birds=10,
            rate=Decimal("100"), tax_percent=Decimal("5"), freight_amount=Decimal("200"),
            freight_type="include_in_bill"), self.admin)
        lines = self._lines(sale)
        self.assertEqual(lines[self.ar.id], (Decimal("1250"), 0))
        self.assertEqual(lines[self.bird_income.id], (0, Decimal("1000")))

    def test_tax_with_no_tax_account_stops_the_post_and_changes_nothing(self):
        LayerPostingSettings.objects.update(tax_account=None)
        with self.assertRaises(ValidationError) as ctx:
            post(make_sale(self.w, {"M": 500}, tax=5), self.admin)
        self.assertIn("output tax", str(ctx.exception))
        self.assertEqual(held(self.w, "M"), Decimal("1500"))

    def test_a_sale_without_tax_does_not_need_a_tax_account(self):
        LayerPostingSettings.objects.update(tax_account=None, freight_account=None)
        sale = post(make_sale(self.w, {"M": 500}), self.admin)
        self.assertEqual(self._lines(sale)[self.income.id], (0, Decimal("2500")))

    def test_settings_page_saves_the_tax_and_freight_accounts(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("layer_workflow_settings_save"), {
            "section": "posting", "posting_enabled": "on", "egg_sales_account": self.income.pk,
            "tax_account": self.tax.pk, "freight_account": self.freight.pk})
        cfg = LayerPostingSettings.get_solo()
        self.assertEqual((cfg.tax_account, cfg.freight_account), (self.tax, self.freight))
