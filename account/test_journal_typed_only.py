"""The Journal lists only entries made in the Journal; ledgers and statements keep every transaction."""
import datetime
from decimal import Decimal

from django.urls import reverse

from account.models import ChartOfAccount, FinancialYear
from account.services import journal
from account.tests import EngineTestCase


class JournalListsOnlyItsOwnEntries(EngineTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.fy = FinancialYear.objects.create(
            start_date=datetime.date(2026, 4, 1), end_date=datetime.date(2027, 3, 31), is_active=True)
        cls.admin = type(cls.user).objects.create_superuser("owner", "owner@example.com", "pw")

    def setUp(self):
        self.generate()
        self.client.force_login(self.admin)
        self.cash = ChartOfAccount.objects.get(company=self.company, system_role="CASH_IN_HAND")
        self.sales = ChartOfAccount.objects.get(company=self.company, description="Broiler Sales")
        self.typed = self.make("1000", narration="typed in the journal")
        self.automatic = self.make("250", narration="posted by another module", manual=False,
                                   system_generated=True)

    def make(self, amount, **kw):
        return journal.create_voucher(
            company=self.company, date=datetime.date(2026, 5, 1), user=self.admin, post=True,
            voucher_type="Journal",
            lines_data=[{"account": self.cash.id, "debit": amount, "credit": 0},
                        {"account": self.sales.id, "debit": 0, "credit": amount}], **kw)

    def listed(self, query=""):
        return [row["id"] for row in self.client.get(reverse("api_voucher_list") + query).json()["results"]]

    def test_the_journal_lists_only_what_was_entered_there(self):
        self.assertEqual(self.listed(), [self.typed.pk])
        self.assertEqual(self.client.get(reverse("api_voucher_list")).json()["count"], 1)

    def test_no_filter_brings_the_automatic_entries_back(self):
        for query in (f"?account={self.cash.pk}", "?type=Journal", "?status=Posted", "?q=another"):
            self.assertNotIn(self.automatic.pk, self.listed(query), query)

    def test_a_draft_typed_in_the_journal_is_still_listed(self):
        draft = journal.create_voucher(
            company=self.company, date=datetime.date(2026, 5, 2), user=self.admin, voucher_type="Payment",
            lines_data=[{"account": self.sales.id, "debit": "5", "credit": 0},
                        {"account": self.cash.id, "debit": 0, "credit": "5"}])
        self.assertIn(draft.pk, self.listed())

    def test_automatic_entries_are_numbered_in_their_own_series(self):
        self.assertEqual(self.typed.voucher_no, "JV/2026-27/0001")
        self.assertEqual(self.automatic.voucher_no, "JV-A/2026-27/0001")
        again = self.make("10", manual=False, system_generated=True)
        typed = self.make("20")
        self.assertEqual((again.voucher_no, typed.voucher_no), ("JV-A/2026-27/0002", "JV/2026-27/0002"))

    def test_typed_numbers_carry_on_after_automatic_ones_already_in_the_old_series(self):
        # Numbered before automatic entries had a series of their own: it keeps its number.
        type(self.automatic).objects.filter(pk=self.automatic.pk).update(voucher_no="JV/2026-27/0007")
        self.assertEqual(self.make("20").voucher_no, "JV/2026-27/0008")
        self.assertEqual(self.make("30", manual=False, system_generated=True).voucher_no, "JV-A/2026-27/0001")

    def test_opening_vouchers_keep_their_series(self):
        self.assertEqual(journal.voucher_prefix("Opening", automatic=True), "OPV")
        self.assertEqual(journal.voucher_prefix("Payment", automatic=True), "PV-A")

    def test_the_cards_count_what_the_register_lists(self):
        cards = self.client.get(reverse("api_voucher_cards")).json()
        self.assertEqual(cards["drafts"], 0)
        from django.utils import timezone
        journal.create_voucher(
            company=self.company, date=timezone.localdate(), user=self.admin, post=True, manual=False,
            system_generated=True,
            lines_data=[{"account": self.cash.id, "debit": "75", "credit": 0},
                        {"account": self.sales.id, "debit": 0, "credit": "75"}])
        cards = self.client.get(reverse("api_voucher_cards")).json()
        self.assertEqual(Decimal(cards["today"]), 0)

    def test_the_journal_voucher_report_and_its_totals_leave_them_out(self):
        response = self.client.get(reverse("journal_voucher_report"),
                                   {"from_date": "2026-04-01", "to_date": "2027-03-31"})
        self.assertEqual([r["id"] for r in response.context["rows"]], [self.typed.pk])
        self.assertEqual(response.context["totals"]["debit"], Decimal("1000"))
        self.assertContains(response, "is in the ledgers")

    def test_the_ledger_keeps_every_transaction(self):
        ledger = journal.account_ledger(self.cash)
        self.assertEqual(sorted(Decimal(str(r["debit"])) for r in ledger["rows"]),
                         [Decimal("250"), Decimal("1000")])
        self.assertEqual(journal.account_balance(self.cash), Decimal("1250"))
        page = self.client.get(reverse("api_coa_ledger", args=[self.cash.pk])).json()
        self.assertEqual(len(page["rows"]), 2)

    def test_the_statements_include_them(self):
        self.assertEqual(journal.profit_and_loss(self.company, date_to="2026-12-31")["total_income"],
                         Decimal("1250.00"))

    def test_an_automatic_entry_can_still_be_opened_from_where_it_is_shown(self):
        response = self.client.get(reverse("api_voucher_detail", args=[self.automatic.pk]))
        self.assertEqual(response.status_code, 200)

    def test_the_journal_screen_says_where_the_others_are(self):
        self.assertContains(self.client.get(reverse("vouchers")), "appear in the ledgers")
