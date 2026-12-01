"""The figures on the Weight Monitoring and Flock Closure forms. What they say about posting must be what
posting then does, and a weighing is flagged exactly as the report flags it."""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from layer import workflow
from layer.models import (LayerBirdSale, LayerDailyRecord, LayerExpenseCategory, LayerFlockClosure,
                          LayerFlockExpense, LayerProductionStandard, LayerProductionStandardLine, LayerWeightRecord)
from layer.tests.factories import make_customer, post
from layer.tests.test_day_context import DAY, Base


class WeightBase(Base):
    def standard(self, grams="500", tolerance="10", uniformity="80"):
        std = LayerProductionStandard.objects.create(
            breed=self.w["breed"], name="Guide", status=LayerProductionStandard.ACTIVE, activated_at=timezone.now(),
            effective_from=DAY - timedelta(days=60), weight_tolerance_pct=Decimal(tolerance),
            min_uniformity_pct=Decimal(uniformity))
        LayerProductionStandardLine.objects.create(standard=std, age_weeks=1, body_weight_g=Decimal(grams))

    def strip(self, pk=None, avg="", sample="30", **fields):
        return self.ask(pk=pk, key="weight_record", sample_size=sample, avg_weight_g=avg, **fields).get("context")

    def weighing(self, avg, day=DAY, posted=True):
        made = LayerWeightRecord.objects.create(date=day, flock=self.w["flock"], shed=self.w["shed_a"],
                                                sample_size=30, avg_weight_g=Decimal(str(avg)))
        return post(made, self.admin) if posted else made


class WeightTests(WeightBase):
    def flags(self, got):
        return {label: problem for label, _value, problem in got["items"]}

    def test_the_standard_for_the_age_and_the_difference(self):
        self.standard()
        got = self.strip(avg="470")
        shown = self.items(got)
        self.assertEqual((shown["Age"], shown["Birds in shed"], shown["Against standard"]),
                         ("1 week", "6,000", "-6.0%"))
        self.assertTrue(shown["Standard weight"].startswith("500"))
        self.assertTrue(shown["Uniformity needed to move"].startswith("80"))
        self.assertFalse(self.flags(got)["Against standard"])

    def test_it_is_flagged_exactly_when_the_report_flags_it(self):
        self.standard()
        for grams, flagged in (("450", False), ("449", True)):                 # 10% under is still within
            with self.subTest(grams=grams):
                got = self.strip(avg=grams)
                self.assertEqual(self.flags(got)["Against standard"], flagged)
                made = self.weighing(grams)
                reply = self.client.get(reverse("layer_weight_report"))
                at = reply.context["headers"].index("Flag")
                self.assertEqual(reply.context["body_rows"][-1][at] == "Below tolerance", flagged)
                workflow.remove(made, self.admin, "test")

    def test_without_a_standard_nothing_is_compared(self):
        shown = self.items(self.strip(avg="470"))
        self.assertEqual(shown["Standard weight"], "not set")
        self.assertNotIn("Against standard", shown)

    def test_the_last_weighing_and_the_gain_since(self):
        self.weighing("430", day=DAY - timedelta(days=7))
        shown = self.items(self.strip(avg="470"))
        self.assertIn("on 04-Mar-2026", shown["Last weighing"])
        self.assertIn("(+40", shown["Last weighing"])

    def test_a_second_weighing_for_the_day_is_pointed_out_and_not_against_itself(self):
        made = self.weighing("470", posted=False)
        self.assertTrue([n for n in self.strip(avg="470")["notes"] if "already covers" in n["text"]])
        self.assertFalse([n for n in self.strip(pk=made.pk, avg="470")["notes"] if "already covers" in n["text"]])

    def test_a_sample_larger_than_the_flock_is_mentioned_without_alarm(self):
        (note,) = [n for n in self.strip(avg="470", sample="9000")["notes"] if "sample" in n["text"]]
        self.assertFalse(note["problem"])

    def test_the_page_is_called_by_the_menus_name(self):
        for name in ("layer_weight_record_list", "layer_weight_record_add"):
            self.assertContains(self.client.get(reverse(name)), "Weight Monitoring")


class ClosureTests(Base):
    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()

    def strip(self, day=None, pk=None):
        return self.ask(pk=pk, key="flock_closure", date=(day or self.today).isoformat(), shed="",
                        reason="end_of_cycle").get("context")

    def sell_all(self, birds=6000, day=DAY):
        return post(LayerBirdSale.objects.create(date=day, flock=self.w["flock"], shed=self.w["shed_a"],
                                                 customer=make_customer(), birds=birds, rate=Decimal("90")),
                    self.admin)

    def can_post(self, day=None):
        made = LayerFlockClosure.objects.create(date=day or self.today, flock=self.w["flock"])
        try:
            workflow.transition(workflow.transition(made, "submit", self.admin), "post", self.admin)
        except ValidationError:
            LayerFlockClosure.objects.filter(pk=made.pk).delete()
            return False
        return True

    def test_birds_still_there_are_counted_by_shed_and_posting_agrees(self):
        self.move(500)
        got = self.strip()
        shown = self.items(got)
        self.assertEqual((shown["Birds still on the books"], shown["Can it be closed?"]), ("6,000", "not yet"))
        texts = " | ".join(n["text"] for n in got["notes"])
        self.assertIn("Shed A: 5,500 birds", texts)
        self.assertIn("Shed B: 500 birds", texts)
        self.assertFalse(self.can_post())

    def test_with_no_birds_left_it_can_be_closed_and_posting_agrees(self):
        self.sell_all()
        self.assertEqual(self.items(self.strip())["Can it be closed?"], "yes")
        self.assertTrue(self.can_post())

    def test_a_date_before_the_last_bird_movement_is_refused_as_posting_refuses_it(self):
        self.sell_all()
        early = DAY - timedelta(days=1)
        got = self.strip(day=early)
        self.assertEqual(self.items(got)["Can it be closed?"], "not yet")
        self.assertIn("latest on 11-Mar-2026", " ".join(n["text"] for n in got["notes"]))
        self.assertFalse(self.can_post(day=early))

    def test_entries_not_posted_are_listed_and_the_ones_closing_would_strand_are_counted(self):
        waiting = LayerDailyRecord.objects.create(date=DAY, flock=self.w["flock"], shed=self.w["shed_a"],
                                                  mortality=0, culls=0)
        expense = LayerFlockExpense.objects.create(
            date=DAY, flock=self.w["flock"], category=LayerExpenseCategory.objects.create(name="Labour"),
            amount=Decimal("100"))
        self.sell_all()
        got = self.strip()
        self.assertEqual(self.items(got)["Entries not posted"], "2")
        texts = [n["text"] for n in got["notes"]]
        self.assertIn("Daily Record: 1 not posted", texts)
        self.assertIn("Flock Expense: 1 not posted", texts)
        self.assertTrue([t for t in texts if t.startswith("1 of the entries not posted cannot be posted")])
        urls = [n["url"] for n in got["notes"]]
        self.assertIn(reverse("layer_daily_record_list") + f"?flock={self.w['flock'].pk}", urls)
        # and that is what happens: once closed, the daily record is refused and the expense is not
        self.assertTrue(self.can_post())
        waiting.refresh_from_db()
        waiting.flock.refresh_from_db()
        with self.assertRaises(ValidationError):
            post(waiting, self.admin)
        post(LayerFlockExpense.objects.get(pk=expense.pk), self.admin)

    def test_screens_they_may_not_open_are_counted_but_not_named(self):
        LayerDailyRecord.objects.create(date=DAY, flock=self.w["flock"], shed=self.w["shed_a"], mortality=0, culls=0)
        self.user_with("layer_flock_closure_list", name="closer", can_add=True)
        got = self.strip()
        texts = " | ".join(n["text"] for n in got["notes"])
        self.assertNotIn("Daily Record:", texts)
        self.assertIn("1 more not posted, on screens or farms outside your access.", texts)

    def test_another_sheds_birds_are_a_number_without_a_name_to_someone_held_to_one_shed(self):
        self.move(500)
        self.user_with("layer_flock_closure_list", sheds=[self.w["shed_a"]], name="one_shed", can_add=True)
        got = self.strip()
        self.assertIsNotNone(got)                             # it has birds in their shed: theirs to close
        texts = " | ".join(n["text"] for n in got["notes"])
        self.assertIn("Shed A: 5,500 birds", texts)
        self.assertNotIn("Shed B", texts)
        self.assertIn("500 birds are in sheds outside your access.", texts)

    def test_both_forms_carry_the_strip(self):
        for name, before in (("layer_weight_record_add", 'name="sample_size"'),
                             ("layer_flock_closure_add", 'name="reason"')):
            html = self.client.get(reverse(name)).content.decode()
            self.assertLess(html.index('id="layer-context-box"'), html.index(before), name)
