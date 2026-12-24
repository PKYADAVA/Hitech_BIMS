"""The append-only feed requirement ledger.

Figures are the specification's: 400 g Pre-Starter over ages 1-12, daily
standard 15/20/25/25 then 39.38 x 7 and 39.34, so a bird leaving on age 1..4
gives back 0.385 / 0.365 / 0.340 / 0.315 kg.
"""
import threading
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.test import TestCase, TransactionTestCase
from django.utils.timezone import now

from alerts import context as actx
from broiler.models import (BirdSale, Branch, Breed, BreedStandard, BroilerBatch,
                            BroilerFarm, DailyEntry, Farmer, FeedPhaseLine,
                            FeedPhaseMaster, FeedRequirementLedger as L,
                            LiftingChallan, Region, Supervisor)
from broiler.services import feed_ledger as fl
from broiler.views import daily_entry_lookup_payload
from inventory.models import Item, ItemCategory, StockTransfer, Warehouse

STD = {1: D(15), 2: D(20), 3: D(25), 4: D(25), **{a: D("39.38") for a in range(5, 12)}, 12: D("39.34")}


class Base:
    def build(self):
        self.today = date(2026, 7, 23)
        region = Region.objects.create(description="East")
        branch = Branch.objects.create(branch_name="Akbarpur", region=region, prefix="AKB")
        self.sup = Supervisor.objects.create(branch=branch, name="R. Verma")
        farmer = Farmer.objects.create(farmer_name="S. Yadav")
        self.farm = BroilerFarm.objects.create(branch=branch, supervisor=self.sup, farmer=farmer,
                                               region=region, line="L1", farm_name="GV", farm_capacity=9000)
        self.wh = Warehouse.objects.create(name="Store")
        fc = ItemCategory.objects.create(name="Broiler Feed")
        cc = ItemCategory.objects.create(name="Day Old Chicks")
        self.pre = Item.objects.create(item_code="I1", description="Pre-Starter Feed", category=fc, standard_cost_per_unit=0)
        self.chick = Item.objects.create(item_code="C1", description="Chick", category=cc, standard_cost_per_unit=0)
        self.breed = Breed.objects.create(description="Cobb")
        m = FeedPhaseMaster.objects.create(program="Std", breed=self.breed, status="active")
        FeedPhaseLine.objects.create(master=m, seq_no=1, from_age=1, to_age=12, feed_item=self.pre,
                                     phase_code="PS", max_feed_qty=D("0.400"), status="active")
        for a, g in STD.items():
            BreedStandard.objects.create(breed=self.breed, age=a, feed_intake=g)
        start = self.today - timedelta(days=6)
        self.batch = BroilerBatch.objects.create(broiler_farm=self.farm, batch_name="B-1",
                                                 breed=self.breed, start_date=start)
        StockTransfer.objects.create(date=start, item=self.chick, quantity=2476,
                                     from_location_type="warehouse", from_warehouse=self.wh,
                                     to_location_type="farm", to_farm=self.farm, to_batch=self.batch)

    def entry(self, age, **kw):
        return DailyEntry.objects.create(farm=self.farm, batch=self.batch, supervisor=self.sup,
                                         date=self.batch.start_date + timedelta(days=age), **kw)

    def active(self):
        """Adjustment rows no reversal points at."""
        rev = set(L.objects.filter(reverses__isnull=False).values_list("reverses_id", flat=True))
        return [r for r in L.objects.filter(entry_kind="adjustment") if r.id not in rev]

    def net(self):
        return sum((r.adjustment_kg for r in L.objects.all()), D(0))


class LedgerTests(Base, TestCase):
    def setUp(self):
        # The ledger syncs on commit; a TestCase never commits, so run the
        # deferred sync at once. (test_feed_ledger_hardening tests the deferral.)
        from unittest import mock
        p = mock.patch("broiler.feed_ledger_signals.transaction.on_commit",
                       side_effect=lambda f, *a, **k: f())
        p.start()
        self.addCleanup(p.stop)
        self.build()

    # ---- what is recorded ---------------------------------------------------

    def test_a_death_is_recorded_with_all_three_entitlements(self):
        e = self.entry(2, mortality=10)
        (r,) = self.active()
        self.assertEqual((r.source_type, r.source_id, r.source_age, r.birds), ("mortality", e.id, 2, 10))
        self.assertEqual((r.feed_item_id, r.phase_from_age, r.phase_to_age), (self.pre.id, 1, 12))
        self.assertEqual(r.original_entitlement_kg, D("0.4"))
        self.assertEqual(r.historical_entitlement_kg, D("0.035"))     # 15 + 20 g kept
        self.assertEqual(r.future_entitlement_kg, D("0.365"))
        self.assertEqual(r.adjustment_kg, D("3.65"))                  # 10 x 0.365
        self.assertEqual(r.historical_entitlement_kg + r.future_entitlement_kg, r.original_entitlement_kg)

    def test_mortality_cull_sale_and_lifting_are_separate_rows_by_source(self):
        self.entry(1, mortality=2, culls=3)
        sale = BirdSale.objects.create(farm=self.farm, batch=self.batch,
                                       date=self.batch.start_date + timedelta(days=3), birds=50)
        ch = LiftingChallan.objects.create(farm=self.farm, batch=self.batch, status="posted",
                                           date=self.batch.start_date + timedelta(days=4), total_birds=40)
        got = {(r.source_type, r.source_id): r.birds for r in self.active()}
        self.assertEqual(got[("mortality", self.batch.daily_entries.get().id)], 2)
        self.assertEqual(got[("cull", self.batch.daily_entries.get().id)], 3)
        self.assertEqual(got[("sale", sale.id)], 50)
        self.assertEqual(got[("lifting", ch.id)], 40)
        self.assertEqual(len(got), 4)

    def test_a_death_after_the_phase_writes_nothing(self):
        self.batch.start_date = self.today - timedelta(days=30)
        self.batch.save()
        DailyEntry.objects.create(farm=self.farm, batch=self.batch, supervisor=self.sup,
                                  date=self.today - timedelta(days=1), mortality=5)
        self.assertEqual(L.objects.count(), 0)

    def test_user_and_reason_are_stamped(self):
        u = get_user_model().objects.create_user("clerk", password="x")
        actx.set_current_actor(u)
        actx.add_extra_meta(reason="Miscount corrected")
        try:
            self.entry(1, mortality=4)
        finally:
            actx.set_current_actor(None)
            actx.clear_current_request()
        r = L.objects.get()
        self.assertEqual((r.created_by_id, r.created_by_label, r.reason), (u.id, "clerk", "Miscount corrected"))
        self.assertEqual(r.calc_version, fl.CALC_VERSION)
        self.assertEqual(len(r.standard_version), 64)

    def test_automatic_reason_names_the_trigger(self):
        self.entry(1, mortality=4)
        self.assertEqual(L.objects.get().reason, "Daily Entry created")

    # ---- idempotence --------------------------------------------------------

    def test_syncing_again_writes_nothing(self):
        self.entry(1, mortality=10)
        n = L.objects.count()
        for _ in range(3):
            self.assertEqual(fl.sync_batch(self.batch.id), {"adjustments": 0, "reversals": 0})
        self.assertEqual(L.objects.count(), n)

    def test_an_unrelated_resave_writes_nothing(self):
        e = self.entry(1, mortality=10)
        n = L.objects.count()
        e.remarks = "x" if hasattr(e, "remarks") else None
        e.save()
        self.assertEqual(L.objects.count(), n)

    def test_backfill_command_is_repeatable(self):
        from django.core.management import call_command
        self.entry(1, mortality=10)
        L.objects.all()           # rows exist from the signal; the command must add none
        n = L.objects.count()
        call_command("sync_feed_ledger", stdout=open("nul" if __import__("os").name == "nt" else "/dev/null", "w"))
        self.assertEqual(L.objects.count(), n)

    # ---- corrections and reversals -----------------------------------------

    def test_correction_reverses_the_old_row_and_adds_a_replacement(self):
        e = self.entry(3, mortality=10)
        first = L.objects.get()
        e.mortality = 4
        e.save()
        rows = list(L.objects.order_by("id"))
        self.assertEqual([r.entry_kind for r in rows], ["adjustment", "reversal", "adjustment"])
        rev, new = rows[1], rows[2]
        self.assertEqual(rev.reverses_id, first.id)
        self.assertEqual(rev.adjustment_kg, -first.adjustment_kg)
        self.assertEqual((first.revision, rev.revision, new.revision), (1, 1, 2))
        self.assertEqual(new.adjustment_kg, D("1.36"))              # 4 x 0.340
        # the original snapshot is untouched
        first.refresh_from_db()
        self.assertEqual((first.birds, first.adjustment_kg), (10, D("3.40")))
        self.assertEqual(self.net(), D("1.36"))
        self.assertEqual(len(self.active()), 1)

    def test_correcting_back_to_an_earlier_value_gets_a_fresh_revision(self):
        e = self.entry(3, mortality=10)
        for n in (4, 10):
            e.mortality = n
            e.save()
        self.assertEqual(sorted(r.revision for r in L.objects.filter(entry_kind="adjustment")), [1, 2, 3])
        self.assertEqual(self.net(), D("3.40"))

    def test_removing_the_deaths_reverses_without_a_replacement(self):
        e = self.entry(3, mortality=10)
        e.mortality = 0
        e.save()
        self.assertEqual([r.entry_kind for r in L.objects.order_by("id")], ["adjustment", "reversal"])
        self.assertEqual(self.net(), D(0))

    def test_deleting_the_entry_reverses_it(self):
        e = self.entry(3, mortality=10)
        e.delete()
        self.assertEqual(self.net(), D(0))
        self.assertEqual(L.objects.count(), 2)

    def test_a_sale_taking_over_a_challan_does_not_count_the_birds_twice(self):
        ch = LiftingChallan.objects.create(farm=self.farm, batch=self.batch, status="posted",
                                           date=self.batch.start_date + timedelta(days=4), total_birds=40)
        self.assertEqual(self.net(), 40 * D("0.315"))
        sale = BirdSale.objects.create(farm=self.farm, batch=self.batch,
                                       date=self.batch.start_date + timedelta(days=4), birds=40)
        ch.bird_sale = sale
        ch.save()
        self.assertEqual(self.net(), 40 * D("0.315"))                # same birds, one adjustment
        self.assertEqual([r.source_type for r in self.active()], ["sale"])

    def test_changing_the_standard_appends_new_rows_under_a_new_version(self):
        self.entry(2, mortality=10)
        old = L.objects.get()
        BreedStandard.objects.filter(breed=self.breed, age=2).update(feed_intake=D("30"))
        fl.sync_batch(self.batch.id, "Standard corrected")
        rows = list(L.objects.order_by("id"))
        self.assertEqual(len(rows), 3)
        self.assertNotEqual(rows[2].standard_version, old.standard_version)
        self.assertEqual(rows[2].reason, "Standard corrected")
        # the first snapshot still reads as it did
        old.refresh_from_db()
        self.assertEqual(old.future_entitlement_kg, D("0.365"))

    # ---- append-only --------------------------------------------------------

    def test_rows_cannot_be_edited_or_deleted(self):
        self.entry(1, mortality=1)
        r = L.objects.get()
        r.birds = 99
        with self.assertRaises(ValueError):
            r.save()
        with self.assertRaises(ValueError):
            r.delete()
        with self.assertRaises(ValueError):
            L.objects.all().update(birds=1)
        with self.assertRaises(ValueError):
            L.objects.all().delete()

    def test_a_row_cannot_be_reversed_twice(self):
        from django.db import IntegrityError
        self.entry(1, mortality=3)
        first = L.objects.get()
        e = self.batch.daily_entries.get()
        e.mortality = 1
        e.save()
        rev = L.objects.get(reverses=first)
        dup = L(**{f.attname: getattr(rev, f.attname) for f in L._meta.concrete_fields if f.attname != "id"})
        with self.assertRaises(IntegrityError), transaction.atomic():
            dup.save()

    # ---- historical reproducibility ----------------------------------------

    def test_an_earlier_moment_replays_as_it_was(self):
        e = self.entry(3, mortality=10)
        import time
        time.sleep(0.05)      # the Windows clock ticks in ~15 ms steps
        before = now()
        time.sleep(0.05)
        e.mortality = 4
        e.save()
        self.assertEqual(fl.adjustments_as_of(self.batch, before), {self.pre.id: D("3.40")})
        self.assertEqual(fl.adjustments_as_of(self.batch), {self.pre.id: D("1.36")})

    # ---- agrees with the lookup --------------------------------------------

    def test_the_ledger_total_equals_the_lookups_adjustment(self):
        self.entry(1, mortality=10)
        self.entry(2, mortality=5, culls=2)
        BirdSale.objects.create(farm=self.farm, batch=self.batch,
                                date=self.batch.start_date + timedelta(days=4), birds=100)
        p = daily_entry_lookup_payload(self.farm.id, self.today.isoformat(), self.batch.id)
        looked_up = sum((D(r["kg"]) for r in p["feed_adjustment_ledger"]), D(0))
        self.assertEqual(looked_up.quantize(D("0.0001")), self.net().quantize(D("0.0001")))
        row = p["feed_plan"][0]
        self.assertEqual(D(row["required_kg"]), (D("990.4") - self.net()).quantize(D("0.01")))

    # ---- returns and transfers ---------------------------------------------

    def test_stock_movements_neither_write_nor_change_adjustments(self):
        self.entry(2, mortality=10)
        n, net = L.objects.count(), self.net()
        for kw in (dict(from_location_type="warehouse", from_warehouse=self.wh,
                        to_location_type="farm", to_farm=self.farm),           # delivery in
                   dict(from_location_type="farm", from_farm=self.farm,
                        to_location_type="warehouse", to_warehouse=self.wh)):  # return out
            StockTransfer.objects.create(date=self.today - timedelta(days=3), item=self.pre,
                                         quantity=100, **kw)
        fl.sync_batch(self.batch.id)
        self.assertEqual((L.objects.count(), self.net()), (n, net))
        p = daily_entry_lookup_payload(self.farm.id, self.today.isoformat(), self.batch.id)
        row = p["feed_plan"][0]
        self.assertEqual(row["required_kg"], str((D("990.4") - D("3.65")).quantize(D("0.01"))))
        self.assertEqual(row["sent_kg"], "0.00")      # 100 in, 100 returned out: nothing stays "sent"

    def test_a_batch_without_departures_has_an_empty_ledger(self):
        self.entry(1, feed_1=self.pre, feed_1_qty=50)
        self.assertEqual(L.objects.count(), 0)


class LedgerConcurrencyTests(Base, TransactionTestCase):
    def setUp(self):
        self.build()

    def test_simultaneous_syncs_do_not_duplicate(self):
        # Rows exist in the DB but no ledger yet: write the entry past the signal.
        DailyEntry.objects.bulk_create([DailyEntry(
            farm=self.farm, batch=self.batch, supervisor=self.sup,
            date=self.batch.start_date + timedelta(days=2), mortality=10, entry_no="DE-X-1")])
        self.assertEqual(L.objects.count(), 0)
        errors, barrier = [], threading.Barrier(4)

        def work():
            try:
                barrier.wait()
                fl.sync_batch(self.batch.id, "race")
            except Exception as ex:      # pragma: no cover
                errors.append(ex)
            finally:
                connection.close()

        ts = [threading.Thread(target=work) for _ in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(errors, [])
        self.assertEqual(L.objects.count(), 1)
        self.assertEqual(L.objects.get().adjustment_kg, D("3.65"))

    def test_simultaneous_daily_entry_saves_on_one_batch_stay_consistent(self):
        errors, barrier = [], threading.Barrier(3)

        def work(age):
            try:
                barrier.wait()
                # explicit number: the numbering of Daily Entries is not what is under test
                self.entry(age, mortality=age, entry_no=f"DE-T-{age}")
            except Exception as ex:      # pragma: no cover
                errors.append(ex)
            finally:
                connection.close()

        ts = [threading.Thread(target=work, args=(a,)) for a in (1, 2, 3)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(errors, [])
        # one active row per entry, whatever the interleaving, and the net is exact
        fl.sync_batch(self.batch.id)
        self.assertEqual(len(self.active()), 3)
        self.assertEqual(self.net(), 1 * D("0.385") + 2 * D("0.365") + 3 * D("0.340"))
