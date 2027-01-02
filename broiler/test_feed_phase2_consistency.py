"""Phase 2 consistency: every report reads the one feed engine.

The Live Flock Summary, the Batch Daily Card and the Batch Wise Feed Scheduling
report each used to work out a flock's requirement, its schedule to date and its
phase cap in its own way. Here they are held to the engine (and so to the Daily
Entry feed summary) on the same flock, with the boundary cases worked by hand.

Figures: a 400 g Pre-Starter over ages 1-12 on a daily standard that sums to
400.00 g, so each day's entitlement is exactly its standard in grams / 1000 kg
per bird. 2,476 chicks; the flock is six days old today.
"""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from broiler.models import (BirdSale, Breed, BreedStandard, BroilerBatch, DailyEntry,
                            LiftingChallan)
from broiler.services import feed_requirement as fr
from broiler.test_feed_ledger import STD, Base
from broiler.views import (_batch_feed_reconciliation_rows, _flock_engine_context,
                           _live_flock_row, daily_entry_lookup_payload)
from inventory.models import StockTransfer

PLACED = 2476


def ent(age):
    """kg per bird the programme owes on ``age``: the standard in grams / 1000."""
    return STD[age] / 1000


class Flock(Base):
    def open(self):
        self.build()
        self.today_real = timezone.localdate()
        self.start = self.today_real - timedelta(days=6)
        self.batch.start_date = self.start
        self.batch.save()
        StockTransfer.objects.filter(to_batch=self.batch).update(date=self.start)
        self.client.force_login(get_user_model().objects.create_superuser("p2c", "p2c@x.com", "Str0ngPass!"))

    def die(self, age, n):
        return DailyEntry.objects.create(farm=self.farm, batch=self.batch, supervisor=self.sup,
                                         date=self.start + timedelta(days=age), mortality=n)

    def feed(self, age, kg):
        return DailyEntry.objects.create(farm=self.farm, batch=self.batch, supervisor=self.sup,
                                         date=self.start + timedelta(days=age),
                                         feed_1=self.pre, feed_1_qty=D(str(kg)))

    def send(self, kg, batch=None):
        return StockTransfer.objects.create(
            date=self.start, item=self.pre, quantity=kg, from_location_type="warehouse",
            from_warehouse=self.wh, to_location_type="farm", to_farm=self.farm,
            to_batch=batch or self.batch)

    def ctx(self, **params):
        params.update({"submit": "1", "status": params.pop("status", "live")})
        return self.client.get(reverse("batch_wise_feed_scheduling_report"), params).context

    def row(self, **params):
        (r,) = [r for r in self.ctx(**params)["rows"] if r["item_id"] == self.pre.id]
        return r

    def elig(self, a, departures):
        return PLACED - sum(n for age, n in departures.items() if age < a)


# ---------------------------------------------------------------------------
# Live Flock Summary
# ---------------------------------------------------------------------------
class LiveFlockSummaryTests(Flock, TestCase):
    def setUp(self):
        self.open()

    def live(self):
        return _live_flock_row(self.batch, self.today_real)

    def test_the_standard_feed_is_for_the_birds_that_were_there_each_day(self):
        self.die(2, 100)
        want = sum(STD[a] * self.elig(a, {2: 100}) for a in range(1, 7)) / 1000
        self.assertEqual(self.live()["std_feed_con"], want)
        # placed x cum_feed (the old rule) would have said 163.76 g x 2,476
        self.assertLess(self.live()["std_feed_con"], sum(STD[a] for a in range(1, 7)) * PLACED / 1000)

    def test_without_departures_it_is_the_standard_for_every_bird_placed(self):
        self.assertEqual(self.live()["std_feed_con"], sum(STD[a] for a in range(1, 7)) * PLACED / 1000)

    def test_lifted_and_sold_birds_stop_eating_the_standard(self):
        BirdSale.objects.create(farm=self.farm, batch=self.batch, date=self.start + timedelta(days=4), birds=200)
        LiftingChallan.objects.create(farm=self.farm, batch=self.batch, status="posted",
                                      date=self.start + timedelta(days=3), total_birds=300)
        LiftingChallan.objects.create(farm=self.farm, batch=self.batch, status="draft",
                                      date=self.start + timedelta(days=3), total_birds=999)   # not a departure
        deps = {3: 300, 4: 200}
        want = sum(STD[a] * self.elig(a, deps) for a in range(1, 7)) / 1000
        self.assertEqual(self.live()["std_feed_con"], want)

    def test_a_hole_in_the_standard_keeps_the_cumulative_figure_not_an_invented_day(self):
        BreedStandard.objects.filter(breed=self.breed, age=4).update(feed_intake=0)
        BreedStandard.objects.filter(breed=self.breed, age=6).update(cum_feed=D("200"))
        self.assertEqual(self.live()["std_feed_con"], D("200") * PLACED / 1000)

    def test_cap_is_judged_on_the_requirement_not_on_the_survivors(self):
        self.die(2, 100)
        # 100 birds left on age 2 hand back 0.365 kg each: 990.40 - 36.50.
        required = D("953.90")
        self.assertEqual(fr.required_by_item(
            [{"item": self.pre.id, "from_age": 1, "to_age": 12, "cap": "0.400"}],
            PLACED, {2: 100}, STD, 12)[0][self.pre.id], required)
        feed = self.feed(5, "953.89")
        r = self.live()
        self.assertFalse(r["phase_cap_reached"])                      # one gram short
        self.assertLess(r["phase_cum_bird"], r["phase_cap"] + D("0.001"))
        feed.feed_1_qty = D("953.90")
        feed.save()
        r = self.live()
        self.assertTrue(r["phase_cap_reached"])                       # exactly the requirement
        self.assertEqual(r["phase_cum_bird"], D("0.400"))
        feed.feed_1_qty = D("954.00")
        feed.save()
        self.assertTrue(self.live()["phase_cap_reached"])

    def test_the_survivors_only_rule_would_have_called_it_early(self):
        self.die(2, 100)
        self.feed(5, "953.00")
        r = self.live()
        self.assertFalse(r["phase_cap_reached"])
        # 953 kg over the 2,376 survivors is 0.4011 kg a bird - past the 0.400 cap.
        self.assertGreater(D("953.00") / 2376, D("0.400"))

    def test_the_page_and_the_single_row_agree(self):
        self.die(2, 100)
        self.feed(5, "500")
        page = self.client.get(reverse("live_flock_summary_report")).context["rows"]
        (row,) = [r for r in page if r["batch_id"] == self.batch.id]
        single = self.live()
        for key in ("std_feed_con", "phase_cap", "phase_cum_bird", "phase_cap_reached"):
            self.assertEqual(row[key], single[key], key)


# ---------------------------------------------------------------------------
# Batch Wise report: the cap boundary
# ---------------------------------------------------------------------------
class BatchWiseCapBoundaryTests(Flock, TestCase):
    def setUp(self):
        self.open()
        self.die(2, 100)                       # requirement 953.90 kg
        self.entry = self.feed(5, "1")

    def actions(self, kg):
        self.entry.feed_1_qty = D(str(kg))
        self.entry.save()
        return self.row()["action_text"]

    def test_just_under_ninety_percent_says_nothing(self):
        self.assertNotIn("cap", self.actions("858.50").lower())

    def test_ninety_percent_exactly_is_nearing_the_cap(self):
        self.assertIn("Nearing cap", self.actions("858.51"))      # 0.9 x 953.90

    def test_one_gram_short_of_the_requirement_is_still_nearing(self):
        text = self.actions("953.89")
        self.assertIn("Nearing cap", text)
        self.assertNotIn("Cap reached", text)

    def test_exactly_the_requirement_is_the_cap_reached(self):
        self.assertIn("Cap reached - final phase", self.actions("953.90"))

    def test_feed_per_surviving_bird_no_longer_trips_it(self):
        # 953 kg / 2,376 survivors = 0.4011 kg, over the 0.400 cap: the old rule said "reached".
        text = self.actions("953.00")
        self.assertNotIn("Cap reached", text)

    def test_the_excess_filter_is_strictly_past_the_requirement(self):
        self.actions("953.90")
        self.assertEqual([r for r in self.ctx(excess="1")["rows"] if r["item_id"] == self.pre.id], [])
        self.actions("953.91")
        self.assertEqual(len([r for r in self.ctx(excess="1")["rows"] if r["item_id"] == self.pre.id]), 1)

    def test_a_lost_bird_on_an_earlier_day_moves_the_threshold(self):
        self.die(4, 40)                        # requirement 953.90 - 40 x 0.315 = 941.30
        self.assertIn("Cap reached", self.actions("941.30"))
        self.assertNotIn("Cap reached", self.actions("941.29"))


# ---------------------------------------------------------------------------
# Batch Daily Card
# ---------------------------------------------------------------------------
class DailyCardTests(Flock, TestCase):
    def setUp(self):
        self.open()
        self.die(2, 100)
        self.send(900)
        self.feed(3, "300")

    def card(self):
        rows, gap = _batch_feed_reconciliation_rows(self.batch, self.today_real)
        return next(r for r in rows if r["item_id"] == self.pre.id)

    def test_it_agrees_with_the_batch_wise_report_on_every_figure_they_share(self):
        card, wise = self.card(), self.row()
        self.assertEqual(card["req_qty"], wise["req_qty"])
        self.assertEqual(card["due_qty"], wise["due_qty"])
        self.assertEqual(card["still_to_send"], wise["pending_qty"])
        self.assertEqual(card["excess_sent"], wise["excess_qty"])
        self.assertEqual(card["avail_qty"], wise["avail_qty"])
        self.assertEqual(card["carry_in"], wise["carry_in"])
        self.assertEqual(card["feed_in"], wise["feed_in"])

    def test_the_figures_are_the_hand_worked_ones(self):
        card = self.card()
        self.assertEqual(card["req_qty"], D("953.90"))
        deps = {2: 100}
        self.assertEqual(card["due_qty"],
                         (sum(ent(a) * self.elig(a, deps) for a in range(1, 7))).quantize(D("0.01")))
        self.assertEqual(card["still_to_send"], D("53.90"))             # 953.90 - 900 sent
        self.assertEqual(card["excess_sent"], D("0.00"))
        self.assertEqual(card["avail_qty"], D("600.00"))                # 900 sent - 300 fed

    def test_it_agrees_with_the_daily_entry_feed_summary(self):
        payload = daily_entry_lookup_payload(
            self.farm.id, (self.today_real + timedelta(days=1)).isoformat(), self.batch.id)
        plan = next(p for p in payload["feed_plan"] if p["item"] == self.pre.id)
        self.assertEqual(D(plan["required_kg"]), self.card()["req_qty"])
        self.assertEqual(D(plan["balance_kg"]), self.card()["avail_qty"])

    def test_over_sent_is_excess_and_nothing_is_pending(self):
        self.send(200)                                                  # 1,100 against 953.90
        card = self.card()
        self.assertEqual((card["still_to_send"], card["excess_sent"]), (D("0.00"), D("146.10")))


# ---------------------------------------------------------------------------
# The ten scenarios, end to end through the Batch Wise report
# ---------------------------------------------------------------------------
class ScenarioTests(Flock, TestCase):
    def setUp(self):
        self.open()

    def required(self, deps):
        return fr.required_by_item(
            [{"item": self.pre.id, "from_age": 1, "to_age": 12, "cap": "0.400"}],
            PLACED, deps, STD, 12)[0][self.pre.id]

    def due(self, deps, age=6):
        return sum(ent(a) * self.elig(a, deps) for a in range(1, age + 1))

    def test_1_normal_mortality(self):
        self.die(2, 100)
        r = self.row()
        self.assertEqual(r["req_qty"], D("953.90"))
        self.assertEqual(r["due_qty"], self.due({2: 100}).quantize(D("0.01")))

    def test_2_several_mortality_entries(self):
        self.die(2, 60)
        self.die(4, 40)
        r = self.row()
        self.assertEqual(r["req_qty"], D("955.90"))      # 990.40 - 60 x 0.365 - 40 x 0.315
        self.assertEqual(r["due_qty"], self.due({2: 60, 4: 40}).quantize(D("0.01")))
        self.assertEqual(r["birds"], PLACED - 100)

    def test_3_partial_lifting_and_a_sale_but_not_a_draft_challan(self):
        LiftingChallan.objects.create(farm=self.farm, batch=self.batch, status="posted",
                                      date=self.start + timedelta(days=4), total_birds=300)
        LiftingChallan.objects.create(farm=self.farm, batch=self.batch, status="draft",
                                      date=self.start + timedelta(days=4), total_birds=500)
        BirdSale.objects.create(farm=self.farm, batch=self.batch, date=self.start + timedelta(days=5), birds=200)
        deps = {4: 300, 5: 200}
        r = self.row()
        # 990.40 - 300 x 0.315 - 200 x 0.27562
        self.assertEqual(r["req_qty"], D("840.78"))
        self.assertEqual(r["req_qty"], self.required(deps).quantize(D("0.01")))
        self.assertEqual(r["due_qty"], self.due(deps).quantize(D("0.01")))
        self.assertEqual(r["birds"], PLACED - 500)

    def test_4_a_closed_flock_read_as_of_its_last_day_is_fully_scheduled(self):
        end = self.start + timedelta(days=6)
        BirdSale.objects.create(farm=self.farm, batch=self.batch, date=end, birds=PLACED)
        self.batch.end_date, self.batch.is_closed = end, True
        self.batch.save()
        r = self.row(status="all")
        # every bird leaves on age 6 and keeps that day: nothing is owed beyond it
        self.assertEqual(r["due_qty"], r["req_qty"])
        self.assertEqual(r["req_qty"], self.due({6: PLACED}).quantize(D("0.01")))

    def test_5_two_flocks_on_one_farm_count_the_pile_once_even_when_one_is_closed(self):
        other = BroilerBatch.objects.create(broiler_farm=self.farm, batch_name="B-0", breed=self.breed,
                                            start_date=self.start - timedelta(days=30))
        StockTransfer.objects.create(date=other.start_date, item=self.chick, quantity=500,
                                     from_location_type="warehouse", from_warehouse=self.wh,
                                     to_location_type="farm", to_farm=self.farm, to_batch=other)
        closed_on = self.start - timedelta(days=1)
        other.end_date, other.is_closed = closed_on, True
        other.save()
        self.send(900)
        DailyEntry.objects.create(farm=self.farm, batch=other, supervisor=self.sup,
                                  date=other.start_date + timedelta(days=5), feed_1=self.pre, feed_1_qty=D("20"))
        self.feed(5, "100")
        c = self.ctx(status="all")
        summary = next(b for b in c["feed_summary"] if b["item_id"] == self.pre.id)
        # live pile today: 900 - 20 - 100 = 780. The closed flock's row reads the pile as it stood
        # the day it closed (-20) but only the latest reading goes into a total.
        self.assertEqual(summary["avail_qty"], D("780.00"))
        self.assertEqual(c["totals"]["avail_qty"], D("780.00"))

    def test_6_over_dispatch(self):
        self.send(1300)
        r = self.row()
        self.assertEqual((r["pending_qty"], r["excess_qty"]), (D("0.00"), D("309.60")))

    def test_7_under_dispatch(self):
        self.send(500)
        r = self.row()
        self.assertEqual((r["pending_qty"], r["excess_qty"]), (D("490.40"), D("0.00")))

    def test_8_carry_over_reduces_the_next_feed_once(self):
        starter = type(self.pre).objects.create(item_code="I2", description="Starter Feed",
                                                category=self.pre.category, standard_cost_per_unit=0)
        from broiler.models import FeedPhaseLine, FeedPhaseMaster
        FeedPhaseLine.objects.create(master=FeedPhaseMaster.objects.get(breed=self.breed), seq_no=2,
                                     from_age=13, to_age=30, feed_item=starter, phase_code="ST",
                                     max_feed_qty=D("1.000"), status="active")
        for a in range(13, 31):
            BreedStandard.objects.create(breed=self.breed, age=a, feed_intake=D(50))
        self.feed(3, "1090.40")                          # 100 kg past Pre-Starter's 990.40
        rows = {r["item_id"]: r for r in self.ctx()["rows"]}
        self.assertEqual(rows[starter.id]["carry_in"], D("100.00"))
        self.assertEqual(rows[starter.id]["pending_qty"], D("2376.00"))     # 2,476 - 100
        # and the cap on Pre-Starter is long past, the Starter one is not
        self.assertIn("Cap reached - change to Starter Feed", rows[self.pre.id]["action_text"])
        self.assertNotIn("Cap reached", rows[starter.id]["action_text"])

    def test_9_a_hole_in_the_standard_gives_a_dash_not_an_invented_schedule(self):
        BreedStandard.objects.filter(breed=self.breed, age=4).update(feed_intake=0)
        r = self.row()
        self.assertIsNone(r["due_qty"])
        self.assertEqual(r["basis"], "")
        self.assertEqual(r["req_qty"], D("990.40"))      # nothing has left, so no standard is needed for it
        self.die(2, 100)                                 # now a departure needs the hole filled
        self.assertEqual(self.row()["req_qty"], D("990.40"))    # left unadjusted, as the engine does

    def test_10_negative_stock_is_visible_and_counted_once_across_flocks(self):
        other = BroilerBatch.objects.create(broiler_farm=self.farm, batch_name="B-2", breed=self.breed,
                                            start_date=self.start)
        StockTransfer.objects.create(date=self.start, item=self.chick, quantity=800,
                                     from_location_type="warehouse", from_warehouse=self.wh,
                                     to_location_type="farm", to_farm=self.farm, to_batch=other)
        self.feed(2, "60")
        c = self.ctx()
        rows = [r for r in c["rows"] if r["item_id"] == self.pre.id]
        self.assertEqual({r["avail_qty"] for r in rows}, {D("-60.00")})
        self.assertEqual(c["totals"]["negative"], 1)
        self.assertEqual(c["totals"]["avail_qty"], D("-60.00"))            # not -120
        self.assertTrue(all("Negative stock" in r["flags"] for r in rows if r["is_first"]))


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------
class QueryCountTests(Flock, TestCase):
    def setUp(self):
        self.open()

    def more_flocks(self, n):
        out = []
        for i in range(n):
            farm = type(self.farm).objects.create(
                branch=self.farm.branch, supervisor=self.sup, farmer=self.farm.farmer,
                region=self.farm.region, line="L1", farm_name=f"F{i}", farm_capacity=1000)
            b = BroilerBatch.objects.create(broiler_farm=farm, batch_name=f"Z{i}", breed=self.breed,
                                            start_date=self.start)
            StockTransfer.objects.create(date=self.start, item=self.chick, quantity=300,
                                         from_location_type="warehouse", from_warehouse=self.wh,
                                         to_location_type="farm", to_farm=farm, to_batch=b)
            DailyEntry.objects.create(farm=farm, batch=b, supervisor=self.sup,
                                      date=self.start + timedelta(days=2), mortality=3)
            out.append(b)
        return out

    def test_the_engine_context_reads_any_number_of_flocks_in_the_same_queries(self):
        def queries(batches):
            with CaptureQueriesContext(connection) as c:
                _flock_engine_context(batches, {b.id: self.today_real for b in batches})
            return len(c)
        one = queries([self.batch])
        batches = [self.batch] + self.more_flocks(7)
        self.assertEqual(queries(batches), one)

    def test_the_batch_wise_report_adds_no_queries_per_flock(self):
        def queries():
            with CaptureQueriesContext(connection) as c:
                self.client.get(reverse("batch_wise_feed_scheduling_report"), {"submit": "1", "status": "live"})
            return len(c)
        before = queries()
        self.more_flocks(8)
        self.assertLessEqual(queries(), before + 8)          # a row per flock, not a reading per flock

    def test_the_daily_card_reconciliation_is_a_fixed_number_of_queries(self):
        def queries():
            with CaptureQueriesContext(connection) as c:
                _batch_feed_reconciliation_rows(self.batch, self.today_real)
            return len(c)
        before = queries()
        self.more_flocks(6)                                   # other farms: must not matter
        self.assertEqual(queries(), before)
