"""Open batches whose birds have left but whose placement date is unknown.

Production had two such flocks (61 and 62): Bird Sales, no Start Date and no
chick transfer into the batch. Their age cannot be worked out, so the ledger
rightly holds nothing for them — and the comparison agreed with that in
silence. These tests pin the behaviour of the check that now says so:

* it opens one ``missing_placement`` issue naming the batch, the departure
  evidence, what is missing and what to do;
* it never invents a date, never changes the batch and never writes ledger rows;
* a normal batch (Start Date, or a chick transfer standing in for it) is left
  alone, as are closed batches and batches nothing has left;
* repeating the check counts sightings but opens no second issue and no second
  alert; supplying the date closes the issue on the next check.
"""
from datetime import date, timedelta
from unittest import mock

from django.test import TestCase, override_settings

from alerts.models import Alert
from broiler.models import (BirdSale, BroilerBatch, DailyEntry, FeedLedgerIssue as Issue,
                            FeedRequirementLedger as L)
from broiler.services import feed_ledger as fl
from broiler.services import feed_ledger_reconcile as rec
from broiler.test_feed_ledger_hardening import Hard
from inventory.models import StockTransfer

KIND = Issue.KIND_MISSING_PLACEMENT


class MissingPlacementTests(Hard, TestCase):
    def setUp(self):
        self.build()
        # Two flocks like production's 61 and 62: open, no Start Date, no chick
        # transfer, only Bird Sales (7 and 18 of them).
        self.b61 = self.unplaced("NTW-1401-3", sales=7)
        self.b62 = self.unplaced("NTW-1401-4", sales=18)

    def unplaced(self, name, sales):
        b = BroilerBatch.objects.create(broiler_farm=self.farm, batch_name=name, breed=self.breed)
        self.assertIsNone(b.start_date)
        for i in range(sales):
            BirdSale.objects.create(farm=self.farm, batch=b, date=self.today - timedelta(days=i % 3),
                                    birds=100 + i)
        return b

    def issues(self, batch=None, open_only=True):
        q = Issue.objects.filter(kind=KIND)
        if batch is not None:
            q = q.filter(batch=batch)
        return q.filter(resolved_at__isnull=True) if open_only else q

    def alerts(self):
        return Alert.objects.filter(event_type="feedledgerissue_created").count()

    # ---- what it finds -----------------------------------------------------

    def test_batches_61_and_62_each_get_one_issue_with_the_evidence(self):
        for b, n in ((self.b61, 7), (self.b62, 18)):
            r = rec.reconcile_batch(b)
            self.assertTrue(r["missing_placement"])
            issue = self.issues(b).get()
            self.assertEqual(issue.occurrences, 1)
            d = issue.detail
            self.assertIn(b.batch_name, d)                       # batch identification
            self.assertIn(f"id {b.pk}", d)
            self.assertIn(f"{n} Bird Sales", d)                  # departure evidence
            self.assertIn(str(sum(100 + i for i in range(n))) + " birds", d)
            self.assertIn("no start date and no chick transfer", d)      # what is missing
            self.assertIn("set the batch's Start Date", d)                # corrective action
            self.assertIn("nothing is guessed", d)

    def test_it_is_not_a_mismatch_and_the_run_stays_clean(self):
        r = rec.reconcile_batch(self.b61)
        self.assertTrue(r["ok"])                       # the ledger agrees with the records
        out = rec.reconcile_all()
        self.assertEqual((out["mismatched"], out["failed"]), (0, 0))
        self.assertEqual(Issue.objects.filter(kind=Issue.KIND_MISMATCH).count(), 0)

    def test_deaths_and_culls_are_evidence_too(self):
        b = BroilerBatch.objects.create(broiler_farm=self.farm, batch_name="NTW-DE", breed=self.breed)
        DailyEntry.objects.create(farm=self.farm, batch=b, supervisor=self.sup,
                                  date=self.today, mortality=4, culls=2)
        rec.reconcile_batch(b)
        d = self.issues(b).get().detail
        self.assertIn("1 Daily Entry deaths (4 birds)", d)
        self.assertIn("1 Daily Entry culls (2 birds)", d)

    # ---- what it must not do ----------------------------------------------

    def test_nothing_is_invented_changed_or_written_to_the_ledger(self):
        before = {b.pk: (b.start_date, b.updated_at) for b in (self.b61, self.b62)}
        sales = list(BirdSale.objects.filter(batch__in=(self.b61, self.b62)).order_by("id")
                     .values_list("id", "date", "birds"))
        rec.reconcile_all()
        rec.reconcile_all()
        for b in (self.b61, self.b62):
            b.refresh_from_db()
            self.assertEqual((b.start_date, b.updated_at), before[b.pk])
            self.assertIsNone(b.start_date)
        self.assertEqual(list(BirdSale.objects.filter(batch__in=(self.b61, self.b62)).order_by("id")
                              .values_list("id", "date", "birds")), sales)
        self.assertEqual(L.objects.filter(batch__in=(self.b61, self.b62)).count(), 0)
        self.assertEqual(fl.sync_batch(self.b61.pk, "again"), {"adjustments": 0, "reversals": 0})      # still nothing to write
        self.assertEqual(L.objects.filter(batch=self.b61).count(), 0)

    def test_it_never_repairs_anything_even_with_fix(self):
        rec.reconcile_all(fix=True)
        self.assertEqual(L.objects.filter(batch__in=(self.b61, self.b62)).count(), 0)
        self.assertEqual(self.issues().count(), 2)

    # ---- batches it must leave alone --------------------------------------

    def test_a_normal_batch_with_a_start_date_and_departures_is_left_alone(self):
        with self.commit():
            self.entry(2, mortality=10)
        BirdSale.objects.create(farm=self.farm, batch=self.batch, date=self.today, birds=50)
        r = rec.reconcile_batch(self.batch)
        self.assertFalse(r["missing_placement"])
        self.assertEqual(self.issues(self.batch, open_only=False).count(), 0)

    def test_a_batch_without_a_start_date_but_with_a_chick_transfer_is_left_alone(self):
        b = BroilerBatch.objects.create(broiler_farm=self.farm, batch_name="FROM-TRANSFER", breed=self.breed)
        StockTransfer.objects.create(date=self.today - timedelta(days=5), item=self.chick, quantity=500,
                                     from_location_type="warehouse", from_warehouse=self.wh,
                                     to_location_type="farm", to_farm=self.farm, to_batch=b)
        BirdSale.objects.create(farm=self.farm, batch=b, date=self.today, birds=20)
        self.assertFalse(rec.reconcile_batch(b)["missing_placement"])
        self.assertEqual(self.issues(b, open_only=False).count(), 0)

    def test_a_feed_transfer_does_not_count_as_a_placement(self):
        StockTransfer.objects.create(date=self.today - timedelta(days=5), item=self.pre, quantity=500,
                                     from_location_type="warehouse", from_warehouse=self.wh,
                                     to_location_type="farm", to_farm=self.farm, to_batch=self.b61)
        self.assertTrue(rec.reconcile_batch(self.b61)["missing_placement"])

    def test_a_batch_nothing_has_left_is_left_alone(self):
        b = BroilerBatch.objects.create(broiler_farm=self.farm, batch_name="EMPTY", breed=self.breed)
        DailyEntry.objects.create(farm=self.farm, batch=b, supervisor=self.sup, date=self.today,
                                  mortality=0, culls=0)
        self.assertFalse(rec.reconcile_batch(b)["missing_placement"])
        self.assertFalse(rec.reconcile_batch(
            BroilerBatch.objects.create(broiler_farm=self.farm, batch_name="BLANK", breed=self.breed)
        )["missing_placement"])

    def test_a_closed_batch_is_left_alone(self):
        BroilerBatch.objects.filter(pk=self.b61.pk).update(is_closed=True)
        self.b61.refresh_from_db()
        self.assertFalse(rec.reconcile_batch(self.b61)["missing_placement"])
        self.assertEqual(self.issues(self.b61, open_only=False).count(), 0)

    # ---- same issue and alert pattern as the others -----------------------

    def test_repeated_checks_count_sightings_without_a_second_issue_or_alert(self):
        for _ in range(3):
            rec.reconcile_all()
        for b in (self.b61, self.b62):
            self.assertEqual(self.issues(b, open_only=False).count(), 1)
            self.assertEqual(self.issues(b).get().occurrences, 3)
        self.assertEqual(self.alerts(), 2)             # one per batch, raised when first opened

    def test_the_nightly_task_reports_it_without_failing(self):
        with override_settings(ALERT_SCAN_TOKEN="a-long-random-string"):
            r = self.client.post("/tasks/reconcile-feed-ledger/", HTTP_X_ALERT_SCAN_TOKEN="a-long-random-string")
        body = r.json()
        self.assertEqual(r.status_code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["open_issues"], 2)
        self.assertEqual(self.issues().count(), 2)

    def test_it_never_repairs_through_the_nightly_path(self):
        with mock.patch.object(fl, "sync_batch", side_effect=AssertionError("repair attempted")), \
                mock.patch.object(fl, "sync_batch_safely", side_effect=AssertionError("repair attempted")):
            rec.detect_only()
        self.assertEqual(self.issues().count(), 2)

    def test_supplying_the_date_closes_the_issue_and_the_ledger_follows(self):
        rec.reconcile_batch(self.b61)
        self.assertEqual(self.issues(self.b61).count(), 1)
        BroilerBatch.objects.filter(pk=self.b61.pk).update(start_date=self.today - timedelta(days=60))
        self.b61.refresh_from_db()
        rec.reconcile_batch(self.b61)
        self.assertEqual(self.issues(self.b61).count(), 0)
        self.assertIsNotNone(self.issues(self.b61, open_only=False).get().resolved_at)

    def test_it_can_come_back_as_a_new_issue_and_alert(self):
        rec.reconcile_batch(self.b61)
        BroilerBatch.objects.filter(pk=self.b61.pk).update(start_date=self.today - timedelta(days=60))
        self.b61.refresh_from_db()
        rec.reconcile_batch(self.b61)
        BroilerBatch.objects.filter(pk=self.b61.pk).update(start_date=None)
        self.b61.refresh_from_db()
        rec.reconcile_batch(self.b61)
        self.assertEqual(self.issues(self.b61, open_only=False).count(), 2)
        self.assertEqual(self.issues(self.b61).count(), 1)
