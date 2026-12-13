"""The Live Flock Summary reads each warehouse's history once, not per transfer.

Every feed, chick and medicine transfer of every open flock is priced off the
warehouse it came from, and each pricing read that warehouse's whole history
again. On fifty flocks the page took most of a minute to open. The history is
now read once per item and warehouse for the whole page, and these tests hold
that the figures are the ones the slower way produced.
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import connection, reset_queries
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from broiler.models import (Branch, BroilerBatch, BroilerFarm, DailyEntry,
                            Farmer, Region, Supervisor)
from broiler.views import _build_batch_report, _live_flock_row
from inventory.models import (Item, ItemCategory, MedicineTransfer,
                              MedicineTransferItem, StockTransfer, Warehouse)
from inventory.services.valuation import compute_issue_rate, reuse_ledger_reads
from purchase.models import GeneralPurchase, GeneralPurchaseItem, Supplier

METHODS = ("Weighted Average", "FIFO", "LIFO", "FEFO", "Standard Costing")


class LiveFlockSpeedTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.region = Region.objects.create(description="East")
        self.branch = Branch.objects.create(
            branch_name="Akbarpur", region=self.region, prefix="AKB")
        self.supervisor = Supervisor.objects.create(branch=self.branch, name="R. Verma")
        self.farmer = Farmer.objects.create(farmer_name="S. Yadav")
        self.supplier = Supplier.objects.create(name="Feed Mills")
        self.store = Warehouse.objects.create(name="Store")
        self.other_store = Warehouse.objects.create(name="Other Store")

        chicks = ItemCategory.objects.create(name="Day Old Chicks")
        feed = ItemCategory.objects.create(name="Broiler Feed")
        medicine = ItemCategory.objects.create(name="Medicine")
        self.chick = self.item("CHK-1", chicks, "Weighted Average")
        self.feeds = [self.item(f"FD-{n}", feed, method)
                      for n, method in enumerate(METHODS)]
        self.vaccines = [self.item(f"MD-{n}", medicine, method)
                         for n, method in enumerate(METHODS)]

        # Stock in at changing rates, in both stores, so every method has
        # layers to choose between; some of it moves on again between stores.
        for item in [self.chick, *self.feeds, *self.vaccines]:
            for store, base in ((self.store, 30), (self.other_store, 55)):
                for days, extra in ((60, 0), (30, 4), (8, 9)):
                    self.buy(item, store, days, base + extra, 100000)
            StockTransfer.objects.create(
                date=self.day(20), item=item, quantity=500, rate=41,
                from_location_type="warehouse", from_warehouse=self.other_store,
                to_location_type="warehouse", to_warehouse=self.store)

        self.batches = [self.flock(n) for n in range(3)]
        user = get_user_model().objects.create_superuser("spd", "s@x.com", "Str0ngPass!")
        self.client.force_login(user)

    # ---- data ---------------------------------------------------------------

    def day(self, days_ago):
        return self.today - timedelta(days=days_ago)

    def item(self, code, category, method):
        return Item.objects.create(
            item_code=code, description=code, category=category,
            valuation_method=method, standard_cost_per_unit=Decimal("12.5"))

    def buy(self, item, store, days_ago, rate, quantity):
        purchase = GeneralPurchase.objects.create(
            date=self.day(days_ago), supplier=self.supplier)
        GeneralPurchaseItem.objects.create(
            purchase=purchase, item=item, farm_warehouse=store,
            rcv_qty=Decimal(quantity), rate=Decimal(rate),
            discount_percent=0, discount_amount=0, gst_percent=0)

    def send(self, item, batch, days_ago, quantity, store=None):
        return StockTransfer.objects.create(
            date=self.day(days_ago), item=item, quantity=quantity, rate=10,
            from_location_type="warehouse", from_warehouse=store or self.store,
            to_location_type="farm", to_farm=batch.broiler_farm, to_batch=batch)

    def medicine(self, item, batch, days_ago, quantity):
        header = MedicineTransfer.objects.create(
            date=self.day(days_ago), from_location_type="warehouse",
            from_warehouse=self.store, to_location_type="farm",
            to_farm=batch.broiler_farm, to_batch=batch)
        return MedicineTransferItem.objects.create(
            transfer=header, item=item, quantity=quantity, rate=10)

    def flock(self, number):
        farm = BroilerFarm.objects.create(
            branch=self.branch, supervisor=self.supervisor, farmer=self.farmer,
            region=self.region, line="L1", farm_name=f"Farm {number}",
            farm_capacity=5000)
        batch = BroilerBatch.objects.create(
            broiler_farm=farm, batch_name=f"B-{number}", start_date=self.day(40))
        self.send(self.chick, batch, 40, 1000)
        for index, item in enumerate(self.feeds):
            self.send(item, batch, 35 - index * 7, 300 + number * 10)
        for index, item in enumerate(self.vaccines):
            self.medicine(item, batch, 33 - index * 6, 20 + number)
        DailyEntry.objects.create(
            farm=farm, batch=batch, supervisor=self.supervisor, date=self.day(2),
            mortality=5, feed_1=self.feeds[0], feed_1_qty=100,
            avg_weight_gms=900)
        return batch

    # ---- the figures ----------------------------------------------------------

    def test_every_rate_is_the_same_read_once_as_read_each_time(self):
        lines = list(MedicineTransferItem.objects.all())
        transfers = list(StockTransfer.objects.all())
        cases = []
        for item in [self.chick, *self.feeds, *self.vaccines]:
            for days in (70, 60, 35, 20, 8, 0):
                for quantity in (1, 100000, 500000):
                    cases.append((item, self.day(days), quantity, {}))
            for t in transfers:
                if t.item_id == item.id:
                    cases.append((item, t.date, t.quantity, {"exclude_transfer_id": t.id}))
            for line in lines:
                if line.item_id == item.id:
                    cases.append((item, line.transfer.date, line.quantity,
                                  {"exclude_medicine_transfer_item_id": line.id}))

        def rates():
            return [compute_issue_rate(item, self.store.id, on, quantity, **kwargs)
                    for item, on, quantity, kwargs in cases]

        plain = rates()
        with reuse_ledger_reads():
            reused = rates()
        self.assertEqual(reused, plain)
        # Guards the test itself: the data has to make the rates differ.
        self.assertGreater(len(set(plain)), 10)

    def test_each_flock_report_is_the_same_read_once_as_read_each_time(self):
        def reports():
            return [repr((_build_batch_report(b, fetch_type="management"),
                          _live_flock_row(b, self.today))) for b in self.batches]

        plain = reports()
        with reuse_ledger_reads():
            reused = reports()
        self.assertEqual(reused, plain)

    def test_a_purchase_saved_after_the_page_is_seen_by_the_next_one(self):
        item = self.feeds[0]
        with reuse_ledger_reads():
            before = compute_issue_rate(item, self.store.id, self.today, 1)
        self.buy(item, self.store, 1, 900, 100000)
        with reuse_ledger_reads():
            after = compute_issue_rate(item, self.store.id, self.today, 1)
        self.assertGreater(after, before)

    # ---- the cost of them -----------------------------------------------------

    def page_queries(self):
        # The log holds a fixed number of queries; a full one counts none.
        reset_queries()
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(reverse("live_flock_summary_report"))
        self.assertEqual(response.status_code, 200)
        self.assertGreater(len(queries), 0)
        return len(queries)

    def test_more_transfers_do_not_mean_more_reading(self):
        before = self.page_queries()
        for batch in self.batches:
            for days in range(12, 2, -1):
                self.send(self.feeds[0], batch, days, 50)
                self.medicine(self.vaccines[1], batch, days, 1)
        # Sixty more transfers to price; each used to cost a dozen queries.
        self.assertLessEqual(self.page_queries(), before + 6)
