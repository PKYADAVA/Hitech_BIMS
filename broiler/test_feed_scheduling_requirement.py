"""The Feed Scheduling report's Total Required Feed is the ledger's figure.

It used to be the phase cap times the birds still alive, which disagreed with
the Daily Entry Feed Summary for every flock that had lost a bird: the Feed
Summary hands back only what a departed bird will never eat, the report handed
back its whole allowance, including the days it had already been fed.
"""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from broiler.models import DailyEntry, FeedPhaseMaster
from broiler.test_feed_ledger import Base
from broiler.views import daily_entry_lookup_payload
from inventory.models import StockTransfer


class SchedulingRequirementTests(Base, TestCase):
    def setUp(self):
        self.build()
        # The report reads "today"; move the flock so it is six days old now.
        today = timezone.localdate()
        start = today - timedelta(days=6)
        self.batch.start_date = start
        self.batch.save()
        StockTransfer.objects.filter(to_batch=self.batch).update(date=start)
        user = get_user_model().objects.create_superuser("fsr", "fsr@x.com", "Str0ngPass!")
        self.client.force_login(user)

    def report_rows(self, **params):
        params.update({"submit": "1", "status": "live"})
        return self.client.get(reverse("batch_wise_feed_scheduling_report"), params).context["rows"]

    def test_no_loss_is_cap_times_placed(self):
        (row,) = [r for r in self.report_rows() if r["item_id"] == self.pre.id]
        self.assertEqual(row["req_qty"], D("990.40"))            # 2476 x 0.400

    def test_a_death_gives_back_only_what_the_bird_would_not_have_eaten(self):
        self.entry(2, mortality=10)
        (row,) = [r for r in self.report_rows() if r["item_id"] == self.pre.id]
        # 10 birds left on age 2 keep 0.035 kg of the 0.400 and give back 0.365.
        self.assertEqual(row["req_qty"], D("986.75"))            # 990.40 - 3.65
        # the old rule (cap x birds alive) read 986.40
        self.assertNotEqual(row["req_qty"], D("986.40"))

    def test_it_matches_the_daily_entry_feed_summary(self):
        self.entry(2, mortality=10)
        (row,) = [r for r in self.report_rows() if r["item_id"] == self.pre.id]
        payload = daily_entry_lookup_payload(
            self.farm.id, (timezone.localdate() + timedelta(days=1)).isoformat(), self.batch.id)
        plan = [p for p in payload["feed_plan"] if p["item"] == self.pre.id]
        self.assertTrue(plan)
        self.assertEqual(D(plan[0]["required_kg"]), row["req_qty"])
