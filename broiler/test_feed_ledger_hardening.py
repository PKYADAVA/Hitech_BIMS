"""Hardening of the feed requirement ledger after the independent review.

Covers: syncing on commit, batch reassignment, failures that stay visible and
retry, the reconciliation service, master/standard drift, standard gaps,
sibling batches sharing farm stock, sale/challan hand-over, queryset updates,
database-level append-only protection, attribution through the phone API and
the two replay clocks.
"""
import threading
from datetime import date, timedelta
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.test import RequestFactory, TestCase, TransactionTestCase
from django.utils.timezone import now
from rest_framework.test import APITestCase

from alerts import context as actx
from broiler.models import (BirdSale, BreedStandard, BroilerBatch, DailyEntry,
                            FeedLedgerIssue as Issue, FeedPhaseMaster, FeedPhaseLine,
                            FeedRequirementLedger as L, LiftingChallan, LiftingWeighment)
from broiler.services import feed_ledger as fl
from broiler.services import feed_ledger_reconcile as rec
from broiler.services import feed_requirement as fr
from broiler.test_feed_ledger import Base
from broiler.views import daily_entry_lookup_payload
from inventory.models import StockTransfer


class Hard(Base):
    """Base fixture; saves sync when the (captured) commit callbacks run."""

    def commit(self):
        return self.captureOnCommitCallbacks(execute=True)

    def row(self, batch=None):
        batch = batch or self.batch
        p = daily_entry_lookup_payload(batch.broiler_farm_id, self.today.isoformat(), batch.id)
        return p["feed_plan"][0], p

    def second_batch(self, name="B-2", n=1000):
        b = BroilerBatch.objects.create(broiler_farm=self.farm, batch_name=name, breed=self.breed,
                                        start_date=self.today - timedelta(days=6))
        StockTransfer.objects.create(date=b.start_date, item=self.chick, quantity=n,
                                     from_location_type="warehouse", from_warehouse=self.wh,
                                     to_location_type="farm", to_farm=self.farm, to_batch=b)
        return b

    def stock(self, kg):
        StockTransfer.objects.create(date=self.today - timedelta(days=5), item=self.pre, quantity=kg,
                                     from_location_type="warehouse", from_warehouse=self.wh,
                                     to_location_type="farm", to_farm=self.farm)


class SyncOnCommitTests(Hard, TestCase):
    def setUp(self):
        self.build()

    def test_nothing_is_written_until_the_transaction_commits(self):
        self.entry(2, mortality=10)
        self.assertEqual(L.objects.count(), 0)          # TestCase never commits
        with self.commit():
            self.entry(3, mortality=5)
        self.assertEqual(L.objects.count(), 2)          # the sync sees both entries

    def test_a_rolled_back_save_writes_nothing(self):
        with self.commit():
            try:
                with transaction.atomic():
                    self.entry(2, mortality=10)
                    raise RuntimeError("rollback")
            except RuntimeError:
                pass
        self.assertEqual(L.objects.count(), 0)

    def test_many_saves_in_one_transaction_settle_to_one_set_of_rows(self):
        with self.commit():
            with transaction.atomic():
                e = self.entry(2, mortality=10)
                e.mortality = 4
                e.save()
        self.assertEqual([r.entry_kind for r in L.objects.all()], ["adjustment"])
        self.assertEqual(L.objects.get().birds, 4)


class BatchReassignmentTests(Hard, TestCase):
    def setUp(self):
        self.build()
        self.b2 = self.second_batch()

    def test_moving_an_entry_syncs_the_old_and_the_new_batch(self):
        with self.commit():
            e = self.entry(2, mortality=10)
        self.assertEqual(L.objects.filter(batch=self.batch, entry_kind="adjustment").count(), 1)
        with self.commit():
            e.batch = self.b2
            e.save()
        net = lambda b: sum((r.adjustment_kg for r in L.objects.filter(batch=b)), D(0))
        self.assertEqual(net(self.batch), D(0))          # old batch gave it back
        self.assertEqual(net(self.b2), D("3.65"))        # new batch took it up
        self.assertEqual(L.objects.filter(batch=self.batch, entry_kind="reversal").count(), 1)


class SyncFailureTests(Hard, TestCase):
    def setUp(self):
        self.build()

    def test_a_failed_sync_does_not_block_the_save_and_is_recorded(self):
        with mock.patch.object(fl, "_desired", side_effect=RuntimeError("boom")):
            with self.assertLogs("broiler.services.feed_ledger", level="ERROR"):
                with self.commit():
                    e = self.entry(2, mortality=10)
        self.assertTrue(DailyEntry.objects.filter(pk=e.pk).exists())    # the record is safe
        self.assertEqual(L.objects.count(), 0)
        issue = Issue.objects.get(kind="sync_failed", resolved_at__isnull=True)
        self.assertEqual(issue.batch_id, self.batch.id)
        self.assertIn("boom", issue.detail)

    def test_repeated_failures_count_up_rather_than_pile_up(self):
        with mock.patch.object(fl, "_desired", side_effect=RuntimeError("boom")):
            with self.assertLogs("broiler.services.feed_ledger", level="ERROR"):
                fl.sync_batch_safely(self.batch.id)
                fl.sync_batch_safely(self.batch.id)
        i = Issue.objects.get(kind="sync_failed")
        self.assertEqual(i.occurrences, 2)

    def test_retry_repairs_the_ledger_and_closes_the_issue(self):
        with mock.patch.object(fl, "_desired", side_effect=RuntimeError("boom")):
            with self.assertLogs("broiler.services.feed_ledger", level="ERROR"):
                with self.commit():
                    self.entry(2, mortality=10)
        out = rec.reconcile_all(retry=True)
        self.assertEqual(out["retried"], 1)
        self.assertEqual(L.objects.get().adjustment_kg, D("3.65"))
        self.assertFalse(Issue.objects.filter(kind="sync_failed", resolved_at__isnull=True).exists())


class ReconciliationTests(Hard, TestCase):
    def setUp(self):
        self.build()

    def test_a_consistent_ledger_reconciles_clean(self):
        with self.commit():
            self.entry(2, mortality=10)
        r = rec.reconcile_batch(self.batch)
        self.assertTrue(r["ok"], r)
        self.assertFalse(Issue.objects.filter(kind="mismatch").exists())

    def test_a_write_that_bypassed_the_signals_is_found_and_then_repaired(self):
        DailyEntry.objects.bulk_create([DailyEntry(
            farm=self.farm, batch=self.batch, supervisor=self.sup, entry_no="DE-BULK-1",
            date=self.batch.start_date + timedelta(days=2), mortality=10)])
        r = rec.reconcile_batch(self.batch)
        self.assertFalse(r["ok"])
        self.assertEqual(r["differences"][self.pre.id], {"records": "3.6500", "ledger": "0.0000"})
        self.assertTrue(Issue.objects.filter(kind="mismatch", resolved_at__isnull=True).exists())
        fixed = rec.reconcile_batch(self.batch, fix=True)
        self.assertTrue(fixed["ok"] and fixed["fixed"])
        self.assertEqual(L.objects.get().adjustment_kg, D("3.65"))
        self.assertFalse(Issue.objects.filter(kind="mismatch", resolved_at__isnull=True).exists())

    def test_a_master_edited_after_the_last_sync_shows_as_drift(self):
        """Effective-date handling: the ledger and the reconciliation read the
        master in force on the same day, so a program that has since been
        replaced is detected, and re-syncing appends reversal + replacement."""
        with self.commit():
            self.entry(2, mortality=10)
        old_total = L.objects.get().adjustment_kg                    # 10 x 0.365
        FeedPhaseMaster.objects.filter(breed=self.breed).update(effective_to=self.today - timedelta(days=1))
        m2 = FeedPhaseMaster.objects.create(program="Std v2", breed=self.breed, status="active",
                                            effective_from=self.today)
        FeedPhaseLine.objects.create(master=m2, seq_no=1, from_age=1, to_age=12, feed_item=self.pre,
                                     phase_code="PS", max_feed_qty=D("0.500"), status="active")
        r = rec.reconcile_batch(self.batch, as_of=self.today)
        self.assertFalse(r["ok"])
        self.assertTrue(r["stale_rows"] or r["differences"])
        rec.reconcile_batch(self.batch, as_of=self.today, fix=True)
        kinds = [x.entry_kind for x in L.objects.order_by("id")]
        self.assertEqual(kinds, ["adjustment", "reversal", "adjustment"])
        self.assertEqual(L.objects.order_by("id").first().adjustment_kg, old_total)   # history kept
        new = L.objects.order_by("id").last()
        self.assertEqual(new.original_entitlement_kg, D("0.5"))
        self.assertNotEqual(new.standard_version, L.objects.order_by("id").first().standard_version)

    def test_the_lookup_and_the_ledger_read_the_same_master_for_the_same_day(self):
        from broiler.views import phase_lines_for
        with self.commit():
            self.entry(2, mortality=10)
        FeedPhaseMaster.objects.filter(breed=self.breed).update(effective_to=self.today - timedelta(days=1))
        # no program in force today: both the lookup's helper and the ledger see none ...
        self.assertEqual(phase_lines_for(self.batch, self.today), [])
        self.assertEqual(fl._desired(self.batch, self.today)[0], {})
        # ... and on a day the program did apply, both see it
        before = self.today - timedelta(days=3)
        self.assertEqual(len(phase_lines_for(self.batch, before)), 1)
        self.assertEqual(len(fl._desired(self.batch, before)[0]), 1)

    def test_late_chick_placements_are_flagged(self):
        StockTransfer.objects.create(date=self.batch.start_date + timedelta(days=2), item=self.chick,
                                     quantity=100, from_location_type="warehouse", from_warehouse=self.wh,
                                     to_location_type="farm", to_farm=self.farm, to_batch=self.batch)
        r = rec.reconcile_batch(self.batch)
        self.assertEqual(len(r["late_placements"]), 2)
        self.assertTrue(Issue.objects.filter(kind="late_placement", resolved_at__isnull=True).exists())

    def test_the_command_exits_non_zero_while_something_differs(self):
        from django.core.management import call_command
        from io import StringIO
        DailyEntry.objects.bulk_create([DailyEntry(
            farm=self.farm, batch=self.batch, supervisor=self.sup, entry_no="DE-BULK-2",
            date=self.batch.start_date + timedelta(days=2), mortality=10)])
        with self.assertRaises(SystemExit) as cm:
            call_command("reconcile_feed_ledger", stdout=StringIO(), stderr=StringIO())
        self.assertEqual(cm.exception.code, 1)
        call_command("reconcile_feed_ledger", "--fix", stdout=StringIO(), stderr=StringIO())


class StandardGapTests(Hard, TestCase):
    def setUp(self):
        self.build()

    def test_a_hole_in_the_standard_is_flagged_not_spread_evenly(self):
        BreedStandard.objects.filter(breed=self.breed, age=3).delete()
        with self.commit():
            self.entry(2, mortality=10)           # inside the phase, so it needs day 3
        self.assertEqual(L.objects.count(), 0)    # no invented adjustment
        row, p = self.row()
        self.assertEqual(row["requirement_basis"], "unresolved")
        self.assertEqual(row["standard_gap_ages"], [3])
        self.assertTrue(row["requirement_unresolved"])
        self.assertEqual(row["required_kg"], "990.40")        # left whole, not guessed
        r = rec.reconcile_batch(self.batch)
        self.assertEqual(r["standard_gaps"][0]["ages"], [3])
        self.assertTrue(Issue.objects.filter(kind="standard_gap", resolved_at__isnull=True).exists())

    def test_a_death_before_the_phase_does_not_need_the_standard(self):
        self.assertEqual(fr.future_entitlement_per_bird(D("0.4"), 13, 26, 5, {1: D(1)}, 40), D("0.4"))

    def test_a_breed_with_no_standard_at_all_is_labelled_even_spread(self):
        BreedStandard.objects.filter(breed=self.breed).delete()
        with self.commit():
            self.entry(1, mortality=12)
        row, _ = self.row()
        self.assertEqual(row["requirement_basis"], "even_spread")
        self.assertEqual(L.objects.get().adjustment_kg, D("12") * D("0.4") * 11 / 12)

    def test_completing_the_standard_clears_the_flag(self):
        BreedStandard.objects.filter(breed=self.breed, age=3).delete()
        rec.reconcile_batch(self.batch)
        BreedStandard.objects.create(breed=self.breed, age=3, feed_intake=D(25))
        rec.reconcile_batch(self.batch)
        self.assertFalse(Issue.objects.filter(kind="standard_gap", resolved_at__isnull=True).exists())


class SiblingBatchTests(Hard, TestCase):
    def setUp(self):
        self.build()
        self.b2 = self.second_batch(n=1000)       # 1000 x 0.4 = 400 kg pre-starter
        # batch 1: 2476 x 0.4 = 990.4 kg

    def dispatch(self, b):
        r, _ = self.row(b)
        return D(r["suggested_dispatch_kg"]), r

    def test_dispatch_is_split_not_subtracted_twice(self):
        self.stock(600)
        d1, r1 = self.dispatch(self.batch)
        d2, r2 = self.dispatch(self.b2)
        farm_need = D("990.40") + D("400.00")
        self.assertEqual(D(r1["sibling_to_feed_kg"]), D("400.00"))
        self.assertEqual(D(r2["sibling_to_feed_kg"]), D("990.40"))
        farm_dispatch = farm_need - 600                       # 790.40
        self.assertEqual(D(r1["farm_suggested_dispatch_kg"]), farm_dispatch)
        # the two shares add up to the farm's dispatch, once
        self.assertEqual((d1 + d2).quantize(D("0.01")), farm_dispatch)
        # and each is pro rata to what it still needs
        self.assertEqual(d1, (farm_dispatch * D("990.40") / farm_need).quantize(D("0.01")))

    def test_old_per_batch_figure_would_have_under_dispatched(self):
        self.stock(600)
        d1, _ = self.dispatch(self.batch)
        d2, _ = self.dispatch(self.b2)
        naive = max(D(0), D("990.40") - 600) + max(D(0), D("400.00") - 600)   # 390.40
        self.assertGreater(d1 + d2, naive)

    def test_stock_that_covers_both_needs_no_dispatch(self):
        self.stock(2000)
        self.assertEqual(self.dispatch(self.batch)[0], D(0))
        self.assertEqual(self.dispatch(self.b2)[0], D(0))

    def test_a_closed_sibling_is_not_counted(self):
        BroilerBatch.objects.filter(pk=self.b2.pk).update(is_closed=True)
        self.stock(600)
        d1, r1 = self.dispatch(self.batch)
        self.assertEqual(D(r1["sibling_to_feed_kg"]), D(0))
        self.assertEqual(d1, D("390.40"))

    def test_a_lone_batch_is_the_plain_to_feed_less_balance(self):
        BroilerBatch.objects.filter(pk=self.b2.pk).update(is_closed=True)
        self.stock(100)
        self.assertEqual(self.dispatch(self.batch)[0], D("890.40"))

    def test_sent_fed_and_balance_keep_their_meaning(self):
        self.stock(600)
        self.entry(1, feed_1=self.pre, feed_1_qty=100)
        r, _ = self.row()
        # Two flocks are open and the 600 kg was booked to no batch: neither
        # flock's Sent claims it (it is reported apart); the farm's one store
        # still holds 500 after this flock's 100.
        self.assertEqual((r["sent_kg"], r["fed_kg"], r["balance_kg"]), ("0.00", "100.00", "500.00"))
        self.assertEqual(r["sent_unassigned_kg"], "600.00")


class SaleChallanTests(Hard, TestCase):
    def setUp(self):
        self.build()

    def challan(self, birds=40, status="posted"):
        return LiftingChallan.objects.create(farm=self.farm, batch=self.batch, status=status,
                                             date=self.batch.start_date + timedelta(days=4),
                                             total_birds=birds)

    def test_taking_over_a_challan_in_one_transaction_never_double_counts(self):
        with self.commit():
            ch = self.challan()
        self.assertEqual([r.source_type for r in L.objects.all()], ["lifting"])
        with self.commit():
            with transaction.atomic():
                sale = BirdSale.objects.create(farm=self.farm, batch=self.batch,
                                               date=ch.date, birds=40)
                ch.bird_sale = sale
                ch.save()
        # no interim row for the sale while the challan was still active
        self.assertEqual(L.objects.filter(source_type="sale", entry_kind="adjustment").count(), 1)
        self.assertEqual(sum((r.adjustment_kg for r in L.objects.all()), D(0)), 40 * D("0.315"))
        self.assertEqual(len([1 for r in L.objects.all() if r.source_type == "sale"]), 1)

    def test_cancelling_a_posted_challan_reverses_it(self):
        with self.commit():
            ch = self.challan()
        with self.commit():
            ch.status = "cancelled"
            ch.save()
        self.assertEqual(sum((r.adjustment_kg for r in L.objects.all()), D(0)), D(0))

    def test_a_queryset_update_of_a_posted_challans_birds_reaches_the_ledger(self):
        # weighments can only be changed while a challan is a draft; the update
        # path still has to reach the ledger whenever a posted challan's totals
        # are recomputed (here: status moved on by a queryset update too).
        ch = self.challan(birds=0, status="draft")
        LiftingWeighment.objects.create(challan=ch, serial=1, birds=30, weight=D("60"))
        LiftingChallan.objects.filter(pk=ch.pk).update(status="posted")
        ch.status = "posted"
        self.assertEqual(L.objects.count(), 0)
        with self.commit():
            ch.recompute_totals()                         # uses queryset.update()
        self.assertEqual(L.objects.get().birds, 30)

    def test_a_draft_challan_recompute_writes_nothing(self):
        with self.commit():
            ch = self.challan(birds=0, status="draft")
        LiftingWeighment.objects.create(challan=ch, serial=1, birds=30, weight=D("60"))
        with self.commit():
            ch.recompute_totals()
        self.assertEqual(L.objects.count(), 0)


class SaleChallanConcurrencyTests(Hard, TransactionTestCase):
    def setUp(self):
        self.build()

    def test_two_invoices_racing_for_one_challan_adjust_once(self):
        from broiler.services import lifting as svc
        ch = LiftingChallan.objects.create(farm=self.farm, batch=self.batch, status="posted",
                                           date=self.batch.start_date + timedelta(days=4),
                                           total_birds=40)
        sales = [BirdSale.objects.create(farm=self.farm, batch=self.batch, date=ch.date, birds=40)
                 for _ in range(2)]
        # settle the ledger for the starting state (sales raised, challan not yet linked)
        outcomes, barrier = [], threading.Barrier(2)

        def work(sale):
            try:
                barrier.wait()
                svc.link_bird_sale(ch, sale)
                outcomes.append("linked")
            except Exception as ex:
                outcomes.append(type(ex).__name__)
            finally:
                connection.close()

        ts = [threading.Thread(target=work, args=(s,)) for s in sales]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sorted(outcomes), ["LiftingError", "linked"])
        fl.sync_batch(self.batch.id)
        rec_res = rec.reconcile_batch(self.batch)
        self.assertTrue(rec_res["ok"], rec_res)
        # the ledger agrees with the records, whichever sale won
        active = [r for r in L.objects.filter(entry_kind="adjustment")
                  if not L.objects.filter(reverses=r).exists()]
        self.assertEqual(sum(r.birds for r in active if r.source_type in ("sale", "lifting")),
                         sum(s.birds for s in sales))   # both sales are real removals; challan is gone


class DatabaseProtectionTests(Hard, TestCase):
    def setUp(self):
        self.build()
        with self.commit():
            self.entry(2, mortality=10)

    def test_the_database_refuses_update_and_delete(self):
        if connection.vendor != "postgresql":
            self.skipTest("trigger is PostgreSQL-only")
        for sql in ("UPDATE broiler_feedrequirementledger SET birds = 1",
                    "DELETE FROM broiler_feedrequirementledger"):
            with self.assertRaises(IntegrityError), transaction.atomic():
                with connection.cursor() as c:
                    c.execute(sql)
        self.assertEqual(L.objects.get().birds, 10)

    def test_a_reversal_must_take_kg_off_and_name_its_target(self):
        r = L.objects.get()
        bad = {f.attname: getattr(r, f.attname) for f in L._meta.concrete_fields if f.attname != "id"}
        bad.update(entry_kind="reversal", reverses_id=None, revision=2)
        with self.assertRaises(IntegrityError), transaction.atomic():
            L(**bad).save()
        bad.update(entry_kind="adjustment", adjustment_kg=D("-1"), revision=3)
        with self.assertRaises(IntegrityError), transaction.atomic():
            L(**bad).save()

    def test_deleting_a_user_who_wrote_ledger_rows_is_refused(self):
        u = get_user_model().objects.create_user("gone", password="x")
        actx.set_current_actor(u)
        try:
            with self.commit():
                self.entry(3, mortality=2)
        finally:
            actx.set_current_actor(None)
        from django.db.models import ProtectedError
        with self.assertRaises(ProtectedError):
            u.delete()


class ReplayClockTests(Hard, TestCase):
    def setUp(self):
        self.build()

    def test_ledger_time_and_transaction_time_are_independent(self):
        import time
        with self.commit():
            e1 = self.entry(1, mortality=10)
        with self.commit():
            self.entry(3, mortality=10)
        time.sleep(0.05)
        t_before_fix = now()
        time.sleep(0.05)
        with self.commit():
            e1.mortality = 4                          # a correction to the day-1 deaths
            e1.save()
        day2 = self.batch.start_date + timedelta(days=2)
        both = {self.pre.id: D("3.85") + D("3.40")}
        # now, every date: corrected day-1 (4 x 0.385) + day-3 (10 x 0.34)
        self.assertEqual(fl.adjustments_as_of(self.batch), {self.pre.id: D("1.54") + D("3.40")})
        # as the ledger stood before the correction
        self.assertEqual(fl.adjustments_as_of(self.batch, t_before_fix), both)
        # only deaths dated before day 2, as they stand now
        self.assertEqual(fl.adjustments_as_of(self.batch, through_date=day2), {self.pre.id: D("1.54")})
        # both clocks together: before the correction AND only before day 2
        self.assertEqual(fl.adjustments_as_of(self.batch, t_before_fix, day2), {self.pre.id: D("3.85")})

    def test_replay_matches_the_lookup_for_an_entry_on_that_day(self):
        with self.commit():
            self.entry(1, mortality=10)
            self.entry(3, mortality=10)
        for age, expected in ((2, D("3.85")), (4, D("7.25"))):
            when = self.batch.start_date + timedelta(days=age)
            p = daily_entry_lookup_payload(self.farm.id, when.isoformat(), self.batch.id)
            looked_up = sum((D(r["kg"]) for r in p["feed_adjustment_ledger"]), D(0))
            self.assertEqual(looked_up.quantize(D("0.01")), expected)
            self.assertEqual(fl.adjustments_as_of(self.batch, through_date=when)[self.pre.id].quantize(D("0.01")),
                             expected)


class ReasonAndAttributionTests(Hard, TestCase):
    def setUp(self):
        self.build()

    def test_a_reason_header_on_the_request_is_carried(self):
        u = get_user_model().objects.create_user("clerk", password="x")
        req = RequestFactory().post("/x", HTTP_X_CHANGE_REASON="Count rechecked with farmer")
        req.user = u
        actx.set_current_request(req)
        try:
            with self.commit():
                self.entry(2, mortality=3)
        finally:
            actx.clear_current_request()
        r = L.objects.get()
        self.assertEqual((r.reason, r.created_by_id), ("Count rechecked with farmer", u.id))

    def test_a_reason_field_in_the_form_post_is_carried(self):
        req = RequestFactory().post("/x", {"reason": "Wrong day entered"})
        req.user = get_user_model().objects.create_user("c2", password="x")
        actx.set_current_request(req)
        try:
            with self.commit():
                self.entry(2, mortality=3)
        finally:
            actx.clear_current_request()
        self.assertEqual(L.objects.get().reason, "Wrong day entered")

    def test_explicit_context_reason_still_wins(self):
        req = RequestFactory().post("/x", HTTP_X_CHANGE_REASON="from header")
        req.user = get_user_model().objects.create_user("c3", password="x")
        actx.set_current_request(req)
        actx.add_extra_meta(reason="from code")
        try:
            with self.commit():
                self.entry(2, mortality=3)
        finally:
            actx.clear_current_request()
        self.assertEqual(L.objects.get().reason, "from code")


class PhoneApiAttributionTests(Hard, APITestCase):
    """A real token, not force_authenticate: the user must reach the ledger
    through the same path the phone uses."""

    def setUp(self):
        self.build()
        self.user = get_user_model().objects.create_superuser("phoneuser", "p@x.com", "Str0ngPass!")

    def test_an_entry_posted_with_a_bearer_token_is_attributed_to_that_user(self):
        login = self.client.post("/api/v1/auth/login",
                                 {"username": "phoneuser", "password": "Str0ngPass!"}, format="json")
        self.assertEqual(login.status_code, 200, login.content)
        token = login.json()["data"]["access"]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        day = (self.batch.start_date + timedelta(days=2)).isoformat()
        with self.commit():
            resp = self.client.post("/api/v1/broiler/daily-entries/", {
                "date": day, "supervisor": self.sup.id, "farm": self.farm.id,
                "mortality": 10, "culls": 0}, format="json",
                HTTP_X_CHANGE_REASON="Phone: recount")
        self.assertEqual(resp.status_code, 201, resp.content)
        r = L.objects.get()
        self.assertEqual((r.created_by_id, r.created_by_label), (self.user.id, "phoneuser"))
        self.assertEqual(r.reason, "Phone: recount")
        self.assertEqual(r.adjustment_kg, D("3.65"))
