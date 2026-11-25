"""Daily records, feed consumption, weights and health events: bird counts,
stock issues, and the rules around them."""
from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from inventory.models import (StockIssue, StockIssueItem, StockReceive, StockReceiveItem,
                              warehouse_item_stock)
from layer import workflow
from layer.models import (LayerBirdLedger, LayerDailyRecord, LayerFeedConsumption, LayerFlock,
                          LayerHealthEvent, LayerStockLink, LayerStockSettings,
                          LayerVaccinationSchedule, LayerWeightRecord, WorkflowDocument)
from layer.services import rearing
from layer.tests.factories import housed_world, make_world, post

D = date(2026, 3, 10)


def daily(w, day=D, dead=10, culls=5, shed=None, **kw):
    return LayerDailyRecord.objects.create(date=day, flock=w["flock"], shed=shed or w["shed_a"],
                                           mortality=dead, culls=culls, **kw)


def feed(w, kg, day=D, shed=None):
    return LayerFeedConsumption.objects.create(date=day, flock=w["flock"], shed=shed or w["shed_a"],
                                               item=w["feed"], quantity_kg=kg)


def health(w, qty=2, birds=1000, day=D, item=None, **kw):
    kw.setdefault("kind", "vaccination")
    return LayerHealthEvent.objects.create(date=day, flock=w["flock"], shed=w["shed_a"],
                                           item=item or w["vaccine"], quantity=qty,
                                           birds_treated=birds, **kw)


class DailyRecordTests(TestCase):
    def setUp(self):
        self.w = housed_world()
        self.admin = self.w["admin"]

    def test_posting_takes_dead_and_culled_birds_off_the_shed(self):
        r = post(daily(self.w, dead=10, culls=5), self.admin)
        rows = LayerBirdLedger.objects.filter(movement_type__in=["mortality", "culling"]).order_by("movement_type")
        self.assertEqual([(x.movement_type, x.quantity) for x in rows], [("culling", -5), ("mortality", -10)])
        self.assertEqual(self.w["flock"].live_birds(), 5985)
        self.assertEqual((r.opening_birds, r.closing_birds), (6000, 5985))
        self.assertEqual(r.mortality_pct, Decimal("0.25"))             # 15 lost of 6,000

    def test_closing_equals_opening_less_losses_across_days(self):
        post(daily(self.w, dead=10, culls=0, day=D), self.admin)
        r2 = post(daily(self.w, dead=4, culls=1, day=D + timedelta(days=1)), self.admin)
        self.assertEqual((r2.opening_birds, r2.closing_birds), (5990, 5985))

    def test_a_back_dated_entry_never_leaves_a_later_day_stale(self):
        later = post(daily(self.w, dead=10, culls=0, day=D + timedelta(days=1)), self.admin)
        self.assertEqual((later.opening_birds, later.closing_birds), (6000, 5990))
        post(daily(self.w, dead=20, culls=0, day=D), self.admin)         # entered afterwards, for the day before
        self.assertEqual((later.opening_birds, later.closing_birds), (5980, 5970))   # re-read from the ledger

    def test_cannot_lose_more_birds_than_the_shed_holds(self):
        r = workflow.transition(daily(self.w, dead=6000, culls=1), "submit", self.admin)
        with self.assertRaisesMessage(ValidationError, "cannot be removed"):
            workflow.transition(r, "post", self.admin)
        self.assertEqual(self.w["flock"].live_birds(), 6000)
        self.assertFalse(LayerBirdLedger.objects.filter(movement_type="mortality").exists())

    def test_cannot_lose_birds_that_were_not_yet_there(self):
        r = workflow.transition(daily(self.w, day=date(2026, 3, 1), dead=5, culls=0), "submit", self.admin)
        with self.assertRaises(ValidationError):                         # placement was 2 March
            workflow.transition(r, "post", self.admin)

    def test_cancelling_puts_the_birds_back_with_reversals(self):
        r = post(daily(self.w, dead=10, culls=5), self.admin)
        workflow.transition(r, "cancel", self.admin, reason="Entered twice")
        self.assertEqual(self.w["flock"].live_birds(), 6000)
        reversals = LayerBirdLedger.objects.filter(is_reversal=True, movement_type__in=["mortality", "culling"])
        self.assertEqual(sorted(x.quantity for x in reversals), [5, 10])

    def test_one_record_per_shed_per_day_until_it_is_cancelled(self):
        def again():
            return LayerDailyRecord(date=D, flock=self.w["flock"], shed=self.w["shed_a"], mortality=1, culls=0)
        first = daily(self.w)
        with self.assertRaises(ValidationError):
            again().full_clean()                                         # same flock, shed and day
        post(first, self.admin)
        with self.assertRaises(ValidationError):
            again().full_clean()                                         # still taken once posted
        workflow.transition(first, "cancel", self.admin, reason="Wrong figures")
        again().full_clean()                                             # allowed again

    def test_a_different_shed_on_the_same_day_is_a_separate_record(self):
        daily(self.w)
        LayerDailyRecord(date=D, flock=self.w["flock"], shed=self.w["shed_b"], mortality=0, culls=0).full_clean()

    def test_future_date_and_foreign_shed_and_bad_temperatures_are_refused(self):
        for bad in (daily(self.w, day=date.today() + timedelta(days=1)),
                    daily(self.w, shed=make_world()["shed_a"]),
                    daily(self.w, day=D + timedelta(days=3), temp_min_c=30, temp_max_c=20)):
            with self.assertRaises(ValidationError):
                bad.full_clean()

    def test_a_closed_flock_takes_no_records(self):
        LayerFlock.objects.filter(pk=self.w["flock"].pk).update(status="closed")
        closed = LayerFlock.objects.get(pk=self.w["flock"].pk)          # re-read: the cached object is stale
        record = LayerDailyRecord(date=D + timedelta(days=5), flock=closed, shed=self.w["shed_a"],
                                  mortality=1, culls=0)
        with self.assertRaisesMessage(ValidationError, "closed"):
            record.full_clean()

    def test_narration_is_written_and_a_posted_record_is_locked(self):
        r = post(daily(self.w, dead=10, culls=5, water_litres=1260, temp_min_c=21, temp_max_c=27), self.admin)
        self.assertIn("mortality 10, culling 5", r.narration)
        self.assertIn("water 1260", r.narration)
        r.mortality = 99
        with self.assertRaises(ValidationError):
            r.save()


class FeedStockTests(TestCase):
    def setUp(self):
        self.w = housed_world(feed_kg=1000, rate="40")
        self.admin = self.w["admin"]
        self.store, self.item = self.w["store"], self.w["feed"]

    def stock(self):
        return warehouse_item_stock(self.item.pk, self.store.pk)

    def test_posting_issues_stock_through_a_normal_stock_issue(self):
        doc = post(feed(self.w, 330), self.admin)
        self.assertEqual(self.stock(), Decimal("670"))
        link = doc.issue_link
        header = link.stock_document
        self.assertIsInstance(header, StockIssue)
        line = StockIssueItem.objects.get(issue=header)
        self.assertEqual((line.item, line.quantity, line.warehouse), (self.item, Decimal("330"), self.store))
        self.assertEqual(line.rate, Decimal("40.00"))
        self.assertEqual(line.amount, Decimal("13200.00"))
        self.assertEqual(header.chart_of_account, self.w["account"])
        self.assertEqual((link.quantity, link.rate, link.amount), (Decimal("330"), Decimal("40.00"), Decimal("13200.00")))
        self.assertEqual(doc.grams_per_bird, Decimal("55.0"))            # 330 kg over 6,000 birds

    def test_the_item_valuation_method_sets_the_rate(self):
        StockReceiveItem.objects.create(
            receive=StockReceive.objects.create(date=date(2026, 2, 1), chart_of_account=self.w["account"]),
            item=self.item, quantity=Decimal("1000"), rate=Decimal("50"), location_type="warehouse",
            warehouse=self.store)
        doc = post(feed(self.w, 100), self.admin)
        self.assertEqual(doc.issue_link.rate, Decimal("45.00"))         # weighted average of 40 and 50

    def test_not_enough_stock_is_refused_and_leaves_no_stock_document(self):
        doc = workflow.transition(feed(self.w, 1001), "submit", self.admin)
        issues = StockIssue.objects.count()
        with self.assertRaisesMessage(ValidationError, "Not enough stock"):
            workflow.transition(doc, "post", self.admin)
        doc.refresh_from_db()
        self.assertEqual(doc.status, WorkflowDocument.SUBMITTED)
        self.assertEqual((StockIssue.objects.count(), LayerStockLink.objects.count()), (issues, 0))
        self.assertEqual(self.stock(), Decimal("1000"))

    def test_two_postings_cannot_both_spend_the_same_stock(self):
        post(feed(self.w, 700), self.admin)
        second = workflow.transition(feed(self.w, 400, day=D + timedelta(days=1)), "submit", self.admin)
        with self.assertRaises(ValidationError):
            workflow.transition(second, "post", self.admin)
        self.assertEqual(self.stock(), Decimal("300"))

    def test_cancelling_returns_the_stock_with_a_reversing_receive(self):
        doc = post(feed(self.w, 330), self.admin)
        workflow.transition(doc, "cancel", self.admin, reason="Keyed in error")
        self.assertEqual(self.stock(), Decimal("1000"))
        kinds = list(doc.stock_links().values_list("kind", flat=True))
        self.assertEqual(kinds, ["issue", "reversal"])                   # the issue is kept, not deleted
        reversal = doc.stock_links().get(kind="reversal")
        self.assertIsInstance(reversal.stock_document, StockReceive)
        self.assertEqual(reversal.rate, Decimal("40.00"))
        self.assertTrue(StockIssue.objects.filter(pk=doc.issue_link.stock_object_id).exists())

    def test_a_submitted_document_cancels_without_touching_stock(self):
        doc = workflow.transition(feed(self.w, 50), "submit", self.admin)
        workflow.transition(doc, "cancel", self.admin, reason="No longer needed")
        self.assertEqual(self.stock(), Decimal("1000"))
        self.assertFalse(doc.stock_links().exists())

    def test_a_farm_without_a_feed_store_is_refused_clearly(self):
        self.w["farm"].feed_store = None
        self.w["farm"].save()
        doc = workflow.transition(feed(self.w, 10), "submit", self.admin)
        with self.assertRaisesMessage(ValidationError, "has no feed store"):
            workflow.transition(doc, "post", self.admin)

    def test_no_configured_account_is_refused_clearly(self):
        LayerStockSettings.objects.update(feed_account=None)
        doc = workflow.transition(feed(self.w, 10), "submit", self.admin)
        with self.assertRaisesMessage(ValidationError, "No account is set"):
            workflow.transition(doc, "post", self.admin)

    def test_a_failed_post_leaves_the_bird_ledger_alone(self):
        before = LayerBirdLedger.objects.count()
        doc = workflow.transition(feed(self.w, 5000), "submit", self.admin)
        with self.assertRaises(ValidationError):
            workflow.transition(doc, "post", self.admin)
        self.assertEqual(LayerBirdLedger.objects.count(), before)

    def test_warehouse_stock_reports_agree_with_what_layer_issued(self):
        post(feed(self.w, 100), self.admin)
        post(feed(self.w, 150, day=D + timedelta(days=1)), self.admin)
        issued = sum(l.quantity for l in LayerStockLink.objects.filter(kind="issue"))
        self.assertEqual(issued, Decimal("250"))
        self.assertEqual(self.stock(), Decimal("750"))


class HealthEventTests(TestCase):
    def setUp(self):
        self.w = housed_world()
        self.admin = self.w["admin"]

    def test_vaccination_issues_stock_from_the_farm_store(self):
        before = warehouse_item_stock(self.w["vaccine"].pk, self.w["store"].pk)
        post(health(self.w, qty=6, birds=6000), self.admin)
        self.assertEqual(warehouse_item_stock(self.w["vaccine"].pk, self.w["store"].pk), before - 6)

    def test_cannot_treat_more_birds_than_the_shed_holds(self):
        ev = workflow.transition(health(self.w, birds=6001), "submit", self.admin)
        with self.assertRaisesMessage(ValidationError, "holds only 6,000"):
            workflow.transition(ev, "post", self.admin)

    def test_withdrawal_period_and_the_egg_sale_hold(self):
        ev = post(health(self.w, item=self.w["medicine"], kind="medicine", withdrawal_days=7,
                         reason="Respiratory signs"), self.admin)
        self.assertEqual(ev.withdrawal_until, D + timedelta(days=7))
        flock = self.w["flock"]
        self.assertEqual(rearing.egg_sale_blocked_until(flock, as_of=D + timedelta(days=2)), D + timedelta(days=7))
        self.assertEqual(rearing.egg_sale_blocked_until(flock, as_of=D + timedelta(days=7)), D + timedelta(days=7))
        self.assertIsNone(rearing.egg_sale_blocked_until(flock, as_of=D + timedelta(days=8)))

    def test_a_cancelled_event_no_longer_holds_the_eggs(self):
        ev = post(health(self.w, item=self.w["medicine"], kind="medicine", withdrawal_days=7), self.admin)
        workflow.transition(ev, "cancel", self.admin, reason="Never given")
        self.assertIsNone(rearing.egg_sale_blocked_until(self.w["flock"], as_of=D))

    def test_only_a_vaccination_can_fulfil_a_schedule(self):
        sched = LayerVaccinationSchedule.objects.create(name="ND", age_days=7)
        with self.assertRaises(ValidationError):
            health(self.w, kind="medicine", schedule=sched).full_clean()

    def test_cancelling_returns_vaccine_stock(self):
        before = warehouse_item_stock(self.w["vaccine"].pk, self.w["store"].pk)
        ev = post(health(self.w, qty=6), self.admin)
        workflow.transition(ev, "cancel", self.admin, reason="Wrong shed")
        self.assertEqual(warehouse_item_stock(self.w["vaccine"].pk, self.w["store"].pk), before)

    def test_narration_names_the_product_and_the_withdrawal(self):
        ev = health(self.w, item=self.w["medicine"], kind="medicine", withdrawal_days=5, reason="coryza")
        ev.save()
        self.assertIn("Treated 1000 birds", ev.narration)
        self.assertIn("Respiratory Tonic", ev.narration)
        self.assertIn("withheld for 5 days", ev.narration)


class WeightRecordTests(TestCase):
    def setUp(self):
        self.w = housed_world()
        self.admin = self.w["admin"]

    def weigh(self, **kw):
        row = dict(date=D, flock=self.w["flock"], shed=self.w["shed_a"], sample_size=100, avg_weight_g=600)
        row.update(kw)
        return LayerWeightRecord.objects.create(**row)

    def test_a_weight_record_moves_no_birds_and_no_stock(self):
        before = (LayerBirdLedger.objects.count(), StockIssue.objects.count())
        post(self.weigh(), self.admin)
        self.assertEqual(before, (LayerBirdLedger.objects.count(), StockIssue.objects.count()))

    def test_min_and_max_must_bracket_the_average(self):
        with self.assertRaises(ValidationError):
            self.weigh(min_weight_g=700).full_clean()
        with self.assertRaises(ValidationError):
            self.weigh(date=D + timedelta(days=1), max_weight_g=500).full_clean()

    def test_one_weight_record_per_shed_per_day(self):
        self.weigh()
        again = LayerWeightRecord(date=D, flock=self.w["flock"], shed=self.w["shed_a"], sample_size=50,
                                  avg_weight_g=610)
        with self.assertRaises(ValidationError):
            again.full_clean()

    def test_latest_weight_is_the_newest_posted_one(self):
        post(self.weigh(date=D, avg_weight_g=600), self.admin)
        post(self.weigh(date=D + timedelta(days=7), avg_weight_g=690), self.admin)
        self.weigh(date=D + timedelta(days=14), avg_weight_g=999)       # a draft is ignored
        self.assertEqual(rearing.latest_weight(self.w["flock"], as_of=D + timedelta(days=20)).avg_weight_g,
                         Decimal("690"))
