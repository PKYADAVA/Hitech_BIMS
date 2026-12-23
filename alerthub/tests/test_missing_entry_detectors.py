"""The two "nothing has been recorded" detectors, run against a real flock.

``production.batch_not_started`` and ``production.daily_entry_missing`` both
quote how many birds were placed, and both raised ``NameError`` in production
because the name was never imported. They went unnoticed for months because
every test that touched them either replaced them with a stub or ran them
against an empty database, where they return before reaching the line.

So these build the smallest flock that gets a detector past its early exits —
a live batch, chicks booked into it, and (for the second) an old entry — and
assert on the alert that comes out, not merely that nothing raised.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.utils import timezone

from alerthub.models import AlertRule, Notification
from alerthub.services import scan
from broiler.models import (Branch, BroilerBatch, BroilerFarm, DailyEntry, Farmer,
                            Region, Supervisor)
from inventory.models import Item, ItemCategory, StockTransfer

NOT_STARTED = "production.batch_not_started"
ENTRY_MISSING = "production.daily_entry_missing"


class MissingEntryDetectorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        today = timezone.localdate()
        region = Region.objects.create(description="East")
        branch = Branch.objects.create(branch_name="Akbarpur", region=region, prefix="AKB")
        cls.supervisor = Supervisor.objects.create(branch=branch, name="R. Verma")
        farmer = Farmer.objects.create(farmer_name="S. Yadav")
        cls.farm = BroilerFarm.objects.create(
            branch=branch, supervisor=cls.supervisor, farmer=farmer, region=region,
            line="Line A", farm_name="Yadav Farm", farm_capacity=5000)
        cls.chick = Item.objects.create(
            description="Day Old Chicks",
            category=ItemCategory.objects.create(name="Chicks"),
            valuation_method="Weighted Average", standard_cost_per_unit=40,
            usage="Produced", source="Purchased", type="Raw Material",
            item_account="Expense")

        cls.group = Group.objects.create(name="Everyone")
        user = User.objects.create_user("scanner", password="x")
        user.groups.add(cls.group)

        AlertRule.objects.all().delete()
        cls.today = today

    def rule(self, key, threshold):
        rule = AlertRule.objects.create(
            name=key, rule_key=key, priority="high", threshold=threshold,
            operator="gte", is_active=True)
        rule.notify_groups.set([self.group])
        return rule

    def flock(self, name, started_days_ago, placed=4200):
        batch = BroilerBatch.objects.create(
            broiler_farm=self.farm, batch_name=name,
            start_date=self.today - timedelta(days=started_days_ago))
        if placed:
            StockTransfer.objects.create(
                item=self.chick, to_batch=batch, quantity=placed,
                date=batch.start_date)
        return batch

    def entry(self, batch, days_ago):
        return DailyEntry.objects.create(
            batch=batch, farm=self.farm, supervisor=self.supervisor,
            date=self.today - timedelta(days=days_ago), mortality=1, culls=0)

    def test_batch_not_started_raises_and_quotes_the_birds_placed(self):
        batch = self.flock("AKB-1", started_days_ago=5)
        self.rule(NOT_STARTED, threshold=1)

        result = scan(rule_key=NOT_STARTED)

        self.assertEqual(result.failed, [], "the detector raised instead of running")
        alert = Notification.objects.get(rule_key=NOT_STARTED)
        self.assertEqual(alert.object_id, str(batch.pk))
        self.assertEqual(Decimal(alert.metadata["birds_placed"]), 4200)
        self.assertIn("4,200 chicks", alert.message)

    def test_batch_not_started_leaves_a_flock_with_entries_alone(self):
        batch = self.flock("AKB-1", started_days_ago=5)
        self.entry(batch, days_ago=1)
        self.rule(NOT_STARTED, threshold=1)

        result = scan(rule_key=NOT_STARTED)

        self.assertEqual(result.failed, [])
        self.assertFalse(Notification.objects.filter(rule_key=NOT_STARTED).exists())

    def test_daily_entry_missing_raises_and_quotes_the_birds_placed(self):
        batch = self.flock("AKB-2", started_days_ago=20)
        self.entry(batch, days_ago=6)
        self.rule(ENTRY_MISSING, threshold=3)

        result = scan(rule_key=ENTRY_MISSING)

        self.assertEqual(result.failed, [], "the detector raised instead of running")
        alert = Notification.objects.get(rule_key=ENTRY_MISSING)
        self.assertEqual(alert.object_id, str(batch.pk))
        self.assertEqual(int(alert.measured_value), 6)
        self.assertEqual(Decimal(alert.metadata["birds_placed"]), 4200)

    def test_daily_entry_missing_leaves_a_recently_written_flock_alone(self):
        batch = self.flock("AKB-2", started_days_ago=20)
        self.entry(batch, days_ago=1)
        self.rule(ENTRY_MISSING, threshold=3)

        result = scan(rule_key=ENTRY_MISSING)

        self.assertEqual(result.failed, [])
        self.assertFalse(Notification.objects.filter(rule_key=ENTRY_MISSING).exists())
