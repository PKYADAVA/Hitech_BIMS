"""A feed fed past its own requirement comes off the next feed's, and the stock
left over shows as Extra.

The figures are the supervisor's own example: Starter fed 344.2 kg past its
requirement, so Finisher's Remaining drops by that much and the farm's total
Remaining is Required less Consumed.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase

from broiler.models import (Branch, Breed, BroilerBatch, BroilerFarm, DailyEntry,
                            Farmer, FeedPhaseLine, FeedPhaseMaster, Region, Supervisor)
from broiler.views import daily_entry_lookup_payload
from inventory.models import Item, ItemCategory, StockTransfer, Warehouse


class FeedCarryOverTests(TestCase):
    def setUp(self):
        self.today = date(2026, 7, 23)
        region = Region.objects.create(description="East")
        branch = Branch.objects.create(branch_name="Akbarpur", region=region, prefix="AKB")
        self.sup = Supervisor.objects.create(branch=branch, name="R. Verma")
        farmer = Farmer.objects.create(farmer_name="S. Yadav")
        self.farm = BroilerFarm.objects.create(
            branch=branch, supervisor=self.sup, farmer=farmer, region=region,
            line="L1", farm_name="Green Valley Farm", farm_capacity=9000)
        self.warehouse = Warehouse.objects.create(name="Akbarpur Store")
        feed_cat = ItemCategory.objects.create(name="Broiler Feed")
        chick_cat = ItemCategory.objects.create(name="Day Old Chicks")
        self.pre = Item.objects.create(item_code="ITM-0001", description="Pre-Starter Feed",
                                       category=feed_cat, standard_cost_per_unit=0)
        self.starter = Item.objects.create(item_code="ITM-0002", description="Starter Feed",
                                           category=feed_cat, standard_cost_per_unit=0)
        self.chick = Item.objects.create(item_code="CHK-001", description="Day Old Chick",
                                         category=chick_cat, standard_cost_per_unit=0)
        self.breed = Breed.objects.create(description="Cobb 500")
        master = FeedPhaseMaster.objects.create(program="Standard", breed=self.breed,
                                                status="active")
        # 1,000 birds: Pre-Starter allows 500 kg, Starter 2,000 kg.
        FeedPhaseLine.objects.create(master=master, seq_no=1, from_age=1, to_age=10,
                                     feed_item=self.pre, phase_code="PS",
                                     max_feed_qty=Decimal("0.500"), status="active")
        FeedPhaseLine.objects.create(master=master, seq_no=2, from_age=11, to_age=40,
                                     feed_item=self.starter, phase_code="ST",
                                     max_feed_qty=Decimal("2.000"), status="active")
        when = self.today - timedelta(days=12)
        self.batch = BroilerBatch.objects.create(broiler_farm=self.farm, batch_name="B-1",
                                                 breed=self.breed, start_date=when)
        StockTransfer.objects.create(
            date=when, item=self.chick, quantity=1000,
            from_location_type="warehouse", from_warehouse=self.warehouse,
            to_location_type="farm", to_farm=self.farm, to_batch=self.batch)

    def send(self, item, kg):
        StockTransfer.objects.create(
            date=self.today - timedelta(days=11), item=item, quantity=kg,
            from_location_type="warehouse", from_warehouse=self.warehouse,
            to_location_type="farm", to_farm=self.farm, to_batch=self.batch)

    def feed(self, item, kg, days_ago):
        DailyEntry.objects.create(
            farm=self.farm, batch=self.batch, supervisor=self.sup,
            date=self.today - timedelta(days=days_ago), feed_1=item, feed_1_qty=kg)

    def rows(self):
        payload = daily_entry_lookup_payload(self.farm.id, self.today.isoformat(), self.batch.id)
        return {r["name"]: r for r in payload["feed_plan"]}, payload

    def test_over_feeding_one_feed_comes_off_the_next(self):
        self.send(self.pre, 700)
        self.send(self.starter, 100)
        self.feed(self.pre, 700, 5)           # 200 kg past Pre-Starter's 500
        rows, payload = self.rows()
        pre, starter = rows["Pre-Starter Feed"], rows["Starter Feed"]
        self.assertEqual(pre["required_kg"], "500.00")
        self.assertEqual(pre["to_feed_kg"], "0.00")
        self.assertEqual(starter["required_kg"], "2000.00")     # its own, still visible
        self.assertEqual(starter["carry_in_kg"], "200.00")
        self.assertEqual(starter["to_feed_kg"], "1800.00")       # 2000 - 200 carried
        self.assertEqual(payload["feed_plan_totals"]["to_feed"], "1800.00")

    def test_total_remaining_is_required_less_consumed(self):
        self.send(self.pre, 700)
        self.feed(self.pre, 700, 5)
        _, payload = self.rows()
        tot = payload["feed_plan_totals"]
        self.assertEqual(Decimal(tot["to_feed"]),
                         Decimal(tot["required"]) - Decimal(tot["fed"]))

    def test_nothing_is_carried_when_no_feed_is_over_fed(self):
        self.send(self.pre, 400)
        self.feed(self.pre, 400, 5)
        rows, _ = self.rows()
        self.assertEqual(rows["Starter Feed"]["carry_in_kg"], "0.00")
        self.assertEqual(rows["Starter Feed"]["to_feed_kg"], "2000.00")

    def test_stock_beyond_what_is_still_needed_is_extra(self):
        self.send(self.pre, 700)
        self.send(self.starter, 2600)
        self.feed(self.pre, 700, 5)
        self.feed(self.starter, 100, 3)       # 2,500 left in store against 2,000 - 200 - 100
        rows, payload = self.rows()
        starter = rows["Starter Feed"]
        self.assertEqual(starter["balance_kg"], "2500.00")
        self.assertEqual(starter["to_feed_kg"], "1700.00")
        self.assertEqual(starter["extra_kg"], "800.00")
        self.assertEqual(rows["Pre-Starter Feed"]["extra_kg"], "0.00")
        self.assertEqual(payload["feed_plan_totals"]["extra"], "800.00")
