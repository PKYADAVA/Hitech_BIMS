"""Flock expense posting, valuing unsold eggs in the profit figure, and budget against actual."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from layer import workflow
from layer.models import (LayerEggCollection, LayerEggRate, LayerEggSale, LayerEggSaleLine, LayerExpenseCategory,
                          LayerFlock, LayerFlockBudget, LayerFlockExpense, LayerPostingSettings, WorkflowDocument)
from layer.services import costing, posting
from layer.tests.factories import (make_chart, make_placement, make_receipt, plain_user, post, sales_world)

D = date(2026, 3, 10)
DAY = date(2026, 5, 10)                      # inside the 2026-27 financial year the chart test sets up


def make_expense(w, category, amount="1500", day=DAY, **kw):
    return LayerFlockExpense.objects.create(date=day, flock=w["flock"], category=category,
                                            amount=Decimal(amount), **kw)


class ExpensePostingTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]
        self.company = make_chart()
        from account.models import ChartOfAccount
        spare = list(ChartOfAccount.objects.filter(company=self.company, is_postable=True).order_by("code")[:3])
        self.expense_account, self.credit_account, self.other_account = spare
        self.category = LayerExpenseCategory.objects.create(name="Labour", ledger_account=self.expense_account)
        cfg = LayerPostingSettings.get_solo()
        cfg.enabled, cfg.expense_credit_account = True, self.credit_account
        cfg.save()

    def _lines(self, doc):
        v = posting.vouchers_for(doc).filter(status="Posted").get()
        return v, {l.account_id: (l.debit, l.credit) for l in v.lines.all()}

    def test_an_expense_debits_its_category_account_and_credits_the_chosen_account(self):
        e = post(make_expense(self.w, self.category, payee="Ram Lal"), self.admin)
        v, lines = self._lines(e)
        self.assertEqual(lines[self.expense_account.id], (Decimal("1500"), 0))
        self.assertEqual(lines[self.credit_account.id], (0, Decimal("1500")))
        self.assertEqual(v.reference, e.expense_no)

    def test_nothing_posts_while_the_switch_is_off_or_before_the_cutoff(self):
        LayerPostingSettings.objects.update(enabled=False)
        self.assertFalse(posting.vouchers_for(post(make_expense(self.w, self.category), self.admin)).exists())
        LayerPostingSettings.objects.update(enabled=True, cutoff_date=date(2026, 6, 1))
        self.assertFalse(posting.vouchers_for(post(make_expense(self.w, self.category), self.admin)).exists())

    def test_a_category_with_no_expense_account_stops_the_post(self):
        bare = LayerExpenseCategory.objects.create(name="Misc")
        with self.assertRaises(ValidationError) as ctx:
            post(make_expense(self.w, bare), self.admin)
        self.assertIn("no expense account", str(ctx.exception))
        self.assertEqual(LayerFlockExpense.objects.get().status, WorkflowDocument.SUBMITTED)

    def test_no_credit_account_in_settings_stops_the_post(self):
        LayerPostingSettings.objects.update(expense_credit_account=None)
        with self.assertRaises(ValidationError) as ctx:
            post(make_expense(self.w, self.category), self.admin)
        self.assertIn("flock expense credit", str(ctx.exception))

    def test_cancelling_cancels_the_voucher(self):
        e = post(make_expense(self.w, self.category), self.admin)
        workflow.transition(e, "cancel", self.admin, reason="Wrong flock")
        self.assertFalse(posting.vouchers_for(e).filter(status="Posted").exists())

    def test_correcting_a_posted_expense_reposts_it_at_the_new_amount(self):
        e = post(make_expense(self.w, self.category), self.admin)
        self.client.force_login(self.admin)
        self.client.post(reverse("layer_flock_expense_edit", args=[e.pk]), {
            "date": "2026-05-10", "flock": self.w["flock"].pk, "category": self.category.pk, "amount": "1800",
            "amend_reason": "Bill was 1,800"})
        _, lines = self._lines(e)
        self.assertEqual(lines[self.expense_account.id], (Decimal("1800"), 0))
        self.assertEqual(posting.vouchers_for(e).count(), 2)

    def test_the_category_screen_and_settings_carry_the_accounts(self):
        self.client.force_login(self.admin)
        form = self.client.get(reverse("layer_expense_category_add")).context["form"]
        self.assertIn("ledger_account", form.fields)
        self.assertContains(self.client.get(reverse("layer_expense_category_list")), self.expense_account.description)
        self.client.post(reverse("layer_workflow_settings_save"), {
            "section": "posting", "posting_enabled": "on", "expense_credit_account": self.other_account.pk})
        self.assertEqual(LayerPostingSettings.get_solo().expense_credit_account, self.other_account)


class UnsoldEggValueTests(TestCase):
    def setUp(self):
        self.w = sales_world()                          # 3,100 graded eggs in the store at 4.00 = 12,400
        self.admin = self.w["admin"]
        self.flock = self.w["flock"]

    def test_unsold_eggs_are_valued_at_the_inventorys_book_value(self):
        self.assertEqual(costing.egg_stock_value(self.w["farm"]), Decimal("12400"))
        r = costing.summary(self.flock)
        self.assertEqual(r["stock_value"], Decimal("12400.00"))
        self.assertEqual(r["profit_with_stock"], r["profit"] + Decimal("12400.00"))

    def test_selling_eggs_takes_them_out_of_the_stock_value(self):
        sale = LayerEggSale.objects.create(date=date(2026, 5, 4), farm=self.w["farm"], customer=self.w["customer"])
        g = self.w["grades"]["M"]
        LayerEggSaleLine.objects.create(sale=sale, grade=g, quantity=500, rate=Decimal("5"))
        sale.recalculate()
        sale.save()
        post(sale, self.admin)
        r = costing.summary(self.flock)
        self.assertEqual(r["stock_value"], Decimal("10400.00"))              # 2,600 eggs left at 4.00
        self.assertEqual(r["revenue"], Decimal("2500.00"))

    def test_two_flocks_share_the_stock_by_the_eggs_each_collected(self):
        b = LayerFlock.objects.create(name="F-B", farm=self.w["farm"], breed=self.w["breed"])
        wb = {**self.w, "flock": b}
        receipt = post(make_receipt(wb, qty=3000, free=0, dead=0), self.admin)
        post(make_placement(wb, receipt, self.w["shed_b"], 3000), self.admin)
        post(LayerEggCollection.objects.create(date=D, flock=b, shed=self.w["shed_b"], round=self.w["morning"],
                                               good=1000), self.admin)         # 1,000 of 4,100 gradeable
        a_share = costing.summary(self.flock)["stock_value"]
        b_share = costing.summary(b)["stock_value"]
        total = costing.egg_stock_value(self.w["farm"])                        # 12,400 graded + 1,000 ungraded at 4.00
        self.assertEqual(total, Decimal("16400"))
        self.assertEqual((a_share, b_share), (Decimal("12400.00"), Decimal("4000.00")))   # 16,400 x 3,100/4,100 and 1,000/4,100

    def test_a_past_cutoff_date_has_no_stock_figure(self):
        r = costing.summary(self.flock, end=date(2026, 4, 1))
        self.assertIsNone(r["stock_value"])
        self.assertIsNone(r["profit_with_stock"])

    def test_a_farm_without_an_egg_store_has_no_stock_value(self):
        from layer.models import LayerFarm
        bare = LayerFarm.objects.create(name="Bare Farm", branch=self.w["branch"])
        self.assertEqual(costing.egg_stock_value(bare), 0)

    def test_the_profit_report_and_flock_page_show_it(self):
        self.client.force_login(self.admin)
        resp = self.client.get(reverse("layer_flock_profit_report"))
        total = [r for r in resp.context["rows"] if r[0] != "Total"][0]
        self.assertEqual(total[-2], "12,400.00")
        html = self.client.get(reverse("layer_flock_detail", args=[self.flock.pk])).content.decode()
        self.assertIn("with unsold eggs", html)
        self.assertIn("12400.00", html.replace(",", ""))


class BudgetTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]
        self.flock = self.w["flock"]
        cat = LayerExpenseCategory.objects.create(name="Labour")
        post(LayerFlockExpense.objects.create(date=D, flock=self.flock, category=cat, amount=Decimal("20000")),
             self.admin)
        self.budget = LayerFlockBudget.objects.create(flock=self.flock, chicks=Decimal("400000"),
                                                      feed=Decimal("1000"), medicine=Decimal("500"),
                                                      other=Decimal("15000"), eggs=100000, revenue=Decimal("500000"))

    def _rows(self):
        return {r["label"]: r for r in costing.budget_rows(self.flock)}

    def test_each_line_shows_budget_actual_variance_and_share_used(self):
        rows = self._rows()
        self.assertEqual((rows["Chicks"]["budget"], rows["Chicks"]["actual"], rows["Chicks"]["variance"]),
                         (Decimal("400000"), Decimal("385000.00"), Decimal("-15000.00")))
        self.assertEqual(rows["Other costs"]["variance"], Decimal("5000.00"))             # overspent
        self.assertEqual(rows["Other costs"]["used_pct"], Decimal("133.33"))
        self.assertEqual(rows["Total cost"]["budget"], Decimal("416500"))
        self.assertEqual((rows["Eggs laid"]["budget"], rows["Eggs laid"]["actual"]), (100000, 3100))
        self.assertEqual(rows["Profit"]["budget"], Decimal("83500"))                      # 500,000 - 416,500

    def test_a_flock_with_no_budget_has_none_and_an_inactive_one_is_ignored(self):
        other = LayerFlock.objects.create(name="NoBudget", farm=self.w["farm"], breed=self.w["breed"])
        self.assertIsNone(costing.budget_rows(other))
        LayerFlockBudget.objects.filter(pk=self.budget.pk).update(is_active=False)
        self.assertIsNone(costing.budget_rows(self.flock))

    def test_a_zero_budget_line_shows_no_percentage_rather_than_dividing(self):
        LayerFlockBudget.objects.filter(pk=self.budget.pk).update(medicine=0)
        self.assertIsNone(self._rows()["Medicine"]["used_pct"])

    def test_a_loss_budget_shows_no_percentage(self):
        self.assertEqual(self._rows()["Profit"]["budget"], Decimal("83500"))
        LayerFlockBudget.objects.filter(pk=self.budget.pk).update(revenue=Decimal("100000"))     # budgets a 316,500 loss
        profit = self._rows()["Profit"]
        self.assertEqual(profit["budget"], Decimal("-316500"))
        self.assertIsNone(profit["used_pct"])                       # a ratio of two losses means nothing

    def test_one_budget_per_flock(self):
        self.client.force_login(self.admin)
        form = self.client.get(reverse("layer_flock_budget_add")).context["form"]
        self.assertNotIn(self.flock, list(form.fields["flock"].queryset))
        resp = self.client.get(reverse("layer_flock_budget_edit", args=[self.budget.pk]))
        self.assertIn(self.flock, list(resp.context["form"].fields["flock"].queryset))

    def test_screens(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("layer_flock_budget_list")).status_code, 200)
        resp = self.client.get(reverse("layer_budget_report"))
        self.assertEqual(resp.status_code, 200)
        line = resp.context["rows"][0]
        self.assertEqual(tuple(line[:4]), (self.flock.name, "4,16,500.00", "4,05,000.00", "-11,500.00"))
        detail = self.client.get(reverse("layer_budget_report"), {"flock": self.flock.pk})
        self.assertEqual([r[0] for r in detail.context["rows"]],
                         ["Chicks", "Feed", "Medicine", "Other costs", "Total cost", "Eggs laid", "Revenue", "Profit"])
        self.assertEqual(self.client.get(reverse("layer_budget_report"), {"export": "excel"}).status_code, 200)
        none = LayerFlock.objects.create(name="NoBudget", farm=self.w["farm"], breed=self.w["breed"])
        self.assertContains(self.client.get(reverse("layer_budget_report"), {"flock": none.pk}), "no active budget")

    def test_the_form_saves_a_budget(self):
        self.client.force_login(self.admin)
        other = LayerFlock.objects.create(name="Another", farm=self.w["farm"], breed=self.w["breed"])
        resp = self.client.post(reverse("layer_flock_budget_add"), {
            "flock": other.pk, "chicks": "100", "feed": "200", "medicine": "0", "other": "0", "eggs": "5000",
            "revenue": "9000", "is_active": "on"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(LayerFlockBudget.objects.get(flock=other).eggs, 5000)

    def test_other_units_do_not_see_budgets(self):
        from layer.models import LayerBranchAccess
        from layer.tests.factories import make_branch
        from user.models import GroupTabPermission
        group = Group.objects.create(name="Elsewhere")
        LayerBranchAccess.objects.create(group=group).branches.add(make_branch("Other Unit"))
        for tab in ("layer_flock_budget_list", "layer_budget_report"):
            GroupTabPermission.objects.create(group=group, tab_code=tab, can_view=True, can_print=True)
        self.client.force_login(plain_user("outsider", [group]))
        self.assertEqual(list(self.client.get(reverse("layer_budget_report")).context["rows"]), [])
        self.assertEqual(list(self.client.get(reverse("layer_flock_budget_list")).context["page_obj"]), [])
