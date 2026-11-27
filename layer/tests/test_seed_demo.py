"""The demo seeder, and the plain-number inputs that exposed a rounding bug."""
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from layer.models import (LayerBirdLedger, LayerBranch, LayerChickReceipt, LayerFarm, LayerFlock,
                          LayerPlacement, LayerShed)
from layer.services import flock as flock_svc
from layer.tests.factories import make_world, superuser
from purchase.models import Supplier


class PlainNumberInputTests(TestCase):
    """Scripts and the ORM hand over ints and strings, not Decimals."""

    def test_shed_area_from_plain_ints(self):
        shed = LayerShed.objects.create(farm=make_world()["farm"], name="Plain", length_ft=200, width_ft=40)
        self.assertEqual(shed.area_sqft, Decimal("8000.00"))

    def test_receipt_amount_from_a_string_rate(self):
        from layer.tests.factories import make_receipt
        r = make_receipt(make_world(), qty=1000, free=0, dead=0, rate="38.50")
        self.assertEqual(r.amount, Decimal("38500.00"))


class SeedDemoTests(TestCase):
    def setUp(self):
        superuser()
        Supplier.objects.create(name="Some Supplier")

    def _run(self):
        out = StringIO()
        # The test runner forces DEBUG off, which the command (rightly) refuses.
        call_command("seed_layer_demo", force=True, stdout=out)
        return out.getvalue()

    def test_hierarchy_is_branch_then_farm_then_shed(self):
        self._run()
        self.assertEqual(sorted(LayerBranch.objects.values_list("name", flat=True)),
                         ["Akbarpur Layer Unit", "Gorakhpur Layer Unit"])
        farm = LayerFarm.objects.get(name="Sunrise Layer Farm")
        self.assertEqual(farm.branch.name, "Akbarpur Layer Unit")
        self.assertEqual(sorted(farm.sheds.values_list("name", flat=True)),
                         ["Brooder 1", "Grower 1", "Layer House 1", "Layer House 2"])
        second = LayerFarm.objects.get(name="Green Valley Layer Farm")
        self.assertEqual(second.branch.name, "Gorakhpur Layer Unit")
        self.assertEqual(second.sheds.count(), 2)
        self.assertEqual(second.flocks.count(), 0)               # ready for its first flock

    def test_enters_the_documented_hierarchy_and_figures(self):
        self._run()
        main = LayerFlock.objects.get(name="F-2026-01")
        ob = LayerFlock.objects.get(name="F-2025-OB")
        planned = LayerFlock.objects.get(name="F-2026-02")

        # 13,050 placed, less what the Phase 2 daily records then took off the sheds
        from layer.models import LayerDailyRecord
        lost = sum(r.mortality + r.culls for r in LayerDailyRecord.objects.filter(status="posted"))
        self.assertGreater(lost, 0)
        self.assertEqual(main.birds_housed(), 13050)
        self.assertEqual(main.live_birds(), 13050 - lost)
        # 8,000 opening birds, less the 3 that died when 600 of them moved to the second farm
        self.assertEqual((ob.birds_housed(), ob.live_birds()), (8000, 7997))
        self.assertEqual(ob.farm_label(), "Sunrise Layer Farm + Green Valley Layer Farm")
        self.assertEqual((main.status, ob.status, planned.status), ("active", "active", "planned"))
        self.assertEqual(planned.live_birds(), 0)

        # the same number from every direction
        self.assertEqual(sum(a["birds"] for a in flock_svc.flock_allocations(main)), 13050 - lost)
        placements = LayerBirdLedger.objects.filter(flock=main, movement_type="placement")
        self.assertEqual(placements.count(), 5)                                   # 3 placements + cancelled pair

        statuses = sorted(LayerPlacement.objects.values_list("status", flat=True))
        self.assertEqual(statuses, ["cancelled", "draft", "posted", "posted", "posted", "posted", "submitted"])

        receipts = LayerChickReceipt.objects.filter(flock=main)
        self.assertEqual([r.net_birds for r in receipts.order_by("date")], [10050, 5030])
        self.assertEqual(receipts.order_by("date")[0].unplaced_birds(), 0)
        self.assertEqual(receipts.order_by("date")[1].unplaced_birds(), 2030)     # 1,000 draft + 500 submitted not counted

    def test_second_run_changes_nothing(self):
        def counts():
            return (LayerBranch.objects.count(), LayerFarm.objects.count(), LayerShed.objects.count(),
                    LayerFlock.objects.count(), LayerPlacement.objects.count(),
                    LayerBirdLedger.objects.count())
        self._run()
        before = counts()
        self.assertIn("already exists", self._run())
        self.assertEqual(before, counts())

    def test_data_entered_before_the_second_branch_existed_only_gains_that_branch(self):
        self._run()
        farm = LayerFarm.objects.get(name="Green Valley Layer Farm")
        # an install that old has no move to a farm it does not have
        from django.contrib.contenttypes.models import ContentType
        from layer.models import LayerBirdTransfer
        moves = LayerBirdTransfer.objects.filter(to_shed__farm=farm)
        LayerBirdLedger.objects.filter(source_content_type=ContentType.objects.get_for_model(LayerBirdTransfer),
                                       source_object_id__in=list(moves.values_list("pk", flat=True))).delete()
        moves.delete()
        farm.sheds.all().delete()
        farm.delete()
        LayerBranch.objects.filter(name="Gorakhpur Layer Unit").delete()
        flocks = LayerFlock.objects.count()
        self._run()
        self.assertEqual(LayerFlock.objects.count(), flocks)
        self.assertTrue(LayerBranch.objects.filter(name="Gorakhpur Layer Unit").exists())

    @override_settings(DEBUG=False)
    def test_refuses_outside_debug_without_force(self):
        with self.assertRaises(CommandError):
            call_command("seed_layer_demo", stdout=StringIO())
        self.assertFalse(LayerFlock.objects.exists())

    def test_creates_no_shared_master_rows(self):
        """Supplier, warehouse, employee and the broiler branch master are never added to."""
        from broiler.models import Branch
        from hr.models import Employee
        from inventory.models import Warehouse
        models = (Branch, Supplier, Warehouse, Employee)
        before = [m.objects.count() for m in models]
        self._run()
        self.assertEqual(before, [m.objects.count() for m in models])

    def test_nothing_is_left_half_entered_when_it_fails_midway(self):
        Supplier.objects.all().delete()
        with self.assertRaises(CommandError):
            self._run()
        self.assertFalse(LayerFlock.objects.exists())
