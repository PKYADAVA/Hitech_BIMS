"""Feed more than 10% from the standard or the plan is pointed out (the owner's tolerance, 2026-12-02): on the
form while typing and on the two feed reports, on screen only."""
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from layer.models import LayerProductionStandard, LayerProductionStandardLine
from layer.services.standards import beyond_feed_tolerance
from layer.tests.test_day_context import DAY
from layer.tests.test_feed_context import FeedBase


class ToleranceRuleTests(FeedBase):
    def test_exactly_ten_percent_is_inside_and_either_side_past_it_is_outside(self):
        for value, outside in ((None, False), (Decimal("0"), False), (Decimal("10.0"), False),
                               (Decimal("-10.0"), False), (Decimal("10.1"), True), (Decimal("-10.1"), True)):
            with self.subTest(value=value):
                self.assertIs(beyond_feed_tolerance(value), outside)


class FormTests(FeedBase):
    def standard(self, grams):
        std = LayerProductionStandard.objects.create(
            breed=self.w["breed"], name="Guide", status=LayerProductionStandard.ACTIVE,
            activated_at=timezone.now(), effective_from=DAY - timedelta(days=60))
        LayerProductionStandardLine.objects.create(standard=std, age_weeks=1, feed_g_per_bird_day=Decimal(grams))

    def flagged(self, kg):
        got = self.strip(kg=str(kg))
        (item,) = [i for i in got["items"] if i[0] == "Day against standard"]
        return item[2], [n for n in got["notes"] if "breed standard" in n["text"]]

    def test_within_ten_percent_is_not_flagged(self):
        self.standard("100")
        for kg in ("660", "540", "600"):                   # +10%, -10%, on standard (6,000 birds)
            with self.subTest(kg=kg):
                red, notes = self.flagged(kg)
                self.assertFalse(red)
                self.assertEqual(notes, [])

    def test_past_ten_percent_is_flagged_with_the_direction(self):
        self.standard("100")
        red, notes = self.flagged("700")
        self.assertTrue(red)
        self.assertTrue(notes[0]["problem"])
        self.assertIn("more than 10% above", notes[0]["text"])
        red, notes = self.flagged("500")
        self.assertTrue(red)
        self.assertIn("more than 10% below", notes[0]["text"])


class ReportTests(FeedBase):
    def test_feed_report_marks_only_the_rows_past_the_tolerance_on_screen(self):
        std = LayerProductionStandard.objects.create(
            breed=self.w["breed"], name="Guide", status=LayerProductionStandard.ACTIVE,
            activated_at=timezone.now(), effective_from=DAY - timedelta(days=60))
        LayerProductionStandardLine.objects.create(standard=std, age_weeks=1, feed_g_per_bird_day=Decimal("100"))
        self.feed(700)                                     # +16.7%
        self.feed(600, day=DAY + timedelta(days=1))        # on standard
        reply = self.client.get(reverse("layer_feed_report"))
        self.assertEqual(reply.status_code, 200)
        marked = [[c for c, m in row if m] for row in reply.context["styled_rows"]]
        self.assertEqual([len(m) for m in marked], [1, 0])
        self.assertContains(reply, "more than 10% above")
        self.assertContains(reply, "pointed out on screen only")
        excel = self.client.get(reverse("layer_feed_report") + "?export=excel")
        self.assertIn("spreadsheetml", excel["Content-Type"])
