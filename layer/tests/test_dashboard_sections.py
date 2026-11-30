"""The web dashboard: what needs doing first, and cards that open the page showing the same thing."""
from datetime import date
from unittest import mock

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from layer import formats, workflow
from layer.models import LayerDailyRecord, LayerPlacement, WorkflowDocument
from layer.services import overview
from layer.tests.factories import make_receipt, plain_user, sales_world
from user.models import GroupTabPermission

DAY = date(2026, 3, 10)          # the day sales_world records, collects and grades on


class Base(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)

    def dashboard(self, query=""):
        reply = self.client.get(reverse("layer_dashboard") + query)
        self.assertEqual(reply.status_code, 200)
        return reply

    @staticmethod
    def cards(reply):
        return {c["label"]: c for section in reply.context["sections"] for c in section["cards"]}


class OrderTests(Base):
    def test_what_needs_doing_comes_first_then_the_day_then_the_stock(self):
        reply = self.dashboard()
        self.assertEqual([s["title"] for s in reply.context["sections"]],
                         ["Needs action", "Today", "Flocks and stock"])
        self.assertEqual([c["label"] for c in reply.context["sections"][0]["cards"]],
                         ["Chick receipts awaiting action", "Placements awaiting action",
                          "Vaccinations overdue", "Flocks on egg withdrawal"])
        html = reply.content.decode()
        self.assertLess(html.index('aria-label="Needs action"'), html.index('aria-label="Today"'))

    def test_every_figure_of_the_dashboard_is_still_on_a_card(self):
        reply = self.dashboard()
        data = overview.dashboard(self.admin)
        cards = self.cards(reply)
        for group in ("pending", "rearing_cards", "laying_cards"):
            for label, value in data[group].items():
                self.assertEqual(cards[label]["value"], value, label)
        self.assertEqual((cards["Active flocks"]["value"], cards["Live birds"]["value"]),
                         (data["active_flocks"], data["live_birds"]))

    def test_a_card_with_nothing_to_report_is_not_coloured(self):
        self.assertEqual(self.cards(self.dashboard())["Placements awaiting action"]["tone"], "")


class LinkTests(Base):
    def follow(self, card):
        self.assertTrue(card["url"], card["label"])
        reply = self.client.get(card["url"])
        self.assertEqual(reply.status_code, 200, card["url"])
        return reply

    def test_the_waiting_list_holds_exactly_what_the_card_counts(self):
        waiting = make_receipt(self.w, on=date(2026, 3, 5))
        workflow.transition(waiting, "submit", self.admin)
        draft = make_receipt(self.w, on=date(2026, 3, 6))
        card = self.cards(self.dashboard())["Chick receipts awaiting action"]
        self.assertEqual((card["value"], card["tone"]), (1, "warn"))
        listed = self.follow(card)
        self.assertEqual([r["obj"].pk for r in listed.context["rows"]], [waiting.pk])
        self.assertNotIn(draft.pk, [r["obj"].pk for r in listed.context["rows"]])
        self.assertEqual(listed.context["totals"]["status"], "Awaiting action")
        self.assertEqual(dict(listed.context["totals"]["cards"])["Entries"], "1")
        self.assertContains(listed, '<option value="awaiting" selected>Awaiting action</option>')
        self.assertEqual(self.follow(self.cards(self.dashboard())["Placements awaiting action"]).context["rows"], [])

    def test_awaiting_takes_every_step_between_draft_and_posted(self):
        statuses = (WorkflowDocument.DRAFT, WorkflowDocument.SUBMITTED, WorkflowDocument.VERIFIED,
                    WorkflowDocument.APPROVED, WorkflowDocument.CANCELLED)
        made = {}
        for n, status in enumerate(statuses):
            receipt = make_receipt(self.w, on=date(2026, 3, 5 + n))
            type(receipt).objects.filter(pk=receipt.pk).update(status=status)
            made[status] = receipt.pk
        rows = self.client.get(reverse("layer_chick_receipt_list"), {"status": "awaiting"}).context["rows"]
        self.assertEqual({r["obj"].pk for r in rows},
                         {made[s] for s in (WorkflowDocument.SUBMITTED, WorkflowDocument.VERIFIED,
                                            WorkflowDocument.APPROVED)})

    def test_a_days_card_opens_that_days_posted_entries_with_the_same_total(self):
        cards = self.cards(self.dashboard(f"?date={DAY.isoformat()}"))
        for label, total in (("Eggs collected", "Eggs laid"), ("For grading", "For grading"),
                             ("Wasted", "Wasted")):
            listed = self.follow(cards[label])
            self.assertIn(f"from={DAY}", cards[label]["url"])
            self.assertEqual(dict(listed.context["totals"]["cards"])[total], formats.number(cards[label]["value"]),
                             label)
        records = self.follow(cards["Dead"])
        self.assertEqual(dict(records.context["totals"]["cards"])["Dead"], formats.number(cards["Dead"]["value"]))
        self.assertEqual(cards["Dead"]["note"], "")

    def test_deaths_on_the_way_are_said_on_the_card_because_the_list_lacks_them(self):
        data = overview.dashboard(self.admin, DAY)
        data["dead_on_the_way"] = 3
        with mock.patch.object(overview, "dashboard", return_value=data):
            card = self.cards(self.dashboard(f"?date={DAY.isoformat()}"))["Dead"]
        self.assertEqual(card["note"], "3 of them died on the way between farms")

    def test_a_past_day_links_only_to_pages_that_can_show_that_day(self):
        cards = self.cards(self.dashboard(f"?date={DAY.isoformat()}"))
        for label in ("Vaccinations overdue", "Flocks with birds", "Graded eggs in stock"):
            self.assertEqual(cards[label]["url"], "", label)
        self.assertIn(f"as_of={DAY.isoformat()}", cards["Live birds"]["url"])
        for label in ("Chick receipts awaiting action", "Placements awaiting action"):
            self.assertEqual(cards[label]["note"], "Waiting now", label)
        population = self.follow(cards["Live birds"])
        self.assertEqual(population.status_code, 200)

    def test_todays_cards_open_their_pages(self):
        cards = self.cards(self.dashboard())
        self.assertIn(f"from={timezone.localdate().isoformat()}", cards["Eggs today"]["url"])
        for label in ("Vaccinations overdue", "Active flocks", "Live birds", "Graded eggs in stock",
                      "Dead today", "Culled today", "Feed today (kg)", "Wasted today"):
            self.follow(cards[label])

    def test_a_link_appears_only_for_someone_who_may_open_the_page(self):
        group = Group.objects.create(name="Dashboard only")
        GroupTabPermission.objects.create(group=group, tab_code="layer_dashboard", can_view=True)
        self.client.force_login(plain_user("watcher", [group]))
        cards = self.cards(self.dashboard())
        self.assertEqual([label for label, c in cards.items() if c["url"]], [])
        GroupTabPermission.objects.create(group=group, tab_code="layer_placement_list", can_view=True)
        self.client.force_login(plain_user("placer", [group]))
        cards = self.cards(self.dashboard())
        self.assertEqual([label for label, c in cards.items() if c["url"]], ["Placements awaiting action"])
