"""Phase 4: rates, egg sales, returns, receipts, spent-hen sales, flock closure, the
ledger posting behind its switch, and the sales reports."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from inventory.models import warehouse_item_stock
from layer import formats
from layer import workflow
from layer.models import (LayerBirdLedger, LayerBirdSale, LayerCustomerReceipt, LayerEggRate, LayerEggSale,
                          LayerEggSaleLine, LayerEggSaleReturn, LayerEggSaleReturnLine, LayerFlock,
                          LayerFlockClosure, LayerHealthEvent, LayerPostingSettings,
                          LayerVaccinationSchedule, WorkflowDocument)
from layer.services import posting
from layer.tests.factories import make_chart, make_customer, plain_user, post, sales_world

SALE_DAY = date(2026, 5, 4)


def held(w, code):
    return warehouse_item_stock(w["grades"][code].item_id, w["egg_store"].pk)


def make_sale(w, qty=None, day=SALE_DAY, customer=None, **kw):
    sale = LayerEggSale.objects.create(date=day, farm=w["farm"], customer=customer or w["customer"], **kw)
    for code, n in (qty or {"M": 500, "L": 200}).items():
        grade = w["grades"][code]
        LayerEggSaleLine.objects.create(sale=sale, grade=grade, quantity=n,
                                        rate=LayerEggRate.rate_for(grade, sale.customer, day))
    sale.recalculate()
    sale.save()
    return sale


class RateTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.m = self.w["grades"]["M"]

    def test_the_general_rate_applies_to_everyone(self):
        self.assertEqual(LayerEggRate.rate_for(self.m, self.w["customer"], SALE_DAY), Decimal("5"))

    def test_a_customer_rate_beats_the_general_rate_but_only_for_that_customer(self):
        LayerEggRate.objects.create(grade=self.m, customer=self.w["customer"], effective_from=date(2026, 2, 1),
                                    rate_per_egg=Decimal("4.5"))
        self.assertEqual(LayerEggRate.rate_for(self.m, self.w["customer"], SALE_DAY), Decimal("4.5"))
        self.assertEqual(LayerEggRate.rate_for(self.m, make_customer(), SALE_DAY), Decimal("5"))

    def test_the_latest_started_rate_wins_and_a_future_one_waits(self):
        LayerEggRate.objects.create(grade=self.m, effective_from=date(2026, 4, 1), rate_per_egg=Decimal("5.5"))
        LayerEggRate.objects.create(grade=self.m, effective_from=date(2026, 12, 1), rate_per_egg=Decimal("9"))
        self.assertEqual(LayerEggRate.rate_for(self.m, None, SALE_DAY), Decimal("5.5"))
        self.assertEqual(LayerEggRate.rate_for(self.m, None, date(2026, 3, 1)), Decimal("5"))

    def test_no_rate_means_none(self):
        self.assertIsNone(LayerEggRate.rate_for(self.m, None, date(2025, 1, 1)))

    def test_an_inactive_rate_is_ignored(self):
        LayerEggRate.objects.filter(grade=self.m).update(is_active=False)
        self.assertIsNone(LayerEggRate.rate_for(self.m, None, SALE_DAY))

    def test_a_duplicate_general_rate_is_refused_by_the_form(self):
        from layer.forms import LayerEggRateForm
        form = LayerEggRateForm({"grade": self.m.pk, "effective_from": "2026-01-01", "rate_per_egg": "7"})
        self.assertFalse(form.is_valid())


class EggSaleTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)

    def test_posting_a_sale_issues_the_eggs_and_totals_the_amount(self):
        sale = post(make_sale(self.w), self.admin)
        self.assertEqual((held(self.w, "M"), held(self.w, "L"), held(self.w, "S")),
                         (Decimal("1000"), Decimal("1100"), Decimal("300")))
        self.assertEqual((sale.total_eggs, sale.total_amount), (700, Decimal("3700.00")))   # 500x5 + 200x6
        self.assertEqual(sorted(l.kind for l in sale.stock_links()), ["issue", "issue"])
        self.assertIn("700", sale.narration)

    def test_a_sale_the_store_cannot_cover_moves_nothing(self):
        sale = make_sale(self.w, {"M": 99999})
        with self.assertRaises(ValidationError):
            post(sale, self.admin)
        sale.refresh_from_db()
        self.assertEqual(sale.status, WorkflowDocument.SUBMITTED)
        self.assertEqual(held(self.w, "M"), Decimal("1500"))
        self.assertFalse(sale.stock_links().exists())

    def test_a_sale_with_no_lines_cannot_be_posted(self):
        sale = LayerEggSale.objects.create(date=SALE_DAY, farm=self.w["farm"], customer=self.w["customer"])
        with self.assertRaises(ValidationError):
            post(sale, self.admin)

    def test_cancelling_a_sale_puts_the_eggs_back(self):
        sale = post(make_sale(self.w), self.admin)
        workflow.transition(sale, "cancel", self.admin, reason="Customer refused")
        self.assertEqual((held(self.w, "M"), held(self.w, "L")), (Decimal("1500"), Decimal("1300")))

    def test_the_form_takes_the_rate_from_the_master_when_left_blank(self):
        m = self.w["grades"]["M"]
        resp = self.client.post(reverse("layer_egg_sale_add"), {
            "date": "2026-05-04", "farm": self.w["farm"].pk, "customer": self.w["customer"].pk,
            f"qty_{m.pk}": 400, "then": "post"})
        self.assertEqual(resp.status_code, 302)
        sale = LayerEggSale.objects.get()
        self.assertEqual((sale.status, sale.total_amount), (WorkflowDocument.POSTED, Decimal("2000.00")))
        self.assertEqual(sale.lines.get().rate, Decimal("5"))

    def test_a_grade_with_no_rate_asks_for_one(self):
        LayerEggRate.objects.all().delete()
        m = self.w["grades"]["M"]
        resp = self.client.post(reverse("layer_egg_sale_add"), {
            "date": "2026-05-04", "farm": self.w["farm"].pk, "customer": self.w["customer"].pk, f"qty_{m.pk}": 400})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "No rate is set for grade")
        self.assertFalse(LayerEggSale.objects.exists())

    def test_an_explicit_rate_overrides_the_master(self):
        m = self.w["grades"]["M"]
        self.client.post(reverse("layer_egg_sale_add"), {
            "date": "2026-05-04", "farm": self.w["farm"].pk, "customer": self.w["customer"].pk,
            f"qty_{m.pk}": 100, f"rate_{m.pk}": "4.25"})
        self.assertEqual(LayerEggSale.objects.get().total_amount, Decimal("425.00"))

    def test_the_sale_form_cannot_be_future_dated(self):
        m = self.w["grades"]["M"]
        resp = self.client.post(reverse("layer_egg_sale_add"), {
            "date": "2030-01-01", "farm": self.w["farm"].pk, "customer": self.w["customer"].pk, f"qty_{m.pk}": 10})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(LayerEggSale.objects.exists())

    # -- the egg-withdrawal hold ---------------------------------------------------------
    def _laying_recently(self):
        from layer.models import LayerEggCollection
        post(LayerEggCollection.objects.create(date=date(2026, 5, 3), flock=self.w["flock"], shed=self.w["shed_a"],
                                               round=self.w["morning"], good=100), self.admin)

    def _withdrawal(self):
        self._laying_recently()
        sched = LayerVaccinationSchedule.objects.create(name="Antibiotic", age_days=1, item=self.w["vaccine"],
                                                        withdrawal_days=10)
        post(LayerHealthEvent.objects.create(
            date=SALE_DAY, flock=self.w["flock"], shed=self.w["shed_a"], kind="vaccination", schedule=sched,
            item=self.w["medicine"], quantity=1, birds_treated=100, withdrawal_days=10), self.admin)

    def test_a_flock_in_withdrawal_blocks_the_farms_egg_sales(self):
        self._withdrawal()
        sale = make_sale(self.w)
        with self.assertRaises(ValidationError) as ctx:
            post(sale, self.admin)
        self.assertIn("withdrawal", str(ctx.exception))
        self.assertEqual(held(self.w, "M"), Decimal("1500"))

    def test_a_flock_that_has_not_laid_recently_does_not_hold_up_sales(self):
        sched = LayerVaccinationSchedule.objects.create(name="Antibiotic", age_days=1, item=self.w["vaccine"],
                                                        withdrawal_days=10)
        post(LayerHealthEvent.objects.create(
            date=SALE_DAY, flock=self.w["flock"], shed=self.w["shed_a"], kind="vaccination", schedule=sched,
            item=self.w["medicine"], quantity=1, birds_treated=100, withdrawal_days=10), self.admin)
        sale = post(make_sale(self.w), self.admin)      # its last collection was in March
        self.assertEqual(sale.status, WorkflowDocument.POSTED)

    def test_a_recorded_reason_lets_the_sale_through(self):
        self._withdrawal()
        sale = make_sale(self.w, hold_override_reason="Eggs are from the other flock")
        post(sale, self.admin)
        self.assertEqual(held(self.w, "M"), Decimal("1000"))

    def test_the_hold_ends_when_the_withdrawal_does(self):
        self._withdrawal()
        sale = post(make_sale(self.w, day=date(2026, 5, 20)), self.admin)
        self.assertEqual(sale.status, WorkflowDocument.POSTED)


class ReturnTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]
        self.sale = post(make_sale(self.w), self.admin)          # 500 M @5, 200 L @6

    def _return(self, qty, day=date(2026, 5, 6)):
        ret = LayerEggSaleReturn.objects.create(date=day, sale=self.sale, reason="Cracked in transit")
        for code, n in qty.items():
            LayerEggSaleReturnLine.objects.create(sale_return=ret, grade=self.w["grades"][code], quantity=n)
        ret.recalculate()
        ret.save()
        return ret

    def test_a_return_restocks_the_eggs_and_credits_at_the_sale_price(self):
        ret = post(self._return({"M": 50, "L": 10}), self.admin)
        self.assertEqual((held(self.w, "M"), held(self.w, "L")), (Decimal("1050"), Decimal("1110")))
        self.assertEqual(ret.total_amount, Decimal("310.00"))                    # 50x5 + 10x6
        self.assertIn("Cracked in transit", ret.narration)

    def test_a_return_cannot_exceed_what_was_sold_less_earlier_returns(self):
        post(self._return({"M": 450}), self.admin)
        with self.assertRaises(ValidationError) as ctx:
            post(self._return({"M": 51}), self.admin)
        self.assertIn("50 eggs of 500", str(ctx.exception))

    def test_a_grade_that_was_not_sold_cannot_be_returned(self):
        with self.assertRaises(ValidationError):
            post(self._return({"S": 5}), self.admin)

    def test_a_return_needs_a_posted_sale(self):
        draft = make_sale(self.w)
        ret = LayerEggSaleReturn.objects.create(date=date(2026, 5, 6), sale=draft)
        LayerEggSaleReturnLine.objects.create(sale_return=ret, grade=self.w["grades"]["M"], quantity=5)
        with self.assertRaises(ValidationError):
            post(ret, self.admin)

    def test_cancelling_a_return_takes_the_eggs_out_again(self):
        ret = post(self._return({"M": 50}), self.admin)
        workflow.transition(ret, "cancel", self.admin, reason="Wrong sale")
        self.assertEqual(held(self.w, "M"), Decimal("1000"))

    def test_a_sale_with_a_live_return_cannot_be_cancelled(self):
        post(self._return({"M": 50}), self.admin)
        with self.assertRaises(ValidationError):
            workflow.transition(self.sale, "cancel", self.admin, reason="oops")
        self.assertEqual(held(self.w, "M"), Decimal("1050"))

    def test_the_return_form_limits_each_grade_to_what_is_left(self):
        self.client.force_login(self.admin)
        m = self.w["grades"]["M"]
        resp = self.client.post(reverse("layer_egg_sale_return_add"), {
            "date": "2026-05-06", "sale": self.sale.pk, f"qty_{m.pk}": 501})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Only 500 eggs")
        resp = self.client.post(reverse("layer_egg_sale_return_add"), {
            "date": "2026-05-06", "sale": self.sale.pk, f"qty_{m.pk}": 20, "then": "post"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(LayerEggSaleReturn.objects.get().status, WorkflowDocument.POSTED)

    def test_a_return_cannot_be_dated_before_its_sale(self):
        ret = self._return({"M": 5}, day=date(2026, 5, 1))
        with self.assertRaises(ValidationError):
            ret.full_clean()


class SpentHenAndClosureTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]
        self.flock, self.shed = self.w["flock"], self.w["shed_a"]

    def _sell(self, birds, **kw):
        return LayerBirdSale.objects.create(date=SALE_DAY, flock=self.flock, shed=self.shed,
                                            customer=self.w["customer"], birds=birds,
                                            rate=kw.pop("rate", Decimal("120")), **kw)

    def test_selling_spent_hens_takes_them_off_the_shed(self):
        sale = post(self._sell(1000), self.admin)
        self.assertEqual(self.flock.live_birds(), 5000)
        self.assertEqual(sale.amount, Decimal("120000.00"))
        self.assertTrue(LayerBirdLedger.objects.filter(movement_type="sale", quantity=-1000).exists())

    def test_the_rate_can_be_per_kg(self):
        sale = post(self._sell(100, rate_basis="kg", weight_kg=Decimal("180"), rate=Decimal("95")), self.admin)
        self.assertEqual(sale.amount, Decimal("17100.00"))

    def test_a_per_kg_sale_needs_a_weight(self):
        with self.assertRaises(ValidationError):
            self._sell(100, rate_basis="kg").full_clean()

    def test_more_birds_than_the_shed_holds_cannot_be_sold(self):
        with self.assertRaises(ValidationError):
            post(self._sell(6001), self.admin)
        self.assertEqual(self.flock.live_birds(), 6000)

    def test_cancelling_a_bird_sale_puts_the_birds_back_with_a_reversal(self):
        sale = post(self._sell(1000), self.admin)
        workflow.transition(sale, "cancel", self.admin, reason="Buyer backed out")
        self.assertEqual(self.flock.live_birds(), 6000)
        self.assertEqual(LayerBirdLedger.objects.filter(movement_type="sale").count(), 2)

    def test_a_flock_with_birds_cannot_be_closed(self):
        closure = LayerFlockClosure.objects.create(date=SALE_DAY, flock=self.flock)
        with self.assertRaises(ValidationError) as ctx:
            post(closure, self.admin)
        self.assertIn("6,000 birds", str(ctx.exception))
        self.flock.refresh_from_db()
        self.assertEqual(self.flock.status, LayerFlock.ACTIVE)

    def test_selling_the_last_birds_lets_the_flock_close(self):
        post(self._sell(6000), self.admin)
        closure = post(LayerFlockClosure.objects.create(date=SALE_DAY, flock=self.flock, reason="sold_out"),
                       self.admin)
        self.flock.refresh_from_db()
        self.assertEqual(self.flock.status, LayerFlock.CLOSED)
        self.assertIn("sold out", closure.narration)

    def test_a_closed_flock_cannot_be_closed_twice_and_cancelling_reopens_it(self):
        post(self._sell(6000), self.admin)
        closure = post(LayerFlockClosure.objects.create(date=SALE_DAY, flock=self.flock), self.admin)
        with self.assertRaises(ValidationError):
            LayerFlockClosure(date=SALE_DAY, flock=self.flock).validate_constraints()
        workflow.transition(closure, "cancel", self.admin, reason="Closed by mistake")
        self.flock.refresh_from_db()
        self.assertEqual(self.flock.status, LayerFlock.ACTIVE)


class PostingTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]
        self.company = make_chart()
        from account.models import ChartOfAccount
        self.acct = lambda role: ChartOfAccount.objects.get(company=self.company, system_role=role)
        self.cash = ChartOfAccount.objects.get(company=self.company, system_role="CASH_IN_HAND")
        self.w["customer"].save()            # the chart exists now, so the customer's ledger is made
        income = list(ChartOfAccount.objects.filter(company=self.company, parent__system_role="SALES",
                                                    is_postable=True).order_by("code")[:3])
        self.egg_income, self.bird_income, self.returns = income
        self.ar = posting.customer_ledger(self.w["customer"], self.company)

    def _on(self, cutoff=None):
        cfg = LayerPostingSettings.get_solo()
        cfg.enabled, cfg.cutoff_date = True, cutoff
        cfg.egg_sales_account, cfg.bird_sales_account, cfg.returns_account = (
            self.egg_income, self.bird_income, self.returns)
        cfg.save()

    def _lines(self, doc):
        v = posting.vouchers_for(doc).filter(status="Posted").get()
        return v, {l.account_id: (l.debit, l.credit) for l in v.lines.all()}

    def test_nothing_posts_while_the_switch_is_off(self):
        post(make_sale(self.w), self.admin)
        self.assertFalse(posting.vouchers_for(LayerEggSale.objects.get()).exists())

    def test_a_sale_debits_receivable_and_credits_sales_when_on(self):
        self._on()
        sale = post(make_sale(self.w), self.admin)
        v, lines = self._lines(sale)
        self.assertEqual(lines[self.ar.id], (Decimal("3700"), 0))
        self.assertEqual(lines[self.egg_income.id], (0, Decimal("3700")))
        self.assertEqual(v.reference, sale.sale_no)
        self.assertIn(self.w["customer"].name, " ".join(l.narration for l in v.lines.all()))

    def test_a_return_debits_sales_returns_and_credits_receivable(self):
        self._on()
        sale = post(make_sale(self.w), self.admin)
        ret = LayerEggSaleReturn.objects.create(date=date(2026, 5, 6), sale=sale)
        LayerEggSaleReturnLine.objects.create(sale_return=ret, grade=self.w["grades"]["M"], quantity=50)
        ret.recalculate()
        ret.save()
        post(ret, self.admin)
        _, lines = self._lines(ret)
        self.assertEqual(lines[self.returns.id], (Decimal("250"), 0))
        self.assertEqual(lines[self.ar.id], (0, Decimal("250")))

    def test_a_receipt_debits_the_bank_and_credits_receivable(self):
        self._on()
        rec = post(LayerCustomerReceipt.objects.create(
            date=date(2026, 5, 10), farm=self.w["farm"], customer=self.w["customer"], amount=Decimal("1500"),
            account=self.cash), self.admin)
        _, lines = self._lines(rec)
        self.assertEqual(lines[self.cash.id], (Decimal("1500"), 0))
        self.assertEqual(lines[self.ar.id], (0, Decimal("1500")))

    def test_spent_hens_post_too(self):
        self._on()
        sale = post(LayerBirdSale.objects.create(date=SALE_DAY, flock=self.w["flock"], shed=self.w["shed_a"],
                                                 customer=self.w["customer"], birds=10, rate=Decimal("100")),
                    self.admin)
        _, lines = self._lines(sale)
        self.assertEqual(lines[self.bird_income.id], (0, Decimal("1000")))

    def test_nothing_dated_before_the_cutoff_is_posted(self):
        self._on(cutoff=date(2026, 6, 1))
        sale = post(make_sale(self.w), self.admin)
        self.assertFalse(posting.vouchers_for(sale).exists())
        late = post(make_sale(self.w, {"S": 10}, day=date(2026, 6, 2)), self.admin)
        self.assertEqual(posting.vouchers_for(late).filter(status="Posted").count(), 1)

    def test_cancelling_cancels_the_voucher_even_after_the_switch_is_turned_off(self):
        self._on()
        sale = post(make_sale(self.w), self.admin)
        LayerPostingSettings.objects.update(enabled=False)
        workflow.transition(sale, "cancel", self.admin, reason="Cancelled")
        self.assertFalse(posting.vouchers_for(sale).filter(status="Posted").exists())

    def test_correcting_a_posted_sale_reposts_at_the_new_amount(self):
        self._on()
        sale = post(make_sale(self.w), self.admin)
        self.client.force_login(self.admin)
        m, l = self.w["grades"]["M"], self.w["grades"]["L"]
        self.client.post(reverse("layer_egg_sale_edit", args=[sale.pk]), {
            "date": "2026-05-04", "farm": self.w["farm"].pk, "customer": self.w["customer"].pk,
            f"qty_{m.pk}": 100, f"qty_{l.pk}": 200, "amend_reason": "Quantity corrected"})
        sale.refresh_from_db()
        self.assertEqual(sale.total_amount, Decimal("1700.00"))
        self.assertEqual(held(self.w, "M"), Decimal("1400"))
        _, lines = self._lines(sale)                                       # exactly one live voucher
        self.assertEqual(lines[self.egg_income.id], (0, Decimal("1700")))
        self.assertEqual(posting.vouchers_for(sale).count(), 2)            # the old one is cancelled, not edited

    def test_deleting_a_posted_sale_cancels_its_voucher_and_restocks(self):
        self._on()
        sale = post(make_sale(self.w), self.admin)
        pk, number = sale.pk, sale.sale_no
        workflow.remove(sale, self.admin, "Duplicate")
        self.assertFalse(LayerEggSale.objects.filter(pk=pk).exists())
        self.assertEqual(held(self.w, "M"), Decimal("1500"))
        from account.models import Voucher
        self.assertFalse(Voucher.objects.filter(reference=number, status="Posted").exists())

    def test_a_missing_receivable_account_stops_the_post_and_changes_nothing(self):
        self._on()
        from account.models import ChartOfAccount
        LayerPostingSettings.objects.update(egg_sales_account=None)
        with self.assertRaises(ValidationError) as ctx:
            post(make_sale(self.w), self.admin)
        self.assertIn("egg sales", str(ctx.exception))
        self.assertEqual(held(self.w, "M"), Decimal("1500"))               # the stock issue rolled back too

    def test_a_customer_without_a_ledger_cannot_be_posted_to(self):
        self._on()
        from account.models import ChartOfAccount
        ChartOfAccount.objects.filter(pk=self.ar.pk).delete()
        with self.assertRaises(ValidationError) as ctx:
            post(make_sale(self.w), self.admin)
        self.assertIn("no ledger under Accounts Receivable", str(ctx.exception))
        self.assertEqual(held(self.w, "M"), Decimal("1500"))

    def test_the_settings_page_saves_the_switch_and_cutoff(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("layer_workflow_settings_save"), {
            "section": "posting", "posting_enabled": "on", "posting_cutoff": "2026-04-01", "egg_sales_account": self.egg_income.pk})
        cfg = LayerPostingSettings.get_solo()
        self.assertTrue(cfg.enabled)
        self.assertEqual(cfg.egg_sales_account, self.egg_income)
        self.assertEqual(cfg.cutoff_date, date(2026, 4, 1))
        self.client.post(reverse("layer_workflow_settings_save"), {"section": "posting"})
        self.assertFalse(LayerPostingSettings.get_solo().enabled)


class ReportAndPageTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)
        sale = post(make_sale(self.w), self.admin)                           # 3,700
        ret = LayerEggSaleReturn.objects.create(date=date(2026, 5, 6), sale=sale)
        LayerEggSaleReturnLine.objects.create(sale_return=ret, grade=self.w["grades"]["M"], quantity=50)
        ret.recalculate()
        ret.save()
        post(ret, self.admin)                                                # -250
        post(LayerBirdSale.objects.create(date=SALE_DAY, flock=self.w["flock"], shed=self.w["shed_a"],
                                          customer=self.w["customer"], birds=10, rate=Decimal("100")), self.admin)
        from account.models import AccountType, ChartOfAccount, CompanyProfile
        atype = AccountType.objects.first() or AccountType.objects.create(code="AST", name="Asset")
        acct = ChartOfAccount.objects.create(company=CompanyProfile.get_solo(), code="199001",
                                             description="Cash", account_type=atype)
        post(LayerCustomerReceipt.objects.create(date=date(2026, 5, 10), farm=self.w["farm"],
                                                 customer=self.w["customer"], amount=Decimal("1000"),
                                                 account=acct), self.admin)  # -1,000

    def test_the_customer_outstanding_adds_sales_and_takes_off_returns_and_receipts(self):
        from layer.views import customer_balances
        row = [r for r in customer_balances(self.admin) if r["customer"] == self.w["customer"]][0]
        self.assertEqual((row["eggs"], row["birds"], row["returns"], row["receipts"]),
                         (Decimal("3700"), Decimal("1000"), Decimal("250"), Decimal("1000")))
        self.assertEqual(row["balance"], Decimal("3450"))                    # 3,700 + 1,000 - 250 - 1,000

    def test_the_outstanding_report_honours_the_as_of_date(self):
        resp = self.client.get(reverse("layer_customer_outstanding_report"), {"as_of": "2026-05-05"})
        total = [r for r in resp.context["rows"] if r[0] == "Total"][0]
        self.assertEqual(total[5], "4,700.00")                               # before the return and the receipt

    def test_the_sales_register_nets_returns(self):
        resp = self.client.get(reverse("layer_sales_report"))
        net = [r for r in resp.context["rows"] if r[0] == "Net"][0]
        self.assertEqual(net[6], "4,450.00")                                 # 3,700 + 1,000 - 250

    def test_the_sales_register_filters_by_customer(self):
        other = make_customer()
        resp = self.client.get(reverse("layer_sales_report"), {"customer": other.pk})
        self.assertEqual(list(resp.context["rows"]), [])

    def test_every_new_page_renders(self):
        names = ["layer_egg_rate_list", "layer_egg_sale_list", "layer_egg_sale_return_list",
                 "layer_customer_receipt_list", "layer_bird_sale_list", "layer_flock_closure_list",
                 "layer_sales_report", "layer_customer_outstanding_report", "layer_workflow_settings",
                 "layer_egg_rate_add", "layer_egg_sale_add", "layer_egg_sale_return_add",
                 "layer_customer_receipt_add", "layer_bird_sale_add", "layer_flock_closure_add"]
        for name in names:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        for name, model in (("layer_egg_sale_detail", LayerEggSale), ("layer_egg_sale_return_detail", LayerEggSaleReturn),
                            ("layer_customer_receipt_detail", LayerCustomerReceipt),
                            ("layer_bird_sale_detail", LayerBirdSale)):
            self.assertEqual(self.client.get(reverse(name, args=[model.objects.get().pk])).status_code, 200, name)

    def test_the_sale_detail_lists_its_lines_and_returns(self):
        page = self.client.get(reverse("layer_egg_sale_detail", args=[LayerEggSale.objects.get().pk]))
        self.assertIn([500, "5", "2,500.00"],                                  # eggs, rate, amount
                      [[row[1], formats.number(row[2]), row[3]] for row in page.context["lines_table"]["rows"]])
        self.assertContains(page, "Returns")

    def test_other_branches_do_not_see_these_documents_or_balances(self):
        from layer.models import LayerBranchAccess
        from layer.tests.factories import make_branch
        from user.models import GroupTabPermission
        group = Group.objects.create(name="Elsewhere")
        LayerBranchAccess.objects.create(group=group).branches.add(make_branch("Elsewhere Branch"))
        for tab in ("layer_egg_sale_list", "layer_customer_outstanding_report"):
            GroupTabPermission.objects.create(group=group, tab_code=tab, can_view=True, can_print=True)
        self.client.force_login(plain_user("outsider", [group]))
        sale = LayerEggSale.objects.get()
        self.assertEqual(self.client.get(reverse("layer_egg_sale_detail", args=[sale.pk])).status_code, 404)
        self.assertEqual(list(self.client.get(reverse("layer_customer_outstanding_report")).context["rows"]), [])
