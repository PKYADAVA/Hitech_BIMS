"""Mortality-adjusted lifetime feed requirement (broiler.services.feed_requirement).

Every expected figure below is worked by hand in the comment beside it, not
read back from the code.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.test import SimpleTestCase, TestCase

from broiler.models import (BirdSale, Branch, Breed, BreedStandard, BroilerBatch,
                            BroilerFarm, DailyEntry, Farmer, FeedPhaseLine,
                            FeedPhaseMaster, Region, Supervisor)
from broiler.services import feed_requirement as fr
from broiler.views import daily_entry_lookup_payload
from inventory.models import Item, ItemCategory, StockTransfer, Warehouse

D = Decimal

# The specification's pre-starter: 400 g per bird over ages 1-12, with the
# cumulative standard 15, 35, 60, 85 g after days 1-4. Days 5-12 share the
# remaining 315 g.
PRE = {"item": 1, "from_age": 1, "to_age": 12, "cap": D("0.400")}
# Days 5-12 carry the remaining 315 g in two-decimal figures, as the master stores them.
STD = {1: D(15), 2: D(20), 3: D(25), 4: D(25), **{a: D("39.38") for a in range(5, 12)}, 12: D("39.34")}


def future(age, **kw):
    return fr.future_entitlement_per_bird(PRE["cap"], 1, 12, age, STD, None)


class FutureEntitlementTests(SimpleTestCase):
    def test_spec_values_for_days_1_to_4(self):
        # 400 - cumulative standard
        self.assertEqual(future(1), D("0.385"))
        self.assertEqual(future(2), D("0.365"))
        self.assertEqual(future(3), D("0.340"))
        self.assertEqual(future(4), D("0.315"))

    def test_day_5_is_400_less_cumulative_to_day_5(self):
        # cumulative to day 5 = 85 + 39.38 = 124.38 g -> 275.62 g
        self.assertEqual(future(5), D("0.27562"))

    def test_deaths_on_different_days_give_back_different_amounts(self):
        self.assertNotEqual(future(2), future(10))

    def test_before_the_phase_gives_back_everything(self):
        self.assertEqual(fr.future_entitlement_per_bird(D("0.4"), 13, 26, 5, None, 40), D("0.4"))

    def test_after_the_phase_gives_back_nothing_from_it(self):
        self.assertEqual(future(12), D(0))
        self.assertEqual(future(30), D(0))

    def test_open_ended_phase_without_standard_is_unresolved_not_guessed(self):
        self.assertIsNone(fr.future_entitlement_per_bird(D("1.5"), 27, None, 30, None, None))

    def test_open_ended_phase_is_bounded_by_the_end_of_the_standard(self):
        # ages 27..42 = 16 even days; death on 30 keeps 4 -> 12/16 of 1.5
        self.assertEqual(fr.future_entitlement_per_bird(D("1.5"), 27, None, 30, None, 42), D("1.125"))


class SpecMortalityExample(SimpleTestCase):
    def test_2476_birds_with_the_spec_mortality(self):
        deaths = {1: 10, 2: 5, 3: 10, 4: 5}
        req, ledger, unresolved = fr.required_by_item([PRE], 2476, deaths, STD, None)
        # 10x0.385 + 5x0.365 + 10x0.340 + 5x0.315 = 3.85+1.825+3.4+1.575 = 10.65
        self.assertEqual(sum((r["kg"] for r in ledger), D(0)), D("10.65"))
        # 2476 x 0.4 = 990.4 ; 990.4 - 10.65 = 979.75
        self.assertEqual(req[1], D("979.75"))
        self.assertFalse(unresolved)

    def test_to_feed_with_300_kg_already_fed_leaves_history_alone(self):
        self.assertEqual(fr.to_feed(D("979.75"), D(300)), D("679.75"))

    def test_no_mortality_is_the_plain_lifetime_requirement(self):
        req, ledger, _ = fr.required_by_item([PRE], 2476, {}, STD, None)
        self.assertEqual(req[1], D("990.4"))
        self.assertEqual(ledger, [])

    def test_the_same_departures_give_the_same_answer_every_time(self):
        a = fr.required_by_item([PRE], 2476, {1: 10, 4: 5}, STD, None)[0]
        b = fr.required_by_item([PRE], 2476, {4: 5, 1: 10}, STD, None)[0]
        self.assertEqual(a, b)


class AcrossPhases(SimpleTestCase):
    LINES = [{"item": 1, "from_age": 1, "to_age": 12, "cap": "0.400"},
             {"item": 2, "from_age": 13, "to_age": 26, "cap": "1.200"},
             {"item": 3, "from_age": 27, "to_age": 40, "cap": "1.400"}]

    def test_a_death_in_starter_leaves_prestarter_alone(self):
        # 100 birds die on age 19 (7 of 14 starter days are after it).
        req, _l, _u = fr.required_by_item(self.LINES, 1000, {19: 100}, None, 40)
        self.assertEqual(req[1], D("400"))                    # 1000 x 0.4, nothing given back
        # starter days 13..26 = 14; after 19 = 20..26 = 7 -> 1.2 x 7/14 = 0.6 ; 100 x 0.6 = 60
        self.assertEqual(req[2], D("1200") - D("60"))
        self.assertEqual(req[3], D("1400") - D("140"))        # finisher not started: 100 x 1.4

    def test_a_death_after_every_phase_changes_nothing(self):
        req, _l, _u = fr.required_by_item(self.LINES, 1000, {41: 50}, None, 40)
        self.assertEqual((req[1], req[2], req[3]), (D(400), D(1200), D(1400)))


class DispatchTests(SimpleTestCase):
    """The specification's validation table."""
    ROWS = [("Pre-Starter", "913.6", "25", "15", "888.6", "873.6"),
            ("Starter", "2740.8", "0", "0", "2740.8", "2740.8"),
            ("Finisher", "3426.0", "0", "40", "3426.0", "3386.0")]

    def test_each_phase(self):
        for _n, req, fed, bal, tf, disp in self.ROWS:
            t = fr.to_feed(D(req), D(fed))
            self.assertEqual(t, D(tf))
            self.assertEqual(fr.suggested_dispatch(t, D(bal)), D(disp))

    def test_totals(self):
        req = sum(D(r[1]) for r in self.ROWS)
        self.assertEqual(req, D("7080.4"))
        t = fr.to_feed(req, D(25))
        self.assertEqual(t, D("7055.4"))
        self.assertEqual(fr.suggested_dispatch(t, D(55)), D("7000.4"))

    def test_never_negative(self):
        self.assertEqual(fr.to_feed(D(100), D(150)), D(0))
        self.assertEqual(fr.suggested_dispatch(D(10), D(50)), D(0))


class PayloadTests(TestCase):
    """The engine through the real lookup, from placement records."""

    def setUp(self):
        self.today = date(2026, 7, 23)
        region = Region.objects.create(description="East")
        branch = Branch.objects.create(branch_name="Akbarpur", region=region, prefix="AKB")
        self.sup = Supervisor.objects.create(branch=branch, name="R. Verma")
        farmer = Farmer.objects.create(farmer_name="S. Yadav")
        mk = lambda n: BroilerFarm.objects.create(
            branch=branch, supervisor=self.sup, farmer=farmer, region=region,
            line="L1", farm_name=n, farm_capacity=9000)
        self.farm, self.farm2 = mk("Green Valley"), mk("Blue Hill")
        self.wh = Warehouse.objects.create(name="Store")
        fc = ItemCategory.objects.create(name="Broiler Feed")
        cc = ItemCategory.objects.create(name="Day Old Chicks")
        self.pre = Item.objects.create(item_code="I1", description="Pre-Starter Feed", category=fc, standard_cost_per_unit=0)
        self.stt = Item.objects.create(item_code="I2", description="Starter Feed", category=fc, standard_cost_per_unit=0)
        self.chick = Item.objects.create(item_code="C1", description="Chick", category=cc, standard_cost_per_unit=0)
        self.breed = Breed.objects.create(description="Cobb")
        m = FeedPhaseMaster.objects.create(program="Std", breed=self.breed, status="active")
        FeedPhaseLine.objects.create(master=m, seq_no=1, from_age=1, to_age=12, feed_item=self.pre,
                                     phase_code="PS", max_feed_qty=D("0.400"), status="active")
        FeedPhaseLine.objects.create(master=m, seq_no=2, from_age=13, to_age=26, feed_item=self.stt,
                                     phase_code="ST", max_feed_qty=D("1.200"), status="active")
        for age, g in STD.items():
            BreedStandard.objects.create(breed=self.breed, age=age, feed_intake=g)
        self.batch = self.place(self.farm, "B-1", 2476, self.today - timedelta(days=6))

    def place(self, farm, name, n, when):
        b = BroilerBatch.objects.create(broiler_farm=farm, batch_name=name, breed=self.breed, start_date=when)
        StockTransfer.objects.create(date=when, item=self.chick, quantity=n,
                                     from_location_type="warehouse", from_warehouse=self.wh,
                                     to_location_type="farm", to_farm=farm, to_batch=b)
        return b

    def entry(self, age, batch=None, **kw):
        batch = batch or self.batch
        return DailyEntry.objects.create(farm=batch.broiler_farm, batch=batch, supervisor=self.sup,
                                         date=batch.start_date + timedelta(days=age), **kw)

    def row(self, batch=None, name="Pre-Starter Feed"):
        batch = batch or self.batch
        p = daily_entry_lookup_payload(batch.broiler_farm_id, self.today.isoformat(), batch.id)
        return next(r for r in p["feed_plan"] if r["name"] == name), p

    def test_spec_example_through_the_lookup(self):
        for age, n in {1: 10, 2: 5, 3: 10, 4: 5}.items():
            self.entry(age, mortality=n)
        row, p = self.row()
        self.assertEqual(row["required_kg"], "979.75")
        self.assertEqual(sum(D(r["kg"]) for r in p["feed_adjustment_ledger"] if r["item"] == self.pre.id),
                         D("10.65"))

    def test_the_starter_line_is_untouched_by_deaths_in_prestarter_only_by_its_own_future(self):
        self.entry(2, mortality=10)
        row, _ = self.row(name="Starter Feed")
        # starter not yet started on age 2: full 1.2 comes back for 10 birds
        self.assertEqual(row["required_kg"], str((D(2476 - 10) * D("1.2")).quantize(D("0.01"))))

    def test_correcting_a_mortality_replaces_its_effect_rather_than_adding(self):
        e = self.entry(3, mortality=10)
        first, _ = self.row()
        e.mortality = 4
        e.save()
        again, _ = self.row()
        # 10 x 0.340 = 3.40 ; 4 x 0.340 = 1.36
        self.assertEqual(D(first["required_kg"]), D("990.4") - D("3.40"))
        self.assertEqual(D(again["required_kg"]), D("990.4") - D("1.36"))

    def test_fed_is_never_reduced_by_mortality(self):
        self.entry(1, feed_1=self.pre, feed_1_qty=300)
        before, _ = self.row()
        self.entry(2, mortality=50)
        after, _ = self.row()
        self.assertEqual(before["fed_kg"], after["fed_kg"])
        self.assertEqual(after["fed_kg"], "300.00")

    def test_culls_count_like_deaths_and_once(self):
        self.entry(3, mortality=6, culls=4)
        row, _ = self.row()
        # 10 birds x 0.340
        self.assertEqual(D(row["required_kg"]), D("990.4") - D("3.40"))

    def test_a_partial_sale_is_a_permanent_removal_counted_once(self):
        BirdSale.objects.create(farm=self.farm, batch=self.batch,
                                date=self.batch.start_date + timedelta(days=4), birds=100)
        row, _ = self.row()
        # 100 x 0.315
        self.assertEqual(D(row["required_kg"]), D("990.4") - D("31.5"))

    def test_to_feed_and_dispatch_follow_the_requirement_not_the_stock(self):
        self.entry(1, feed_1=self.pre, feed_1_qty=300)
        StockTransfer.objects.create(date=self.today - timedelta(days=5), item=self.pre, quantity=500,
                                     from_location_type="warehouse", from_warehouse=self.wh,
                                     to_location_type="farm", to_farm=self.farm)
        row, p = self.row()
        self.assertEqual(row["to_feed_kg"], "690.40")             # 990.4 - 300
        self.assertEqual(row["balance_kg"], "200.00")             # 500 received - 300 fed
        self.assertEqual(row["suggested_dispatch_kg"], "490.40")  # 690.4 - 200
        self.assertEqual(row["sent_kg"], "500.00")                # sent is not consumption
        self.assertEqual(p["feed_plan_totals"]["dispatch"],
                         str(sum(D(r["suggested_dispatch_kg"]) for r in p["feed_plan"])))

    def test_feeding_past_the_requirement_floors_to_feed_at_zero(self):
        self.entry(1, feed_1=self.pre, feed_1_qty=1100)
        row, _ = self.row()
        self.assertEqual(row["to_feed_kg"], "0.00")
        self.assertEqual(row["remaining_kg"], "-109.60")          # the over-cap signal survives

    def test_other_farms_and_batches_do_not_leak_in(self):
        other = self.place(self.farm2, "B-9", 1000, self.today - timedelta(days=6))
        self.entry(2, batch=other, mortality=500, feed_1=self.pre, feed_1_qty=200)
        row, _ = self.row()
        self.assertEqual(row["required_kg"], "990.40")
        self.assertEqual(row["fed_kg"], "0.00")
        row2, _ = self.row(batch=other)
        self.assertEqual(row2["fed_kg"], "200.00")

    def test_full_batch_to_lifting(self):
        for age in range(1, 6):
            self.entry(age, feed_1=self.pre, feed_1_qty=100, mortality=2)
        BirdSale.objects.create(farm=self.farm, batch=self.batch,
                                date=self.batch.start_date + timedelta(days=5), birds=2466)
        row, p = self.row()
        self.assertEqual(p["live_birds"], 0)
        self.assertEqual(row["fed_kg"], "500.00")
        # nobody is left to feed: no To Feed and no dispatch, whatever the shortfall
        self.assertEqual((row["to_feed_kg"], row["suggested_dispatch_kg"]), ("0.00", "0.00"))
        # everyone has left by age 5: 2 deaths on each of ages 1..5 plus 2466 sold on 5
        # per-bird future: 0.385, 0.365, 0.340, 0.315, 0.27562
        gave_back = (2 * (D("0.385") + D("0.365") + D("0.340") + D("0.315") + D("0.27562"))
                     + 2466 * D("0.27562"))
        self.assertEqual(D(row["required_kg"]), (D("990.4") - gave_back).quantize(D("0.01")))
