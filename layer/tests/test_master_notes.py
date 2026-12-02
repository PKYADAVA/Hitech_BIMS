"""The notes and marks on three master lists: Expense Category, Feed Schedule and Flock Budget."""
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from layer.models import LayerBreed, LayerExpenseCategory, LayerFeedSchedule, LayerFlockBudget, LayerPostingSettings
from layer.services.schedule_check import feed_schedule_notes
from layer.tests.factories import housed_world


class Base(TestCase):
    def setUp(self):
        self.w = housed_world()
        self.client.force_login(self.w["admin"])

    def notes(self, name):
        reply = self.client.get(reverse(name))
        self.assertEqual(reply.status_code, 200)
        return reply.context["notes"], reply


class ExpenseCategoryTests(Base):
    def test_with_posting_off_the_missing_account_is_explained_not_alarming(self):
        LayerExpenseCategory.objects.create(name="Labour")
        notes, reply = self.notes("layer_expense_category_list")
        self.assertEqual([n["problem"] for n in notes], [False])
        self.assertIn("needed only when ledger posting is on", notes[0]["text"])
        self.assertContains(reply, '<span class="badge text-bg-secondary">- (not set)</span>', html=True)

    def test_with_posting_on_the_categories_without_an_account_are_named_in_red(self):
        LayerExpenseCategory.objects.create(name="Labour")
        LayerExpenseCategory.objects.create(name="Litter")
        settings = LayerPostingSettings.get_solo()
        settings.enabled = True
        settings.save()
        notes, reply = self.notes("layer_expense_category_list")
        self.assertEqual([n["problem"] for n in notes], [True])
        self.assertIn("Labour, Litter", notes[0]["text"])
        self.assertContains(reply, '<span class="badge text-bg-danger">- (not set)</span>', html=True)

    def test_with_posting_on_and_nothing_missing_there_is_no_warning(self):
        settings = LayerPostingSettings.get_solo()
        settings.enabled = True
        settings.save()
        self.assertEqual(self.notes("layer_expense_category_list")[0], [])


class FeedScheduleTests(Base):
    def line(self, name, first, last, breed="same"):
        breed = self.w["breed"] if breed == "same" else breed
        return LayerFeedSchedule.objects.create(name=name, breed=breed, from_week=first, to_week=last,
                                                item=self.w["feed"], grams_per_bird_day=Decimal("90"))

    def test_a_gap_is_named_as_plain_information(self):
        self.line("Starter", 0, 3)
        self.line("Grower", 6, 9)
        notes, _ = self.notes("layer_feed_schedule_list")
        self.assertEqual([(n["problem"], n["text"]) for n in notes],
                         [(False, f"{self.w['breed'].name}: no feed is scheduled for weeks 4-5.")])

    def test_two_lines_sharing_a_week_are_a_warning(self):
        self.line("Starter", 0, 5)
        self.line("Grower", 5, 9)
        notes, _ = self.notes("layer_feed_schedule_list")
        self.assertEqual([n["problem"] for n in notes], [True])
        self.assertIn("share weeks 5-5", notes[0]["text"])

    def test_a_clean_schedule_says_nothing(self):
        self.line("Starter", 0, 3)
        self.line("Grower", 4, 9)
        self.assertEqual(self.notes("layer_feed_schedule_list")[0], [])

    def test_all_breeds_lines_fill_a_breeds_gap_and_do_not_clash_with_it(self):
        self.line("Starter", 0, 3)
        self.line("Grower", 6, 9)
        self.line("Anyone", 4, 5, breed=None)
        self.assertEqual(self.notes("layer_feed_schedule_list")[0], [])

    def test_a_breeds_line_over_an_all_breeds_line_is_not_a_clash_but_two_all_breeds_lines_are(self):
        self.line("Starter", 0, 9)
        self.line("Anyone", 0, 9, breed=None)                         # a breed's own line beats it
        self.assertEqual(self.notes("layer_feed_schedule_list")[0], [])
        self.line("Also anyone", 5, 9, breed=None)
        notes, _ = self.notes("layer_feed_schedule_list")
        self.assertEqual([n["problem"] for n in notes], [True])
        self.assertIn("All breeds", notes[0]["text"])

    def test_inactive_lines_are_ignored(self):
        self.line("Starter", 0, 3)
        late = self.line("Grower", 6, 9)
        late.is_active = False
        late.save()
        self.assertEqual(self.notes("layer_feed_schedule_list")[0], [])

    def test_the_check_changes_nothing(self):
        self.line("Starter", 0, 3)
        self.line("Grower", 6, 9)
        before = list(LayerFeedSchedule.objects.values_list("pk", "from_week", "to_week"))
        feed_schedule_notes(list(LayerFeedSchedule.objects.select_related("breed")))
        self.assertEqual(list(LayerFeedSchedule.objects.values_list("pk", "from_week", "to_week")), before)


class FlockBudgetTests(Base):
    def test_the_total_comes_before_its_parts(self):
        LayerFlockBudget.objects.create(flock=self.w["flock"], chicks=1000, feed=2000, medicine=300, other=200,
                                        eggs=5000, revenue=9000)
        reply = self.client.get(reverse("layer_flock_budget_list"))
        self.assertEqual(reply.context["cfg"]["headers"][:6],
                         ["Flock", "Total cost", "Chicks", "Feed", "Medicine", "Other"])
        (row,) = reply.context["rows"]
        self.assertEqual(row["cells"][1], row["cells"][2:6] and reply.context["cfg"]["row"](row["obj"])[1])
        self.assertEqual(row["obj"].cost, Decimal("3500"))
        self.assertContains(reply, "3,500")
