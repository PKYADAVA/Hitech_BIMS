"""Phase 2 demo data: it must reconcile with the ledger and with inventory, the
same way real postings do. As-of dates are explicit so these tests keep passing
after the demo's 7-day egg withdrawal has run out."""
from datetime import date
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.db.models import Sum
from django.test import TestCase

from account.models import AccountType, ChartOfAccount, CompanyProfile
from inventory.models import Item, ItemCategory, StockIssue, Warehouse, warehouse_item_stock
from layer.models import (LayerBirdLedger, LayerDailyRecord, LayerEggCollection, LayerEggGrading,
                          LayerEggInspection, LayerEggPacking, LayerFeedConsumption, LayerFlock,
                          LayerHealthEvent, LayerProductionStandard, LayerStockLink,
                          LayerVaccinationSchedule, LayerWeightRecord, WorkflowDocument)
from layer.services import eggs as E
from layer.services import rearing
from layer.services.standards import standard_for
from layer.tests.factories import superuser
from purchase.models import Supplier

TODAY = date(2026, 11, 25)


class SeedRearingTests(TestCase):
    def setUp(self):
        superuser()
        Supplier.objects.create(name="Some Supplier")
        atype = AccountType.objects.create(name="Demo", code_range_start=500000, code_range_end=599999, report="PL")
        co = CompanyProfile.get_solo()
        ChartOfAccount.objects.create(company=co, code="510006", description="Feed Purchases", account_type=atype)
        ChartOfAccount.objects.create(company=co, code="640001", description="Vaccination", account_type=atype)
        ChartOfAccount.objects.create(company=co, code="114002", description="Feed", account_type=atype)
        self.store = Warehouse.objects.create(name="Akbarpur Warehouse")
        Warehouse.objects.create(name="Main Warehouse")
        feed_cat, med_cat = ItemCategory.objects.create(name="Feed"), ItemCategory.objects.create(name="Medicine")
        self.feed = Item.objects.create(item_code="F1", description="Starter Feed", category=feed_cat,
                                        valuation_method="Weighted Average", standard_cost_per_unit=42)
        Item.objects.create(item_code="F0", description="Pre-Starter Feed", category=feed_cat,
                            valuation_method="Weighted Average", standard_cost_per_unit=42)
        for code, desc, cost in (("V1", "Lasota Vaccine", 4), ("V2", "Gumboro Vaccine", 5),
                                 ("M1", "Uronex 1 Ltr", 240)):
            Item.objects.create(item_code=code, description=desc, category=med_cat,
                                valuation_method="Weighted Average", standard_cost_per_unit=cost)
        out = StringIO()
        call_command("seed_layer_demo", force=True, stdout=out)
        self.out = out.getvalue()
        self.flock = LayerFlock.objects.get(name="F-2026-01")

    def test_the_exact_feed_item_is_chosen_over_a_look_alike(self):
        mine = LayerFeedConsumption.objects.filter(flock=self.flock)          # the young flock; the laying flock has its own feed
        self.assertTrue(mine.exists())
        self.assertEqual(set(mine.values_list("item", flat=True)), {self.feed.pk})

    def test_live_birds_equal_housed_less_every_posted_loss(self):
        posted = LayerDailyRecord.objects.filter(status=WorkflowDocument.POSTED, flock=self.flock)
        lost = sum(r.mortality + r.culls for r in posted)
        self.assertEqual(posted.count(), 28)
        self.assertEqual(self.flock.live_birds(), 13050 - lost)
        # and the ledger agrees shed by shed
        per_shed = dict(LayerBirdLedger.objects.filter(flock=self.flock).values_list("shed__name")
                        .annotate(t=Sum("quantity")))
        self.assertEqual(sum(per_shed.values()), self.flock.live_birds())

    def test_every_feed_document_has_exactly_one_issue_and_the_totals_match(self):
        feeds = LayerFeedConsumption.objects.filter(status=WorkflowDocument.POSTED, flock=self.flock)
        self.assertEqual(feeds.count(), 28)
        kg = feeds.aggregate(t=Sum("quantity_kg"))["t"]
        links = LayerStockLink.objects.filter(kind="issue", item=self.feed)
        self.assertEqual(links.count(), 28)
        self.assertEqual(links.aggregate(t=Sum("quantity"))["t"], kg)
        self.assertEqual(StockIssue.objects.count(), LayerStockLink.objects.filter(kind="issue").count())

    def test_warehouse_stock_is_what_was_received_less_what_layer_issued(self):
        kg = LayerFeedConsumption.objects.filter(flock=self.flock).aggregate(t=Sum("quantity_kg"))["t"]
        self.assertEqual(warehouse_item_stock(self.feed.pk, self.store.pk), Decimal("14000") - kg)
        self.assertGreaterEqual(warehouse_item_stock(self.feed.pk, self.store.pk), 0)

    def test_the_revised_standard_took_over_from_the_old_one_by_date(self):
        v1, v2 = (LayerProductionStandard.objects.get(breed=self.flock.breed, version=n) for n in (1, 2))
        self.assertEqual((v1.status, v2.status), ("retired", "active"))
        self.assertEqual(standard_for(self.flock.breed, date(2026, 5, 1)), v1)
        self.assertEqual(standard_for(self.flock.breed, TODAY), v2)
        self.assertEqual(v2.lines.count(), 25)
        self.assertEqual(v2.lines.get(age_weeks=10).lighting_hours, Decimal("10.0"))

    def test_the_flock_story_the_screens_are_meant_to_show(self):
        s = rearing.summary(self.flock, TODAY)
        self.assertEqual((s["stage"], s["age_weeks"]), ("Growing", 10))
        self.assertEqual(s["egg_sale_blocked_until"], date(2026, 11, 29))
        statuses = {v["schedule"].name: v["status"] for v in s["vaccinations"]}
        self.assertEqual(statuses["Fowl pox"], "overdue")
        self.assertEqual(statuses["Newcastle (R2B) booster"], "due")
        self.assertEqual(statuses["Avian encephalomyelitis (AE)"], "upcoming")
        self.assertNotIn("Newcastle + IB (Lasota)", statuses)                       # given on day 7
        checks = {c["label"]: c["ok"] for c in s["readiness"]["checks"]}
        self.assertEqual(checks, {"Age": False, "Body weight": True, "Uniformity": True, "Vaccinations": False})
        self.assertFalse(s["readiness"]["ready"])
        self.assertAlmostEqual(float(s["feed_g_per_bird_day"]), 55.8, delta=1.5)

    def test_the_egg_demo_reconciles_with_inventory_end_to_end(self):
        collections = LayerEggCollection.objects.filter(status=WorkflowDocument.POSTED)
        self.assertEqual(collections.count(), 28)
        counts = E.egg_counts(collections)
        gradings = LayerEggGrading.objects.filter(status=WorkflowDocument.POSTED)
        self.assertEqual(gradings.count(), 14)
        used = gradings.aggregate(t=Sum("ungraded_used"))["t"]
        graded = sum(g.graded_total for g in gradings)
        wasted = gradings.aggregate(t=Sum("wastage"))["t"]
        # every egg is accounted for, link by link: collected -> graded or wasted
        self.assertEqual(used, counts["gradeable"])
        self.assertEqual(graded + wasted, used)
        stock = E.stock_by_grade()
        self.assertEqual(stock["totals"]["Ungraded"], 0)
        # ...less what the demo's physical count wrote off (a recorded Stock Verification, not a leak)
        from layer.models import LayerEggGrade, LayerStockVerificationLine
        written_off = sum(l.difference for l in LayerStockVerificationLine.objects.filter(
            verification__status=WorkflowDocument.POSTED, item__in=[g.item for g in LayerEggGrade.objects.all()]))
        self.assertEqual(written_off, -40)
        self.assertEqual(sum(v for k, v in stock["totals"].items() if k != "Ungraded"), graded + written_off)

    def test_the_egg_demo_flock_reconciles_every_day_and_reads_sensibly(self):
        flock = LayerFlock.objects.get(name="F-2025-OB")
        rows = E.daily_reconciliation(flock, date(2026, 11, 11), date(2026, 11, 24))
        self.assertEqual(len(rows), 14)
        self.assertTrue(all(r["check"] == "OK" for r in rows), [r["date"] for r in rows if r["check"] != "OK"])
        self.assertTrue(all(70 < float(r["hen_day"]) < 75 for r in rows))
        self.assertTrue(all(r["opening"] + r["in"] - r["dead"] - r["culled"] == r["closing"] for r in rows))
        h = E.hen_housed(flock, TODAY)
        self.assertEqual(h["opening"], 3_300_000)
        self.assertTrue(400 < h["per_hen"] < 440)                       # near the guide's figure for this age
        lost = sum(r.mortality + r.culls for r in LayerDailyRecord.objects.filter(flock=flock, status="posted"))
        from layer.services import rearing
        self.assertEqual(rearing.mortality_totals(flock)["in_transit"], 3)       # the demo move to the second farm
        self.assertEqual(flock.live_birds(), 8000 - lost - 3)

    def test_the_egg_demo_inspections_and_packing(self):
        inspections = LayerEggInspection.objects.filter(status=WorkflowDocument.POSTED)
        self.assertEqual(sorted(i.passed for i in inspections), [False, True, True])
        packing = LayerEggPacking.objects.filter(status=WorkflowDocument.POSTED)
        self.assertEqual(sorted(p.eggs for p in packing), [750, 1080, 1200])
        # packing material was issued from the egg store for two of the three
        self.assertEqual(LayerStockLink.objects.filter(item__item_code="PK-TRAY", kind="issue").count(), 2)

    def test_weights_and_health_events_are_all_posted(self):
        self.assertEqual(LayerWeightRecord.objects.filter(status="posted").count(), 6)
        self.assertEqual(LayerHealthEvent.objects.filter(status="posted").count(), 9)
        self.assertEqual(LayerVaccinationSchedule.objects.count(), 8)

    def test_the_laying_flock_is_costed_and_its_ledger_reconciles(self):
        from layer.models import LayerFlockExpense
        from layer.services import costing
        laying = LayerFlock.objects.get(name="F-2025-OB")
        feeds = LayerFeedConsumption.objects.filter(flock=laying, status=WorkflowDocument.POSTED)
        self.assertEqual(feeds.count(), 14)
        r = costing.summary(laying)
        self.assertGreater(r["by_kind"]["Feed"], 0)
        self.assertEqual(r["by_kind"]["Other"], sum(
            e.amount for e in LayerFlockExpense.objects.filter(flock=laying, status=WorkflowDocument.POSTED)))
        self.assertEqual(r["cost"], sum(e["amount"] for e in costing.cost_entries(laying)))
        # the layer mash it ate is the stock that was received less what was issued
        mash = Item.objects.get(item_code="LAYER-MASH")
        kg = feeds.aggregate(t=Sum("quantity_kg"))["t"]
        from layer.models import LayerStockVerificationLine
        counted = sum(l.difference for l in LayerStockVerificationLine.objects.filter(
            verification__status=WorkflowDocument.POSTED, item=mash))                # the demo's physical count
        self.assertEqual(counted, Decimal("-25"))
        self.assertEqual(warehouse_item_stock(mash.pk, self.store.pk), Decimal("14000") - kg + counted)
        self.assertEqual(LayerFlockExpense.objects.filter(status=WorkflowDocument.POSTED).count(), 7)

    def test_a_second_run_adds_nothing(self):
        from layer.models import LayerFlockExpense
        counts = lambda: (LayerDailyRecord.objects.count(), LayerFeedConsumption.objects.count(),
                          LayerFlockExpense.objects.count(),
                          StockIssue.objects.count(), LayerHealthEvent.objects.count(),
                          LayerStockLink.objects.count(), LayerVaccinationSchedule.objects.count())
        before = counts()
        out = StringIO()
        call_command("seed_layer_demo", force=True, stdout=out)
        self.assertEqual(before, counts())
        self.assertIn("already exist", out.getvalue())


class SeedWithoutStockMastersTests(TestCase):
    """A database with no feed items, accounts or farm store: the records that need
    no stock still go in, and the stock-moving ones are skipped with a clear note."""

    def test_records_and_weights_are_entered_and_stock_documents_are_not(self):
        superuser()
        Supplier.objects.create(name="Some Supplier")
        out = StringIO()
        call_command("seed_layer_demo", force=True, stdout=out)
        self.assertEqual(LayerDailyRecord.objects.filter(status="posted").count(), 28)
        self.assertEqual(LayerWeightRecord.objects.filter(status="posted").count(), 6)
        self.assertFalse(LayerFeedConsumption.objects.exists())
        self.assertFalse(LayerHealthEvent.objects.exists())
        self.assertFalse(StockIssue.objects.exists())
        self.assertIn("skipped feed and vaccination events", out.getvalue())
        flock = LayerFlock.objects.get(name="F-2026-01")
        lost = sum(r.mortality + r.culls for r in LayerDailyRecord.objects.all())
        self.assertEqual(flock.live_birds(), 13050 - lost)
