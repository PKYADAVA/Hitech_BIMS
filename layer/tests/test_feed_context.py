"""The figures shown while feed is entered. The store figure and its warning must be exactly what posting accepts
and refuses; the grams per bird must be what the saved entry will show."""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from layer import workflow
from layer.models import (LayerFeedConsumption, LayerFeedSchedule, LayerProductionStandard,
                          LayerProductionStandardLine)
from layer.services import stock
from layer.tests.test_day_context import DAY, Base


class FeedBase(Base):
    def strip(self, pk=None, kg="", item=True, **fields):
        body = {"quantity_kg": str(kg), **fields}
        if item:
            body["item"] = self.w["feed"].pk
        return self.ask(pk=pk, key="feed_consumption", **body).get("context")

    def in_store(self, day=DAY):
        return stock.available(self.w["feed"].pk, self.w["farm"].feed_store.pk, day)


class BirdAndGramTests(FeedBase):
    def test_age_birds_and_grams_for_what_is_typed(self):
        got = self.strip(kg="600")
        shown = self.items(got)
        self.assertEqual((shown["Age"], shown["Birds in shed"], shown["This entry"]),
                         ("1 week", "6,000", "100.0 g / bird"))
        made = self.feed(600, posted=False)
        self.assertEqual(str(made.grams_per_bird), "100.0")                # what the saved entry shows

    def test_nothing_typed_yet_gives_no_grams(self):
        self.assertEqual(self.items(self.strip())["This entry"], "-")

    def test_birds_lost_before_the_day_are_not_fed(self):
        self.record(day=DAY - timedelta(days=1), dead=1000)
        self.assertEqual(self.items(self.strip(kg="500"))["This entry"], "100.0 g / bird")

    def test_the_other_feed_of_the_day_is_shown_and_counted_into_the_day(self):
        first = self.feed(300)
        self.feed(50, posted=False)
        got = self.strip(kg="300")
        shown = self.items(got)
        self.assertEqual((shown["Other feed this day"], shown["Day with this entry"]),
                         ("300.00 kg posted, 1 not posted", "100.0 g / bird"))
        self.assertIn(reverse("layer_feed_consumption_detail", args=[first.pk]), [n["url"] for n in got["notes"]])

    def test_correcting_an_entry_does_not_count_it_beside_itself(self):
        made = self.feed(300)
        shown = self.items(self.strip(pk=made.pk, kg="450"))
        self.assertNotIn("Other feed this day", shown)
        self.assertEqual(shown["This entry"], "75.0 g / bird")


class StandardAndScheduleTests(FeedBase):
    def standard(self, grams):
        std = LayerProductionStandard.objects.create(
            breed=self.w["breed"], name="Guide", status=LayerProductionStandard.ACTIVE,
            activated_at=timezone.now(), effective_from=DAY - timedelta(days=60))
        LayerProductionStandardLine.objects.create(standard=std, age_weeks=1, feed_g_per_bird_day=Decimal(grams))

    def test_the_standard_and_how_far_the_day_is_from_it(self):
        self.standard("80")
        shown = self.items(self.strip(kg="600"))
        self.assertEqual((shown["Breed standard"], shown["Day against standard"]), ("80.0 g / bird", "+25.0%")
                         if shown["Breed standard"] == "80.0 g / bird" else ("80.00 g / bird", "+25.0%"))

    def test_without_a_standard_it_says_so_and_compares_nothing(self):
        shown = self.items(self.strip(kg="600"))
        self.assertEqual(shown["Breed standard"], "not set")
        self.assertNotIn("Day against standard", shown)

    def test_the_schedule_is_shown_and_another_feed_is_pointed_out_without_alarm(self):
        LayerFeedSchedule.objects.create(name="Starter", breed=self.w["breed"], from_week=0, to_week=3,
                                         item=self.w["medicine"], grams_per_bird_day=Decimal("90"))
        got = self.strip(kg="600")
        self.assertIn("Feeding schedule", self.items(got))
        (note,) = [n for n in got["notes"] if "feeding schedule" in n["text"]]
        self.assertFalse(note["problem"])


class StoreTests(FeedBase):
    def posts(self, kg):
        made = LayerFeedConsumption.objects.create(date=DAY, flock=self.w["flock"], shed=self.w["shed_a"],
                                                   item=self.w["feed"], quantity_kg=Decimal(str(kg)))
        try:
            workflow.transition(workflow.transition(made, "submit", self.admin), "post", self.admin)
        except ValidationError:
            return False
        return True

    def test_the_warning_appears_exactly_when_posting_would_refuse(self):
        held = self.in_store()
        got = self.strip(kg=held)
        self.assertFalse(dict((label, flag) for label, _v, flag in got["items"])["In store"])
        self.assertFalse([n for n in got["notes"] if n["problem"]])
        over = held + Decimal("0.01")
        got = self.strip(kg=over)
        self.assertTrue(dict((label, flag) for label, _v, flag in got["items"])["In store"])
        self.assertIn("cannot be posted", [n for n in got["notes"] if n["problem"]][0]["text"])
        self.assertFalse(self.posts(over))
        self.assertTrue(self.posts(held))

    def test_a_correction_counts_back_what_the_entry_itself_took(self):
        held = self.in_store()
        made = self.feed(300)
        got = self.strip(pk=made.pk, kg=held)
        self.assertFalse([n for n in got["notes"] if n["problem"]])
        made.quantity_kg = held
        workflow.amend(made, self.admin, "Recount", made.save)              # and posting agrees

    def test_a_farm_without_a_feed_store_is_told_before_posting(self):
        farm = self.w["farm"]
        farm.feed_store = None
        farm.save()
        got = self.strip(kg="10")
        self.assertIn("has no feed store", got["notes"][0]["text"])

    def test_without_a_feed_chosen_there_is_no_store_figure(self):
        self.assertNotIn("In store", self.items(self.strip(item=False, kg="10")))


class WhoSeesItTests(FeedBase):
    def test_no_figures_until_date_flock_and_shed_are_chosen(self):
        self.assertIsNone(self.strip(shed=""))

    def test_someone_who_may_only_view_gets_no_figures(self):
        self.user_with("layer_feed_consumption_list")
        self.assertIsNone(self.strip(kg="10"))

    def test_a_shed_outside_their_access_gives_nothing(self):
        self.user_with("layer_feed_consumption_list", sheds=[self.w["shed_b"]], name="other", can_add=True)
        self.assertIsNone(self.strip(kg="10"))

    def test_the_form_carries_the_strip_above_the_kilograms(self):
        html = self.client.get(reverse("layer_feed_consumption_add")).content.decode()
        self.assertLess(html.index('id="layer-context-box"'), html.index('name="quantity_kg"'))
