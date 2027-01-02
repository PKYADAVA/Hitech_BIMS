"""Feed Scheduling report, Phase 2: the report follows the feed engine.

Scheduled to Date and Day's Intake follow the daily standard and the birds
actually eligible on each day; a farm's stock is one pile shared by its flocks
and counted once; feed eaten past an earlier feed's requirement is carried into
the next exactly once; and the bulk readers agree with the one-flock readers
the Daily Entry uses.
"""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from broiler.models import (BirdSale, BroilerBatch, DailyEntry, FeedPhaseLine,
                            FeedPhaseMaster, LiftingChallan)
from broiler.services import feed_requirement as fr
from broiler.services import feed_schedule as fs
from broiler.services.feed_ledger import departure_sources
from broiler.test_feed_ledger import STD, Base
from broiler.views import _departures_by_age
from inventory.models import StockTransfer
from inventory.services.item_summary import farm_receipts_balance, farm_receipts_by_batch


# ---------------------------------------------------------------------------
# The arithmetic, with no database.
# ---------------------------------------------------------------------------
class EngineSchedulingTests(TestCase):
    LINES = [{"item": 1, "from_age": 1, "to_age": 12, "cap": "0.400"}]

    def test_a_phase_is_spread_by_the_daily_standard_and_sums_to_the_cap(self):
        ent, basis = fr.daily_entitlement("0.400", 1, 12, STD, 12)
        self.assertEqual(basis, "standard")
        self.assertEqual(sum(ent.values()), D("0.400"))
        # 15 g of a 400.xx g standard: the day's share of the cap, not 400/12.
        total = sum(STD.values())
        self.assertEqual(ent[1], D("0.400") * 15 / total)
        self.assertNotEqual(ent[1], D("0.400") / 12)

    def test_no_standard_is_an_even_spread_and_says_so(self):
        ent, basis = fr.daily_entitlement("0.480", 1, 12, {}, None)
        self.assertEqual(basis, "even_spread")
        self.assertEqual(set(ent.values()), {D("0.040")})

    def test_a_hole_in_the_standard_is_unresolved_not_invented(self):
        std = dict(STD)
        std[6] = D(0)
        self.assertEqual(fr.daily_entitlement("0.400", 1, 12, std, 12), ({}, "unresolved"))
        by_item, basis = fr.scheduled_by_item(self.LINES, 1000, {}, std, 12, 6)
        self.assertNotIn(1, by_item)
        self.assertEqual(basis[1], "unresolved")

    def test_scheduled_to_date_is_the_standard_accumulated_for_the_birds_there(self):
        # 100 birds leave on age 2: they are fed through day 2, not after.
        by_item, _ = fr.scheduled_by_item(self.LINES, 1000, {2: 100}, STD, 12, 4)
        total = sum(STD.values())
        per = lambda a: D("0.400") * STD[a] / total            # noqa: E731
        want = (per(1) + per(2)) * 1000 + (per(3) + per(4)) * 900
        self.assertEqual(by_item[1]["to_date"], want)
        self.assertEqual(by_item[1]["day"], per(4) * 900)
        self.assertEqual(by_item[1]["day_per_bird"], per(4))

    def test_at_the_end_of_the_programme_it_equals_the_requirement(self):
        deps = {2: 100, 7: 30}
        by_item, _ = fr.scheduled_by_item(self.LINES, 1000, deps, STD, 12, 12)
        required, _l, _u = fr.required_by_item(self.LINES, 1000, deps, STD, 12)
        self.assertEqual(by_item[1]["to_date"].quantize(D("0.000001")),
                         required[1].quantize(D("0.000001")))

    def test_before_the_phase_starts_nothing_is_due(self):
        lines = [{"item": 2, "from_age": 13, "to_age": 30, "cap": "1.0"}]
        std = {a: D(50) for a in range(13, 31)}
        by_item, _ = fr.scheduled_by_item(lines, 1000, {}, std, 30, 6)
        self.assertEqual(by_item[2]["to_date"], D(0))

    def test_a_line_with_no_cap_does_not_spoil_the_basis(self):
        lines = self.LINES + [{"item": 1, "from_age": 13, "to_age": None, "cap": "0"}]
        by_item, basis = fr.scheduled_by_item(lines, 1000, {}, STD, 12, 6)
        self.assertEqual(basis[1], "standard")
        self.assertIn(1, by_item)

    def test_carry_over_matches_the_engine_row_by_row(self):
        required = {1: D("1000"), 2: D("2000"), 3: D("3000")}
        fed = {1: D("1300"), 2: D("2100"), 3: D("500")}
        chain = fr.carry_in_by_item([1, 2, 3], required, fed)
        carry, expect = D(0), {}
        for item in (1, 2, 3):
            pos = fr.row_position(required[item], fed[item], 0, 0, 100, carry_in=carry)
            expect[item] = carry
            carry = pos["carry_out"]
        self.assertEqual(chain, expect)
        # 300 over on the first feed; the second needs 2,000 - 300 = 1,700 and is fed 2,100, so 400 goes on.
        self.assertEqual(chain, {1: D(0), 2: D(300), 3: D(400)})


# ---------------------------------------------------------------------------
# The bulk readers agree with the one-flock readers.
# ---------------------------------------------------------------------------
class BulkReaderTests(Base, TestCase):
    def setUp(self):
        self.build()

    def test_departures_match_the_one_flock_reader(self):
        self.entry(1, mortality=2, culls=3)
        self.entry(3, mortality=4)
        BirdSale.objects.create(farm=self.farm, batch=self.batch,
                                date=self.batch.start_date + timedelta(days=3), birds=50)
        LiftingChallan.objects.create(farm=self.farm, batch=self.batch, status="posted",
                                      date=self.batch.start_date + timedelta(days=4), total_birds=40)
        LiftingChallan.objects.create(farm=self.farm, batch=self.batch, status="draft",
                                      date=self.batch.start_date + timedelta(days=4), total_birds=999)
        for offset in (2, 3, 4, 10):                      # every cut-off, early and late
            as_of = self.batch.start_date + timedelta(days=offset)
            want = _departures_by_age(self.batch, as_of + timedelta(days=1), self.batch.start_date)
            got = fs.departures_by_age_bulk([(self.batch.id, self.batch.start_date, as_of)])
            self.assertEqual(got[self.batch.id], want, f"as of day {offset}")

    def test_it_reads_many_flocks_in_a_fixed_number_of_queries(self):
        batches = [(self.batch.id, self.batch.start_date, self.today)]
        for n in range(5):
            b = BroilerBatch.objects.create(broiler_farm=self.farm, batch_name=f"X{n}",
                                            breed=self.breed, start_date=self.batch.start_date)
            batches.append((b.id, b.start_date, self.today))
        with CaptureQueriesContext(connection) as one:
            fs.departures_by_age_bulk(batches[:1])
        with CaptureQueriesContext(connection) as many:
            fs.departures_by_age_bulk(batches)
        self.assertEqual(len(one), len(many))

    def test_farm_stock_and_batch_sent_match_the_daily_entry_readers(self):
        other = BroilerBatch.objects.create(broiler_farm=self.farm, batch_name="B-2",
                                            breed=self.breed, start_date=self.batch.start_date)
        day = self.batch.start_date
        for batch, qty in ((self.batch, 500), (other, 300), (None, 120)):
            StockTransfer.objects.create(
                date=day, item=self.pre, quantity=qty, from_location_type="warehouse",
                from_warehouse=self.wh, to_location_type="farm", to_farm=self.farm, to_batch=batch)
        StockTransfer.objects.create(date=day + timedelta(days=1), item=self.pre, quantity=50,
                                     from_location_type="farm", from_farm=self.farm, from_batch=self.batch,
                                     to_location_type="warehouse", to_warehouse=self.wh)
        self.entry(2, feed_1=self.pre, feed_1_qty=D("80"))
        DailyEntry.objects.create(farm=self.farm, batch=other, supervisor=self.sup,
                                  date=day + timedelta(days=2), feed_1=self.pre, feed_1_qty=D("30"))
        as_of = day + timedelta(days=5)
        cell = fs.farm_feed_positions({(self.farm.id, as_of)}, [self.pre.id])[(self.farm.id, as_of, self.pre.id)]
        arrived = farm_receipts_balance(self.farm.id, self.pre.id, as_of)
        self.assertEqual(cell["pool"], arrived - D("80") - D("30"))        # 870 - 110
        by_batch = farm_receipts_by_batch(self.farm.id, self.pre.id, as_of)
        booked = {k: cell["in"].get(k, D(0)) - cell["out"].get(k, D(0)) for k in set(cell["in"]) | set(cell["out"])}
        self.assertEqual(booked, {k: v for k, v in by_batch.items() if v})

    def test_a_farm_that_fed_more_than_it_was_sent_reads_negative(self):
        self.entry(2, feed_1=self.pre, feed_1_qty=D("60"))
        as_of = self.batch.start_date + timedelta(days=5)
        cell = fs.farm_feed_positions({(self.farm.id, as_of)}, [self.pre.id])[(self.farm.id, as_of, self.pre.id)]
        self.assertEqual(cell["pool"], D("-60"))


# ---------------------------------------------------------------------------
# The report itself.
# ---------------------------------------------------------------------------
class ReportFollowsEngineTests(Base, TestCase):
    def setUp(self):
        self.build()                      # flock is six days old "today" in 2026-07-23 terms
        from django.utils import timezone
        real_today = timezone.localdate()
        start = real_today - timedelta(days=6)
        self.batch.start_date = start
        self.batch.save()
        StockTransfer.objects.filter(to_batch=self.batch).update(date=start)
        self.user = get_user_model().objects.create_superuser("p2", "p2@x.com", "Str0ngPass!")
        self.client.force_login(self.user)
        self.placed = 2476
        self.total = sum(STD.values())

    def ent(self, age):
        return D("0.400") * STD[age] / self.total

    def ctx(self, **params):
        params.update({"submit": "1", "status": "live"})
        return self.client.get(reverse("batch_wise_feed_scheduling_report"), params).context

    def row(self, **params):
        (r,) = [r for r in self.ctx(**params)["rows"] if r["item_id"] == self.pre.id]
        return r

    def test_scheduled_to_date_follows_the_daily_standard(self):
        r = self.row()
        want = sum(self.ent(a) for a in range(1, 7)) * self.placed
        self.assertEqual(r["due_qty"], want.quantize(D("0.01")))
        # the old rule spread the cap evenly: 6/12 of 990.40
        self.assertNotEqual(r["due_qty"], (D("990.40") * 6 / 12).quantize(D("0.01")))
        self.assertEqual(r["basis"], "std")

    def test_a_death_stops_the_bird_being_fed_from_the_next_day(self):
        self.entry(2, mortality=10)
        r = self.row()
        want = (sum(self.ent(a) for a in (1, 2)) * self.placed
                + sum(self.ent(a) for a in (3, 4, 5, 6)) * (self.placed - 10))
        self.assertEqual(r["due_qty"], want.quantize(D("0.01")))

    def test_the_days_intake_is_todays_standard_for_the_eligible_birds(self):
        self.entry(2, mortality=10)
        r = self.row()
        self.assertEqual(r["intake_qty"], (self.ent(6) * (self.placed - 10)).quantize(D("0.01")))
        self.assertEqual(r["intake_bird"], (self.ent(6) * 1000).quantize(D("0.01")))

    def test_the_rate_with_no_entries_is_that_same_day_figure(self):
        self.entry(2, mortality=10)
        r = self.row()
        self.assertEqual(r["rate_basis"], "std")
        self.assertEqual(r["daily_rate"], r["intake_qty"])

    def test_a_breed_with_no_standard_is_an_even_spread_and_flagged(self):
        from broiler.models import BreedStandard
        BreedStandard.objects.filter(breed=self.breed).delete()
        r = self.row()
        self.assertEqual(r["basis"], "even")
        self.assertEqual(r["due_qty"], (D("0.400") * 6 / 12 * self.placed).quantize(D("0.01")))

    def test_sent_is_everything_booked_to_the_batch_less_what_left(self):
        day = self.batch.start_date
        StockTransfer.objects.create(date=day, item=self.pre, quantity=700, from_location_type="warehouse",
                                     from_warehouse=self.wh, to_location_type="farm", to_farm=self.farm,
                                     to_batch=self.batch)
        StockTransfer.objects.create(date=day + timedelta(days=1), item=self.pre, quantity=100,
                                     from_location_type="farm", from_farm=self.farm, from_batch=self.batch,
                                     to_location_type="warehouse", to_warehouse=self.wh)
        r = self.row()
        self.assertEqual((r["feed_in"], r["out_qty"], r["sent_qty"]), (D("700"), D("100"), D("600")))
        self.assertEqual(r["pending_qty"], D("990.40") - D("600"))
        self.assertEqual(r["excess_qty"], D("0.00"))

    def test_sent_past_the_requirement_is_excess_not_a_negative_pending(self):
        StockTransfer.objects.create(date=self.batch.start_date, item=self.pre, quantity=1200,
                                     from_location_type="warehouse", from_warehouse=self.wh,
                                     to_location_type="farm", to_farm=self.farm, to_batch=self.batch)
        r = self.row()
        self.assertEqual(r["pending_qty"], D("0.00"))
        self.assertEqual(r["excess_qty"], D("1200") - D("990.40"))
        summary = [b for b in self.ctx()["feed_summary"] if b["item_id"] == self.pre.id][0]
        self.assertEqual(summary["to_send"], D("0.00"))
        self.assertEqual(summary["excess_qty"], D("1200") - D("990.40"))

    def test_feed_over_fed_is_carried_into_the_next_feed_once(self):
        from broiler.models import BreedStandard
        self.starter = type(self.pre).objects.create(item_code="I2", description="Starter Feed",
                                                     category=self.pre.category, standard_cost_per_unit=0)
        master = FeedPhaseMaster.objects.get(breed=self.breed)
        FeedPhaseLine.objects.create(master=master, seq_no=2, from_age=13, to_age=30, feed_item=self.starter,
                                     phase_code="ST", max_feed_qty=D("1.000"), status="active")
        for a in range(13, 31):
            BreedStandard.objects.create(breed=self.breed, age=a, feed_intake=D(50))
        # Pre-Starter fed 1,090.40 kg against 990.40 required: 100 kg over.
        self.entry(2, feed_1=self.pre, feed_1_qty=D("1090.40"))
        ctx = self.ctx()
        pre = next(r for r in ctx["rows"] if r["item_id"] == self.pre.id)
        st = next(r for r in ctx["rows"] if r["item_id"] == self.starter.id)
        self.assertEqual(pre["carry_in"], D("0.00"))
        self.assertEqual(st["carry_in"], D("100.00"))
        self.assertEqual(st["pending_qty"], (D("1.000") * self.placed - 100).quantize(D("0.01")))
        # and it is the figure the Daily Entry feed summary works to
        from broiler.views import daily_entry_lookup_payload
        from django.utils import timezone
        payload = daily_entry_lookup_payload(
            self.farm.id, (timezone.localdate() + timedelta(days=1)).isoformat(), self.batch.id)
        plan = next(p for p in payload["feed_plan"] if p["item"] == self.starter.id)
        self.assertEqual(D(plan["carry_in_kg"]), st["carry_in"])

    def test_two_flocks_share_one_pile_and_it_is_counted_once(self):
        other = BroilerBatch.objects.create(broiler_farm=self.farm, batch_name="B-2", breed=self.breed,
                                            start_date=self.batch.start_date)
        StockTransfer.objects.create(date=self.batch.start_date, item=self.chick, quantity=1000,
                                     from_location_type="warehouse", from_warehouse=self.wh,
                                     to_location_type="farm", to_farm=self.farm, to_batch=other)
        StockTransfer.objects.create(date=self.batch.start_date, item=self.pre, quantity=900,
                                     from_location_type="warehouse", from_warehouse=self.wh,
                                     to_location_type="farm", to_farm=self.farm, to_batch=self.batch)
        DailyEntry.objects.create(farm=self.farm, batch=other, supervisor=self.sup,
                                  date=self.batch.start_date + timedelta(days=2),
                                  feed_1=self.pre, feed_1_qty=D("150"))
        ctx = self.ctx()
        rows = [r for r in ctx["rows"] if r["item_id"] == self.pre.id]
        self.assertEqual(len(rows), 2)
        self.assertEqual({r["avail_qty"] for r in rows}, {D("750.00")})        # 900 - 150, for both
        self.assertTrue(all(r["stock_shared"] for r in rows))
        self.assertEqual(sum(1 for r in rows if r["stock_first"]), 1)
        summary = next(b for b in ctx["feed_summary"] if b["item_id"] == self.pre.id)
        self.assertEqual(summary["avail_qty"], D("750.00"))                    # not 1,500
        self.assertEqual(ctx["totals"]["avail_qty"], D("750.00"))

    def test_negative_stock_is_shown_as_negative_and_counted(self):
        self.entry(2, feed_1=self.pre, feed_1_qty=D("60"))
        ctx = self.ctx()
        r = next(r for r in ctx["rows"] if r["item_id"] == self.pre.id)
        self.assertEqual(r["avail_qty"], D("-60.00"))
        self.assertIn("Negative stock", r["flags"])
        self.assertEqual(ctx["totals"]["negative"], 1)
        self.assertIn("Stock negative - check transfers", r["action_text"])

    def test_cover_is_the_farms_pile_over_every_flocks_rate(self):
        other = BroilerBatch.objects.create(broiler_farm=self.farm, batch_name="B-2", breed=self.breed,
                                            start_date=self.batch.start_date)
        StockTransfer.objects.create(date=self.batch.start_date, item=self.chick, quantity=1000,
                                     from_location_type="warehouse", from_warehouse=self.wh,
                                     to_location_type="farm", to_farm=self.farm, to_batch=other)
        StockTransfer.objects.create(date=self.batch.start_date, item=self.pre, quantity=900,
                                     from_location_type="warehouse", from_warehouse=self.wh,
                                     to_location_type="farm", to_farm=self.farm, to_batch=self.batch)
        rows = [r for r in self.ctx()["rows"] if r["item_id"] == self.pre.id]
        rate = sum((r["rate_raw"] for r in rows), D(0))
        for r in rows:
            self.assertEqual(r["days_cover"], (D("900") / rate).quantize(D("0.01")))

    def test_the_number_of_queries_does_not_grow_with_the_number_of_flocks(self):
        def queries():
            with CaptureQueriesContext(connection) as c:
                self.client.get(reverse("batch_wise_feed_scheduling_report"), {"submit": "1", "status": "live"})
            return len(c)
        before = queries()
        for n in range(6):
            farm = type(self.farm).objects.create(
                branch=self.farm.branch, supervisor=self.sup, farmer=self.farm.farmer, region=self.farm.region,
                line="L1", farm_name=f"Farm {n}", farm_capacity=1000)
            b = BroilerBatch.objects.create(broiler_farm=farm, batch_name=f"Y{n}", breed=self.breed,
                                            start_date=self.batch.start_date)
            StockTransfer.objects.create(date=b.start_date, item=self.chick, quantity=500,
                                         from_location_type="warehouse", from_warehouse=self.wh,
                                         to_location_type="farm", to_farm=farm, to_batch=b)
        self.assertLessEqual(queries(), before + 6, "each extra flock must not add queries of its own")
