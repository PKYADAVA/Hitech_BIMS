"""An entry register: totals cards over everything its filters match, one row of filters, and an empty
message that says what to do next."""
from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from layer import formats, register_totals, ui, views, workflow
from layer.models import (LayerDailyRecord, LayerEggCollection, LayerEggGrading, LayerEggSale, LayerEggTransfer,
                          LayerEggTransferLine, LayerFarmAccess, WorkflowDocument)
from layer.tests.factories import plain_user, post, sales_world
from layer.tests.test_commercial import make_sale
from user.models import GroupTabPermission


class Base(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)

    def register(self, key, **query):
        reply = self.client.get(reverse(f"layer_{key}_list"), query)
        self.assertEqual(reply.status_code, 200, key)
        return reply

    def cards(self, key, **query):
        return dict(self.register(key, **query).context["totals"]["cards"])


class TotalsTests(Base):
    def test_only_posted_entries_are_added_up_unless_a_status_is_chosen(self):
        sold = post(make_sale(self.w), self.admin)
        draft = make_sale(self.w, qty={"M": 100}, day=date(2026, 3, 12))
        reply = self.register("egg_sale")
        self.assertEqual(reply.context["totals"]["status"], "Posted")
        self.assertEqual(dict(reply.context["totals"]["cards"]),
                         {"Entries": "1", "Eggs": formats.number(sold.total_eggs),
                          "Before tax": formats.money(sold.taxable_amount),
                          "Amount": formats.money(sold.total_amount)})
        self.assertEqual(len(reply.context["rows"]), 2)                       # the register still lists both
        self.assertContains(reply, "Posted entries only, within the filters.")
        drafts = self.register("egg_sale", status="draft")
        self.assertEqual(drafts.context["totals"]["status"], "Draft")
        self.assertEqual(dict(drafts.context["totals"]["cards"])["Eggs"], formats.number(draft.total_eggs))

    def test_a_cancelled_entry_leaves_the_total(self):
        sale = post(make_sale(self.w), self.admin)
        workflow.transition(sale, "cancel", self.admin, reason="Wrong customer")
        self.assertEqual((self.cards("egg_sale")["Entries"], self.cards("egg_sale")["Amount"]), ("0", "0.00"))

    def test_the_date_filter_narrows_the_totals_with_the_rows(self):
        post(make_sale(self.w), self.admin)
        later = post(make_sale(self.w, qty={"M": 100}, day=date(2026, 5, 20)), self.admin)
        got = self.cards("egg_sale", **{"from": "2026-05-20"})
        self.assertEqual((got["Entries"], got["Eggs"]), ("1", formats.number(later.total_eggs)))

    def test_lines_are_added_without_counting_the_entry_once_for_each_line(self):
        grading = LayerEggGrading.objects.get()                              # three grade lines
        self.assertEqual(grading.lines.count(), 3)
        got = self.cards("egg_grading")
        self.assertEqual((got["Entries"], got["Ungraded eggs used"], got["Graded"], got["Wasted"]),
                         ("1", formats.number(grading.ungraded_used), formats.number(grading.graded_total),
                          formats.number(grading.wastage)))

    def test_a_transfer_counts_its_ungraded_eggs_once(self):
        transfer = LayerEggTransfer.objects.create(date=date(2026, 3, 11), from_farm=self.w["farm"],
                                                   to_farm=self.w["farm"], ungraded_qty=40)
        for code, quantity in (("M", 100), ("L", 60)):
            LayerEggTransferLine.objects.create(transfer=transfer, grade=self.w["grades"][code], quantity=quantity)
        got = self.cards("egg_transfer", status="draft")
        self.assertEqual(got["Eggs moved"], "200")
        self.assertEqual(got["Eggs moved"], formats.number(transfer.total_eggs))

    def test_collected_eggs_are_split_as_each_record_splits_them(self):
        records = LayerEggCollection.objects.filter(status=WorkflowDocument.POSTED)
        got = self.cards("egg_collection")
        for label, attribute in (("Eggs laid", "total"), ("For grading", "gradeable"), ("Wasted", "wastage")):
            self.assertEqual(got[label], formats.number(sum(getattr(r, attribute) for r in records)), label)

    def test_totals_reach_past_the_rows_the_page_is_sent_and_a_number_search_appears(self):
        first = post(make_sale(self.w), self.admin)
        second = post(make_sale(self.w, qty={"M": 100}, day=date(2026, 3, 20)), self.admin)
        with mock.patch.object(ui, "LIST_LIMIT", 1):
            reply = self.register("egg_sale")
        self.assertEqual(len(reply.context["rows"]), 1)
        got = dict(reply.context["totals"]["cards"])
        self.assertEqual((got["Entries"], got["Eggs"]),
                         ("2", formats.number(first.total_eggs + second.total_eggs)))
        self.assertContains(reply, 'name="q"')

    def test_a_user_held_to_other_farms_gets_none_of_these_in_the_totals(self):
        post(make_sale(self.w), self.admin)
        group = Group.objects.create(name="Elsewhere")
        GroupTabPermission.objects.create(group=group, tab_code="layer_egg_sale_list", can_view=True)
        LayerFarmAccess.objects.create(group=group).farms.set([])
        self.client.force_login(plain_user("elsewhere", [group]))
        reply = self.register("egg_sale")
        self.assertEqual((len(reply.context["rows"]), dict(reply.context["totals"]["cards"])["Eggs"]), (0, "0"))

    def test_every_register_opens_with_its_totals(self):
        self.assertLessEqual(set(register_totals.CARDS), set(views.DOCS))
        post(make_sale(self.w), self.admin)
        for key in views.DOCS:
            for status in ("", "draft", "posted", "cancelled"):
                cards = self.register(key, status=status).context["totals"]["cards"]
                self.assertEqual(cards[0][0], "Entries", key)
                self.assertEqual(len(cards), 1 + len(register_totals.CARDS.get(key, ())), key)


class FilterBarTests(Base):
    def test_the_number_box_appears_only_when_it_is_needed(self):
        plain = self.register("daily_record")
        self.assertEqual(plain.context["active_filters"], 0)
        self.assertNotContains(plain, 'name="q"')
        self.assertContains(plain, 'href="?">Clear</a>')
        self.assertNotContains(plain, 'class="collapse d-md-block show"')
        record = LayerDailyRecord.objects.get()
        found = self.register("daily_record", q=record.record_no, status="posted")
        self.assertEqual(found.context["active_filters"], 2)
        self.assertEqual([r["obj"] for r in found.context["rows"]], [record])
        self.assertContains(found, 'name="q"')                 # an old link with a number search still works
        self.assertContains(found, 'class="collapse d-md-block show"')
        self.assertContains(found, "Filters (2)")

    def test_the_empty_message_says_what_to_do(self):
        self.assertContains(self.register("customer_receipt"),
                            'data-empty="No entries here yet. Use Add to enter the first one."')
        self.assertContains(self.register("daily_record", status="cancelled"),
                            'data-empty="Nothing matches these filters. Press Clear to see every entry."')
        group = Group.objects.create(name="Lookers")
        GroupTabPermission.objects.create(group=group, tab_code="layer_customer_receipt_list", can_view=True)
        self.client.force_login(plain_user("looker", [group]))
        self.assertContains(self.register("customer_receipt"), 'data-empty="No entries here yet."')
