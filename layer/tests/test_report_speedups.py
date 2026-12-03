"""The shortcuts a report takes with many rows must give exactly the figures the one-at-a-time way gives.

Each of these compares a "many at once" helper with the plain helper it stands in for, on the same records."""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from layer.models import (LayerBirdLedger, LayerDailyRecord, LayerEggCollection, LayerFeedConsumption,
                          LayerProductionStandard, WorkflowDocument)
from layer.services import costing, day_context
from layer.services import eggs as egg_svc
from layer.services.standards import StandardsInForce, standard_for
from layer.tests.factories import housed_world, make_egg_world, post


class SpeedupBase(TestCase):
    def setUp(self):
        self.w = housed_world(feed_kg=5000)
        make_egg_world(self.w)
        self.admin = self.w["admin"]
        self.day = date(2026, 3, 2)

    def add_days(self, n):
        for _ in range(n):
            self.day += timedelta(days=1)
            post(LayerDailyRecord.objects.create(date=self.day, flock=self.w["flock"], shed=self.w["shed_a"],
                                                 mortality=3, culls=1), self.admin)
            post(LayerEggCollection.objects.create(date=self.day, flock=self.w["flock"], shed=self.w["shed_a"],
                                                   round=self.w["morning"], good=400, broken=6, soft_shell=2),
                 self.admin)
            post(LayerFeedConsumption.objects.create(date=self.day, flock=self.w["flock"], shed=self.w["shed_a"],
                                                     item=self.w["feed"], quantity_kg=50), self.admin)


class OpeningAndClosingBirdsTests(SpeedupBase):
    def test_a_page_of_records_gets_the_opening_and_closing_birds_the_one_at_a_time_way_gives(self):
        self.add_days(8)
        records = list(LayerDailyRecord.objects.order_by("date"))
        alone = {r.pk: (r.opening_birds, r.closing_birds) for r in records}
        fresh = list(LayerDailyRecord.objects.order_by("date"))
        day_context.warm_birds(fresh)
        self.assertEqual({r.pk: (r.opening_birds, r.closing_birds) for r in fresh}, alone)
        self.assertEqual(len({v for v in alone.values()}), 8)                 # eight different days, not one figure


class HenDayManyTests(SpeedupBase):
    def test_many_flock_days_at_once_match_each_asked_alone(self):
        self.add_days(6)
        flock = self.w["flock"]
        days = [self.day - timedelta(days=i) for i in range(8)]               # two of them with nothing recorded
        keys = [(flock.pk, d) for d in days]
        for shed_ids in (None, {self.w["shed_a"].pk}, {self.w["shed_b"].pk}):
            many = egg_svc.hen_day_parts_many([flock.pk], keys, shed_ids=shed_ids)
            for d in days:
                with self.subTest(day=d, sheds=shed_ids):
                    self.assertEqual(many[flock.pk, d], egg_svc.hen_day_parts(flock, d, shed_ids=shed_ids))


class StandardsTests(SpeedupBase):
    def test_the_standard_in_force_on_a_day_is_the_same_asked_one_at_a_time_or_many(self):
        breed = self.w["breed"]
        for name, start, status in (("v1", date(2026, 1, 1), LayerProductionStandard.ACTIVE),
                                    ("v2", date(2026, 4, 1), LayerProductionStandard.ACTIVE),
                                    ("draft", date(2026, 2, 1), LayerProductionStandard.DRAFT)):
            LayerProductionStandard.objects.create(breed=breed, name=name, status=status,
                                                   activated_at=timezone.now(), effective_from=start)
        many = StandardsInForce()
        for d in (date(2025, 12, 31), date(2026, 1, 1), date(2026, 3, 31), date(2026, 4, 1), date(2026, 9, 9)):
            with self.subTest(day=d):
                self.assertEqual(many.on(breed, d), standard_for(breed, d))
        self.assertEqual(many.on(breed, date(2026, 4, 2)).name, "v2")
        self.assertIsNone(many.on(breed, date(2025, 12, 31)))


class CostLookupTests(SpeedupBase):
    def test_the_issue_cost_of_many_documents_matches_each_asked_alone(self):
        self.add_days(5)
        docs = list(LayerFeedConsumption.objects.filter(status=WorkflowDocument.POSTED))
        many = costing.net_stock_amounts(docs)
        self.assertEqual(set(many), {d.pk for d in docs})
        for d in docs:
            self.assertEqual(many[d.pk], costing.net_stock_amount(d))
        self.assertTrue(any(v > 0 for v in many.values()), "the stock issues should carry a value")
        self.assertEqual(costing.net_stock_amounts([]), {})

    def test_a_cancelled_documents_reversal_is_taken_off(self):
        from layer import workflow
        self.add_days(2)
        doc = LayerFeedConsumption.objects.order_by("date").first()
        workflow.transition(doc, "cancel", self.admin, reason="entered on the wrong day")
        doc.refresh_from_db()
        self.assertEqual(costing.net_stock_amounts([doc])[doc.pk], costing.net_stock_amount(doc))
        self.assertEqual(costing.net_stock_amount(doc), Decimal("0"))


class EggRevenueTests(SpeedupBase):
    def test_running_totals_give_the_sum_of_everything_up_to_a_day(self):
        rows = [(date(2026, 3, 1), 5), (date(2026, 3, 3), 7), (date(2026, 3, 3), 1), (date(2026, 3, 6), 4)]
        running = costing._running(rows)
        for day, want in ((date(2026, 2, 28), 0), (date(2026, 3, 1), 5), (date(2026, 3, 2), 5),
                          (date(2026, 3, 3), 13), (date(2026, 3, 5), 13), (date(2026, 3, 6), 17), (date(2026, 4, 1), 17)):
            with self.subTest(day=day):
                self.assertEqual(costing._up_to(running, day), want)
                self.assertEqual(want, sum(e for d, e in rows if d <= day))
