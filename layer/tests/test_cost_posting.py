"""Chick, feed and medicine cost expensed to the accounts as it is used, behind its own switch."""
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from account.models import ChartOfAccount
from layer import workflow
from layer.models import LayerFeedConsumption, LayerFlockClosure, LayerHealthEvent, LayerPostingSettings
from layer.services import posting
from layer.tests.factories import housed_world, make_chart, make_receipt, post

DAY = date(2026, 5, 4)


class CostBase(TestCase):
    def setUp(self):
        self.w = housed_world()
        self.admin = self.w["admin"]
        self.company = make_chart()
        self.w["supplier"].save()                     # the chart exists now, so the supplier's ledger is made
        accounts = list(ChartOfAccount.objects.filter(company=self.company, is_postable=True,
                                                      source_content_type__isnull=True).order_by("code")[:6])
        (self.chick_cost, self.chick_credit, self.feed_cost, self.feed_stock, self.med_cost,
         self.med_stock) = accounts
        self.client.force_login(self.admin)

    def on(self, cutoff=None, **over):
        cfg = LayerPostingSettings.get_solo()
        cfg.post_costs, cfg.costs_cutoff_date = True, cutoff
        cfg.chick_cost_account, cfg.chick_credit_account = self.chick_cost, None
        cfg.feed_cost_account, cfg.feed_stock_account = self.feed_cost, self.feed_stock
        cfg.medicine_cost_account, cfg.medicine_stock_account = self.med_cost, self.med_stock
        for name, value in over.items():
            setattr(cfg, name, value)
        cfg.save()

    def feed(self, kg="100", day=DAY):
        return LayerFeedConsumption.objects.create(date=day, flock=self.w["flock"], shed=self.w["shed_a"],
                                                   item=self.w["feed"], quantity_kg=Decimal(kg))

    def medicine(self, units="5"):
        return LayerHealthEvent.objects.create(date=DAY, flock=self.w["flock"], shed=self.w["shed_a"],
                                               item=self.w["vaccine"], quantity=Decimal(units), birds_treated=100,
                                               kind="vaccination")

    def entry(self, doc):
        voucher = posting.vouchers_for(doc).get(status="Posted")
        return voucher, {line.account_id: (line.debit, line.credit) for line in voucher.lines.all()}

    def vouchers(self, doc):
        return sorted(posting.vouchers_for(doc).values_list("status", flat=True))


class CostPostingTests(CostBase):
    def test_nothing_is_posted_until_the_switch_is_on_even_with_sales_posting_on(self):
        LayerPostingSettings.objects.filter(pk=LayerPostingSettings.get_solo().pk).update(enabled=True)
        doc = post(self.feed(), self.admin)
        self.assertFalse(posting.vouchers_for(doc).exists())

    def test_feed_is_expensed_at_what_it_issued_from_stock(self):
        self.on()
        doc = post(self.feed("100"), self.admin)                   # 100 kg bought at 40
        voucher, lines = self.entry(doc)
        self.assertEqual(lines[self.feed_cost.pk], (Decimal("4000"), 0))
        self.assertEqual(lines[self.feed_stock.pk], (0, Decimal("4000")))
        self.assertEqual((voucher.reference, voucher.voucher_type), (str(doc), "Journal"))

    def test_medicine_uses_its_own_pair_of_accounts(self):
        self.on()
        _voucher, lines = self.entry(post(self.medicine("5"), self.admin))   # 5 units at 4
        self.assertEqual(lines, {self.med_cost.pk: (Decimal("20"), 0), self.med_stock.pk: (0, Decimal("20"))})

    def test_chicks_are_credited_to_the_suppliers_own_ledger(self):
        self.on()
        receipt = post(make_receipt(self.w, qty=1000, free=0, dead=0, rate="38.50", on=DAY), self.admin)
        _voucher, lines = self.entry(receipt)
        ledger = posting.supplier_ledger(self.w["supplier"], self.company)
        self.assertEqual(lines, {self.chick_cost.pk: (Decimal("38500"), 0), ledger.pk: (0, Decimal("38500"))})

    def test_or_to_the_account_chosen_for_them(self):
        self.on(chick_credit_account=self.chick_credit)
        receipt = post(make_receipt(self.w, qty=10, free=0, dead=0, rate="40", on=DAY), self.admin)
        self.assertIn(self.chick_credit.pk, self.entry(receipt)[1])

    def test_the_cutoff_keeps_earlier_entries_out(self):
        self.on(cutoff=date(2026, 5, 5))
        self.assertFalse(posting.vouchers_for(post(self.feed(day=DAY), self.admin)).exists())
        self.assertTrue(posting.vouchers_for(post(self.feed(day=date(2026, 5, 5)), self.admin)).exists())

    def test_a_missing_account_refuses_the_post_and_moves_no_stock(self):
        self.on(feed_stock_account=None)
        doc = self.feed()
        with self.assertRaisesMessage(ValidationError, "feed stock account"):
            post(doc, self.admin)
        doc.refresh_from_db()
        self.assertNotEqual(doc.status, "posted")
        self.assertFalse(doc.stock_links().exists())
        self.assertFalse(posting.vouchers_for(doc).exists())

    def test_the_same_account_on_both_sides_is_refused(self):
        self.on(feed_stock_account=self.feed_cost)
        with self.assertRaisesMessage(ValidationError, "would cancel itself"):
            post(self.feed(), self.admin)

    def test_an_entry_with_no_financial_year_is_refused_while_the_switch_is_on(self):
        self.on()
        receipt = make_receipt(self.w, qty=10, free=0, dead=0, rate="40", on=date(2026, 3, 1))   # year starts 1 April
        with self.assertRaisesMessage(ValidationError, "No financial year covers"):
            post(receipt, self.admin)
        receipt.refresh_from_db()
        self.assertNotEqual(receipt.status, "posted")

    def test_cost_entries_are_not_listed_in_the_journal_but_are_in_the_ledger(self):
        self.on()
        doc = post(self.feed(), self.admin)
        voucher, _lines = self.entry(doc)
        listed = [row["id"] for row in self.client.get(reverse("api_voucher_list")).json()["results"]]
        self.assertNotIn(voucher.pk, listed)
        from account.services import journal
        self.assertEqual(journal.account_balance(self.feed_cost), Decimal("4000"))

    def test_cancelling_cancels_the_voucher_even_after_the_switch_is_off(self):
        self.on()
        doc = post(self.feed(), self.admin)
        LayerPostingSettings.objects.update(post_costs=False)
        workflow.transition(doc, "cancel", self.admin, reason="wrong shed")
        self.assertEqual(self.vouchers(doc), ["Cancelled"])

    def test_correcting_replaces_the_voucher_with_the_new_amount(self):
        self.on()
        doc = post(self.feed("100"), self.admin)
        doc.quantity_kg = Decimal("60")
        workflow.amend(doc, self.admin, "weighed again", doc.save)
        self.assertEqual(self.vouchers(doc), ["Cancelled", "Posted"])
        self.assertEqual(self.entry(doc)[1][self.feed_cost.pk], (Decimal("2400"), 0))

    def test_deleting_a_posted_entry_cancels_its_voucher(self):
        self.on()
        doc = post(self.feed(), self.admin)
        vouchers = list(posting.vouchers_for(doc).values_list("pk", flat=True))
        workflow.remove(doc, self.admin, "entered twice")
        from account.models import Voucher
        self.assertEqual(list(Voucher.objects.filter(pk__in=vouchers).values_list("status", flat=True)),
                         ["Cancelled"])

    def test_closing_a_flock_posts_nothing_and_needs_no_accounts(self):
        from layer.tests.factories import make_world
        self.on(feed_cost_account=None, chick_cost_account=None)
        flock = make_world()["flock"]
        closure = post(LayerFlockClosure.objects.create(date=DAY, flock=flock), self.admin)
        self.assertEqual(closure.status, "posted")
        self.assertFalse(posting.vouchers_for(closure).exists())


class SettingsPageTests(CostBase):
    def test_the_page_offers_the_switch_the_accounts_and_the_warning(self):
        response = self.client.get(reverse("layer_workflow_settings") + "?tab=posting")
        for text in ("post_costs", "costs_cutoff", "chick_cost_account", "chick_credit_account", "feed_cost_account",
                     "feed_stock_account", "medicine_cost_account", "medicine_stock_account", "counted twice"):
            self.assertContains(response, text)

    def test_saving_keeps_them_and_the_two_switches_stay_independent(self):
        self.client.post(reverse("layer_workflow_settings_save"), {
            "section": "posting", "post_costs": "on", "costs_cutoff": "2026-04-01",
            "feed_cost_account": self.feed_cost.pk, "feed_stock_account": self.feed_stock.pk})
        cfg = LayerPostingSettings.get_solo()
        self.assertEqual((cfg.post_costs, cfg.enabled, cfg.costs_cutoff_date),
                         (True, False, date(2026, 4, 1)))
        self.assertEqual((cfg.feed_cost_account, cfg.feed_stock_account), (self.feed_cost, self.feed_stock))
        self.assertIsNone(cfg.chick_credit_account)
