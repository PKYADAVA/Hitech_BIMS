"""Egg collection, grading, inspection and packing, and the figures built from them."""
from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.test import TestCase

from inventory.models import (StockIssue, StockIssueItem, StockReceive, StockReceiveItem,
                              warehouse_item_stock)
from layer import workflow
from layer.models import (LayerBirdLedger, LayerDailyRecord, LayerEggCollection, LayerEggGrade,
                          LayerEggGrading, LayerEggGradingLine, LayerEggInspection, LayerEggPacking,
                          LayerFlock, LayerPackUnit, LayerStockLink, LayerStockSettings, WorkflowDocument)
from layer.services import eggs as E
from layer.tests.factories import egg_world, post

D = date(2026, 3, 10)


def collect(w, day=D, rnd="morning", shed=None, **counts):
    counts.setdefault("good", 0)
    return LayerEggCollection.objects.create(date=day, flock=w["flock"], shed=shed or w["shed_a"],
                                             round=w[rnd], **counts)


def stock(w, item, store=None):
    return warehouse_item_stock(item.pk, (store or w["egg_store"]).pk)


def grade(w, used, lines, wastage=0, day=D):
    g = LayerEggGrading.objects.create(date=day, farm=w["farm"], ungraded_used=used, wastage=wastage)
    for code, qty in lines.items():
        LayerEggGradingLine.objects.create(grading=g, grade=w["grades"][code], quantity=qty)
    return g


class GradeMasterTests(TestCase):
    def setUp(self):
        self.w = egg_world()

    def test_overlapping_weight_bands_are_refused(self):
        item = self.w["ungraded"]
        clash = LayerEggGrade(code="X", name="Clash", min_weight_g=50, max_weight_g=55, item=item)
        with self.assertRaisesMessage(ValidationError, "overlaps"):
            clash.full_clean()

    def test_adjacent_bands_and_an_open_ended_top_band_are_fine(self):
        LayerEggGrade(code="XX", name="Next", min_weight_g=0, max_weight_g=1, item=self.w["ungraded"],
                      is_active=False).full_clean()                     # inactive: never clashes
        top = LayerEggGrade.objects.get(pk=self.w["grades"]["L"].pk)
        self.assertIsNone(top.max_weight_g)
        top.full_clean()

    def test_upper_weight_must_exceed_lower(self):
        with self.assertRaises(ValidationError):
            LayerEggGrade(code="Y", name="Bad", min_weight_g=60, max_weight_g=60, item=self.w["ungraded"],
                          is_active=False).full_clean()


class CollectionTests(TestCase):
    def setUp(self):
        self.w = egg_world()
        self.admin = self.w["admin"]

    def test_classes_split_into_gradeable_and_wasted(self):
        c = collect(self.w, good=900, dirty=40, floor=10, double_yolk=2, cracked=30, broken=10, soft_shell=5,
                    abnormal=2, rejected=1)
        self.assertEqual((c.gradeable, c.wastage, c.total), (952, 48, 1000))
        self.assertEqual(c.wastage_pct, Decimal("4.80"))

    def test_posting_stocks_only_the_gradeable_eggs_as_ungraded(self):
        c = post(collect(self.w, good=900, dirty=40, cracked=30, broken=10), self.admin)
        self.assertEqual(stock(self.w, self.w["ungraded"]), Decimal("940"))      # 900 + 40; 40 wasted not stocked
        link = c.stock_links().get()
        self.assertEqual((link.kind, link.quantity, link.warehouse), ("receipt", Decimal("940"), self.w["egg_store"]))
        self.assertIsInstance(link.stock_document, StockReceive)
        self.assertEqual(link.rate, Decimal("4.00"))                              # the item's standard cost

    def test_several_rounds_add_up_and_share_one_population(self):
        post(collect(self.w, rnd="morning", good=3500), self.admin)
        second = workflow.transition(collect(self.w, rnd="evening", good=2600), "submit", self.admin)
        with self.assertRaisesMessage(ValidationError, "at most one egg a day"):
            workflow.transition(second, "post", self.admin)                       # 6,100 eggs from 6,000 hens
        # fix the count: return it to draft, correct it, post it
        workflow.transition(LayerEggCollection.objects.get(pk=second.pk), "reject", self.admin, reason="Recount")
        fixed = LayerEggCollection.objects.get(pk=second.pk)
        fixed.good = 2500
        fixed.save()
        post(fixed, self.admin)
        self.assertEqual(stock(self.w, self.w["ungraded"]), Decimal("6000"))      # exactly one egg per hen

    def test_a_birds_death_that_day_does_not_remove_its_egg(self):
        post(LayerDailyRecord.objects.create(date=D, flock=self.w["flock"], shed=self.w["shed_a"],
                                             mortality=50, culls=0), self.admin)
        c = collect(self.w, good=6000)
        post(c, self.admin)                                                       # allowed: the hens were alive to lay
        self.assertEqual(stock(self.w, self.w["ungraded"]), Decimal("6000"))

    def test_more_eggs_than_birds_is_refused_and_writes_nothing(self):
        c = workflow.transition(collect(self.w, good=6001), "submit", self.admin)
        before = StockReceive.objects.count()
        with self.assertRaises(ValidationError):
            workflow.transition(c, "post", self.admin)
        self.assertEqual(StockReceive.objects.count(), before)
        self.assertEqual(LayerStockLink.objects.filter(kind="receipt").count(), 0)

    def test_eggs_cannot_come_from_a_shed_before_birds_were_in_it(self):
        c = workflow.transition(collect(self.w, day=date(2026, 3, 1), good=10), "submit", self.admin)
        with self.assertRaises(ValidationError):
            workflow.transition(c, "post", self.admin)

    def test_one_collection_per_round_until_it_is_cancelled(self):
        first = collect(self.w, good=100)
        again = LayerEggCollection(date=D, flock=self.w["flock"], shed=self.w["shed_a"], round=self.w["morning"],
                                   good=50)
        with self.assertRaises(ValidationError):
            again.full_clean()
        post(first, self.admin)
        workflow.transition(first, "cancel", self.admin, reason="Counted twice")
        again.full_clean()

    def test_missing_item_store_or_account_is_refused_clearly(self):
        c = workflow.transition(collect(self.w, good=10), "submit", self.admin)
        LayerStockSettings.objects.update(ungraded_egg_item=None)
        with self.assertRaisesMessage(ValidationError, "No ungraded egg item is set"):
            workflow.transition(c, "post", self.admin)
        LayerStockSettings.objects.update(ungraded_egg_item=self.w["ungraded"])
        self.w["farm"].egg_store = None
        self.w["farm"].save()
        with self.assertRaisesMessage(ValidationError, "has no egg store"):
            workflow.transition(LayerEggCollection.objects.get(pk=c.pk), "post", self.admin)
        self.w["farm"].egg_store = self.w["egg_store"]
        self.w["farm"].save()
        LayerStockSettings.objects.update(egg_account=None)
        with self.assertRaisesMessage(ValidationError, "No account is set"):
            workflow.transition(LayerEggCollection.objects.get(pk=c.pk), "post", self.admin)

    def test_cancelling_takes_the_eggs_back_out(self):
        c = post(collect(self.w, good=500, dirty=20, cracked=5), self.admin)
        workflow.transition(c, "cancel", self.admin, reason="Wrong shed")
        self.assertEqual(stock(self.w, self.w["ungraded"]), Decimal("0"))
        self.assertEqual(list(c.stock_links().values_list("kind", flat=True)), ["receipt", "reversal"])
        self.assertTrue(c.stock_links().get(kind="reversal").reverses.kind == "receipt")

    def test_cancelling_is_refused_once_the_eggs_have_been_graded_away(self):
        c = post(collect(self.w, good=500), self.admin)
        post(grade(self.w, 500, {"M": 500}), self.admin)
        with self.assertRaisesMessage(ValidationError, "already been used"):
            workflow.transition(c, "cancel", self.admin, reason="Too late")
        c.refresh_from_db()
        self.assertEqual(c.status, WorkflowDocument.POSTED)                       # nothing half-reversed
        self.assertEqual(stock(self.w, self.w["grades"]["M"].item), Decimal("500"))

    def test_the_narration_names_the_round_and_the_wastage(self):
        c = collect(self.w, good=90, cracked=10)
        c.save()
        self.assertIn("Collected 100 eggs", c.narration)
        self.assertIn("10 wasted", c.narration)


class GradingTests(TestCase):
    def setUp(self):
        self.w = egg_world()
        self.admin = self.w["admin"]
        post(collect(self.w, good=1000), self.admin)                              # 1,000 ungraded eggs in store

    def test_posting_swaps_ungraded_for_grade_items(self):
        g = post(grade(self.w, 1000, {"S": 100, "M": 450, "L": 440}, wastage=10), self.admin)
        self.assertEqual(stock(self.w, self.w["ungraded"]), Decimal("0"))
        self.assertEqual([stock(self.w, self.w["grades"][c].item) for c in "SML"],
                         [Decimal("100"), Decimal("450"), Decimal("440")])
        kinds = sorted(g.stock_links().values_list("kind", flat=True))
        self.assertEqual(kinds, ["issue", "receipt", "receipt", "receipt"])

    def test_value_is_carried_not_created_or_lost(self):
        g = post(grade(self.w, 1000, {"S": 100, "M": 450, "L": 440}, wastage=10), self.admin)
        out = g.stock_links().get(kind="issue").amount
        into = g.stock_links().filter(kind="receipt").aggregate(t=Sum("amount"))["t"]
        self.assertEqual(out, Decimal("4000.00"))
        # the 10 wasted eggs' cost lands on the graded ones; only the 2-decimal rate rounding differs
        self.assertAlmostEqual(float(into), float(out), delta=0.005 * 990)

    def test_every_egg_must_be_accounted_for(self):
        short = workflow.transition(grade(self.w, 1000, {"M": 900}, wastage=10), "submit", self.admin)
        with self.assertRaisesMessage(ValidationError, "Every egg must be accounted for"):
            workflow.transition(short, "post", self.admin)
        self.assertEqual(stock(self.w, self.w["ungraded"]), Decimal("1000"))

    def test_grading_more_than_the_store_holds_is_refused_and_writes_nothing(self):
        big = workflow.transition(grade(self.w, 1001, {"M": 1001}), "submit", self.admin)
        issues = StockIssue.objects.count()
        with self.assertRaisesMessage(ValidationError, "Not enough stock"):
            workflow.transition(big, "post", self.admin)
        self.assertEqual(StockIssue.objects.count(), issues)
        self.assertEqual(stock(self.w, self.w["ungraded"]), Decimal("1000"))

    def test_a_grading_with_no_lines_cannot_post(self):
        empty = workflow.transition(LayerEggGrading.objects.create(date=D, farm=self.w["farm"], ungraded_used=10),
                                    "submit", self.admin)
        with self.assertRaisesMessage(ValidationError, "Enter the graded quantities"):
            workflow.transition(empty, "post", self.admin)

    def test_cancelling_restores_the_ungraded_eggs_and_removes_the_graded_ones(self):
        g = post(grade(self.w, 1000, {"M": 990}, wastage=10), self.admin)
        workflow.transition(g, "cancel", self.admin, reason="Wrong split")
        self.assertEqual(stock(self.w, self.w["ungraded"]), Decimal("1000"))
        self.assertEqual(stock(self.w, self.w["grades"]["M"].item), Decimal("0"))
        self.assertEqual(g.stock_links().filter(kind="reversal").count(), 2)

    def test_cancelling_is_refused_and_all_or_nothing_if_graded_eggs_have_gone(self):
        g = post(grade(self.w, 1000, {"S": 100, "M": 890}, wastage=10), self.admin)
        # Reversal runs newest-first: grade M is taken back out first, then S. Make S the one
        # that cannot be reversed, so the M reversal has already been written when S fails.
        sold = StockIssue.objects.create(date=D, chart_of_account=self.w["account"])
        StockIssueItem.objects.create(issue=sold, item=self.w["grades"]["S"].item, quantity=Decimal("60"),
                                      rate=Decimal("4"), location_type="warehouse", warehouse=self.w["egg_store"])
        issues = StockIssue.objects.count()
        with self.assertRaisesMessage(ValidationError, "Cannot cancel"):
            workflow.transition(g, "cancel", self.admin, reason="Late")
        g.refresh_from_db()
        self.assertEqual(g.status, WorkflowDocument.POSTED)
        self.assertEqual(g.stock_links().filter(kind="reversal").count(), 0)             # the M reversal rolled back too
        self.assertEqual(StockIssue.objects.count(), issues)
        self.assertEqual(stock(self.w, self.w["grades"]["M"].item), Decimal("890"))      # M is still in the store

    def test_narration_lists_the_grades(self):
        g = grade(self.w, 1000, {"S": 100, "M": 890}, wastage=10)
        g.save()
        self.assertIn("100", g.narration)
        self.assertIn("890", g.narration)


class InspectionTests(TestCase):
    def setUp(self):
        self.w = egg_world()
        self.admin = self.w["admin"]

    def inspect(self, **kw):
        row = dict(date=D, flock=self.w["flock"], shed=self.w["shed_a"], sample_size=200)
        row.update(kw)
        return LayerEggInspection.objects.create(**row)

    def test_defect_rate_and_pass_fail_against_the_configured_limit(self):
        ok = self.inspect(cracked=3, dirty=4, blood_spots=1, weak_shell=1)               # 9 / 200 = 4.5%
        self.assertEqual((ok.defects, ok.defect_pct, ok.passed), (9, Decimal("4.50"), True))
        bad = self.inspect(date=D + timedelta(days=1), cracked=9, dirty=6, weak_shell=3)  # 18 / 200 = 9%
        self.assertEqual((bad.defect_pct, bad.passed), (Decimal("9.00"), False))

    def test_changing_the_limit_changes_the_verdict(self):
        bad = self.inspect(cracked=9, dirty=6, weak_shell=3)
        LayerStockSettings.objects.update(max_defect_pct=Decimal("10"))
        self.assertTrue(self.inspect(date=D + timedelta(days=1), cracked=9, dirty=6, weak_shell=3).passed)
        self.assertTrue(LayerEggInspection.objects.get(pk=bad.pk).passed)

    def test_more_defects_than_eggs_inspected_is_refused(self):
        with self.assertRaises(ValidationError):
            self.inspect(cracked=201).full_clean()

    def test_an_inspection_moves_no_birds_and_no_stock(self):
        before = (LayerBirdLedger.objects.count(), StockIssue.objects.count(), StockReceive.objects.count())
        post(self.inspect(cracked=1), self.admin)
        self.assertEqual(before, (LayerBirdLedger.objects.count(), StockIssue.objects.count(),
                                  StockReceive.objects.count()))


class PackingTests(TestCase):
    def setUp(self):
        self.w = egg_world()
        self.admin = self.w["admin"]
        post(collect(self.w, good=1000), self.admin)
        post(grade(self.w, 1000, {"M": 1000}), self.admin)                                # 1,000 grade-M eggs in store
        self.m = self.w["grades"]["M"]

    def pack(self, packs, unit=None, **kw):
        return LayerEggPacking.objects.create(date=D, farm=self.w["farm"], grade=self.m,
                                              pack_unit=unit or self.w["tray"], packs=packs, **kw)

    def test_eggs_follow_the_configured_pack_size(self):
        p = self.pack(10)
        self.assertEqual(p.eggs, 300)                                                     # 10 trays x 30
        crate = self.pack(2, unit=self.w["crate"])
        self.assertEqual(crate.eggs, 720)
        self.w["tray"].eggs_per_unit = 20                                                 # a tray size change applies to new packings
        self.w["tray"].save()
        self.assertEqual(self.pack(10).eggs, 200)
        self.assertEqual(LayerEggPacking.objects.get(pk=p.pk).eggs, 300)                  # history is untouched

    def test_packing_does_not_change_egg_stock(self):
        post(self.pack(10), self.admin)
        self.assertEqual(stock(self.w, self.m.item), Decimal("1000"))

    def test_cannot_pack_more_eggs_than_are_held_loose(self):
        post(self.pack(30), self.admin)                                                   # 900 packed, 100 loose
        more = workflow.transition(self.pack(4), "submit", self.admin)                    # 120 eggs
        with self.assertRaisesMessage(ValidationError, "100 eggs of grade"):
            workflow.transition(more, "post", self.admin)
        post(self.pack(3), self.admin)                                                    # 90 fits

    def test_packing_material_is_issued_from_the_store(self):
        before = stock(self.w, self.w["pad"])
        p = post(self.pack(10, material_item=self.w["pad"], material_qty=Decimal("10")), self.admin)
        self.assertEqual(stock(self.w, self.w["pad"]), before - 10)
        self.assertEqual(p.issue_link.quantity, Decimal("10"))

    def test_material_item_and_quantity_go_together(self):
        with self.assertRaises(ValidationError):
            self.pack(5, material_item=self.w["pad"]).full_clean()

    def test_not_enough_packing_material_is_refused_and_writes_nothing(self):
        p = workflow.transition(self.pack(5, material_item=self.w["pad"], material_qty=Decimal("9999")),
                                "submit", self.admin)
        with self.assertRaisesMessage(ValidationError, "Not enough stock"):
            workflow.transition(p, "post", self.admin)

    def test_cancelling_returns_the_material_and_frees_the_eggs(self):
        before = stock(self.w, self.w["pad"])
        p = post(self.pack(30, material_item=self.w["pad"], material_qty=Decimal("30")), self.admin)
        workflow.transition(p, "cancel", self.admin, reason="Repacked")
        self.assertEqual(stock(self.w, self.w["pad"]), before)
        post(self.pack(33), self.admin)                                                   # 990 eggs fit again


class ProductionFigureTests(TestCase):
    def setUp(self):
        self.w = egg_world()
        self.admin = self.w["admin"]
        self.flock = self.w["flock"]

    def test_hen_day_uses_average_birds_and_counts_the_population_once(self):
        post(LayerDailyRecord.objects.create(date=D, flock=self.flock, shed=self.w["shed_a"], mortality=10,
                                             culls=0), self.admin)                         # 6,000 at start, 5,990 at end
        post(collect(self.w, rnd="morning", good=2700, cracked=30), self.admin)
        post(collect(self.w, rnd="evening", good=1700, cracked=20), self.admin)
        # 4,450 eggs over an average of 5,995 birds, not over 2 x 5,995
        self.assertEqual(E.average_birds(self.flock, self.w["shed_a"], D), Decimal("5995"))
        self.assertEqual(E.hen_day_pct(self.flock, D), Decimal("74.2"))
        self.assertEqual(E.egg_counts(E._collections(self.flock, day=D))["total"], 4450)

    def test_hen_day_is_none_without_birds(self):
        self.assertIsNone(E.hen_day_pct(self.flock, date(2026, 3, 1)))

    def test_cancelled_and_draft_collections_do_not_count(self):
        post(collect(self.w, good=1000), self.admin)
        collect(self.w, rnd="evening", good=500)                                           # a draft
        cancelled = post(collect(self.w, day=D + timedelta(days=1), good=300), self.admin)
        workflow.transition(cancelled, "cancel", self.admin, reason="Mistake")
        self.assertEqual(E.egg_counts(E._collections(self.flock))["total"], 1000)

    def test_hen_housed_cumulative_and_recent_rate(self):
        for i in range(3):
            post(collect(self.w, day=D + timedelta(days=i), good=3000), self.admin)
        h = E.hen_housed(self.flock, D + timedelta(days=2))
        self.assertEqual((h["eggs"], h["housed"], h["per_hen"]), (9000, 6000, Decimal("1.50")))
        self.assertEqual(h["pct"], Decimal("50.0"))                                        # 9,000 / (6,000 x 3) x 100

    def test_eggs_laid_before_go_live_count_toward_eggs_per_hen_housed(self):
        post(collect(self.w, good=3000), self.admin)
        LayerFlock.objects.filter(pk=self.flock.pk).update(opening_eggs_laid=2_400_000)
        flock = LayerFlock.objects.get(pk=self.flock.pk)
        h = E.hen_housed(flock, D)
        self.assertEqual((h["counted"], h["opening"], h["eggs"]), (3000, 2_400_000, 2_403_000))
        self.assertEqual(h["per_hen"], Decimal("400.50"))
        self.assertEqual(h["pct"], Decimal("50.0"))                                        # the recent rate ignores the opening eggs

    def test_opening_eggs_only_belong_to_an_opening_balance_flock(self):
        from layer.forms import LayerFlockForm
        form = LayerFlockForm({"name": "NEW-1", "farm": self.w["farm"].pk, "breed": self.w["breed"].pk,
                               "opening_eggs_laid": 1000}, user=self.admin)
        self.assertFalse(form.is_valid())
        self.assertIn("opening_eggs_laid", form.errors)

    def test_stock_by_grade_reads_the_inventory(self):
        post(collect(self.w, good=800), self.admin)
        post(grade(self.w, 600, {"S": 100, "M": 500}), self.admin)
        data = E.stock_by_grade(self.w["farm"])
        by = dict(zip(data["labels"], data["rows"][0]["cells"]))
        self.assertEqual(by["Ungraded"], Decimal("200"))
        self.assertEqual(sum(v for k, v in by.items() if k != "Ungraded"), Decimal("600"))

    def test_daily_reconciliation_proves_the_population(self):
        post(LayerDailyRecord.objects.create(date=D, flock=self.flock, shed=self.w["shed_a"], mortality=10,
                                             culls=5), self.admin)
        post(collect(self.w, good=3000), self.admin)
        row = E.daily_reconciliation(self.flock, D, D)[0]
        self.assertEqual((row["opening"], row["dead"], row["culled"], row["closing"]), (6000, 10, 5, 5985))
        self.assertEqual(row["opening"] + row["in"] - row["dead"] - row["culled"], row["closing"])
        self.assertEqual((row["eggs"]["total"], row["has_record"], row["check"]), (3000, True, "OK"))

    def test_reconciliation_flags_eggs_with_no_daily_record(self):
        post(collect(self.w, good=1000), self.admin)
        row = E.daily_reconciliation(self.flock, D, D)[0]
        self.assertFalse(row["has_record"])
        self.assertEqual(row["check"], "Check")

    def test_reconciliation_flags_losses_that_no_daily_record_explains(self):
        from django.contrib.contenttypes.models import ContentType
        post(LayerDailyRecord.objects.create(date=D, flock=self.flock, shed=self.w["shed_a"], mortality=2,
                                             culls=0), self.admin)
        LayerBirdLedger.objects.create(                                                     # a stray ledger loss
            date=D, flock=self.flock, shed=self.w["shed_a"], movement_type="mortality", quantity=-7,
            source_content_type=ContentType.objects.get_for_model(LayerDailyRecord), source_object_id=999999)
        self.assertEqual(E.daily_reconciliation(self.flock, D, D)[0]["check"], "Check")
