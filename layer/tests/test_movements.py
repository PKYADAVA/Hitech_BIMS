"""Bird transfers, egg transfers and stock verification."""
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from inventory.models import Warehouse, warehouse_item_stock
from layer import workflow
from layer.models import (LayerBirdLedger, LayerBirdSale, LayerBirdTransfer, LayerEggTransfer,
                          LayerEggTransferLine, LayerFarm, LayerShed, LayerStockLink, LayerStockVerification,
                          LayerStockVerificationLine, WorkflowDocument)
from layer.services import eggs as egg_svc
from layer.tests.factories import post, sales_world

DAY = date(2026, 4, 1)


def birds(w, shed):
    return sum(w["flock"].ledger.filter(shed=shed).values_list("quantity", flat=True))


def move(w, qty, frm=None, to=None, day=DAY):
    return LayerBirdTransfer.objects.create(date=day, flock=w["flock"], from_shed=frm or w["shed_a"],
                                            to_shed=to or w["shed_b"], quantity=qty, reason="Moved to layer house")


class BirdTransferTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]

    def test_moving_birds_changes_the_two_sheds_and_not_the_flock(self):
        post(move(self.w, 1000), self.admin)
        self.assertEqual((birds(self.w, self.w["shed_a"]), birds(self.w, self.w["shed_b"])), (5000, 1000))
        self.assertEqual(self.w["flock"].live_birds(), 6000)
        self.assertEqual(self.w["flock"].birds_housed(), 6000)                  # housed counts placements only
        self.assertEqual(LayerBirdLedger.objects.filter(movement_type="transfer").count(), 2)

    def test_the_narration_names_both_sheds(self):
        t = post(move(self.w, 1000), self.admin)
        self.assertIn("Shed A", t.narration)
        self.assertIn("Shed B", t.narration)

    def test_a_shed_cannot_give_more_birds_than_it_holds(self):
        with self.assertRaises(ValidationError):
            post(move(self.w, 6001), self.admin)
        self.assertEqual(birds(self.w, self.w["shed_a"]), 6000)

    def test_the_destination_capacity_is_respected(self):
        LayerShed.objects.filter(pk=self.w["shed_b"].pk).update(capacity=500)
        with self.assertRaises(ValidationError) as ctx:
            post(move(self.w, 1000), self.admin)
        self.assertIn("exceed its capacity", str(ctx.exception))

    def test_the_same_shed_is_refused_and_birds_cannot_come_from_a_farm_the_flock_never_saw(self):
        with self.assertRaises(ValidationError):
            move(self.w, 10, to=self.w["shed_a"]).full_clean()
        other = LayerFarm.objects.create(name="Other Farm", branch=self.w["branch"])
        elsewhere = LayerShed.objects.create(farm=other, name="Far Shed", capacity=1000)
        move(self.w, 10, to=elsewhere).full_clean()                 # to another farm is allowed (test_cross_farm)
        wrong_way = move(self.w, 10, to=self.w["shed_a"])
        wrong_way.from_shed = elsewhere
        with self.assertRaisesMessage(ValidationError, "was not on this shed's farm"):
            wrong_way.full_clean()

    def test_cancelling_moves_the_birds_back_with_reversing_rows(self):
        t = post(move(self.w, 1000), self.admin)
        workflow.transition(t, "cancel", self.admin, reason="Wrong shed")
        self.assertEqual((birds(self.w, self.w["shed_a"]), birds(self.w, self.w["shed_b"])), (6000, 0))
        self.assertEqual(LayerBirdLedger.objects.filter(movement_type="transfer").count(), 4)

    def test_cancelling_is_refused_once_the_birds_have_gone_from_the_destination(self):
        t = post(move(self.w, 1000), self.admin)
        post(LayerBirdSale.objects.create(date=DAY, flock=self.w["flock"], shed=self.w["shed_b"],
                                          customer=self.w["customer"], birds=900, rate=Decimal("100")), self.admin)
        with self.assertRaises(ValidationError):
            workflow.transition(t, "cancel", self.admin, reason="Wrong shed")
        self.assertEqual(birds(self.w, self.w["shed_b"]), 100)

    def test_the_daily_reconciliation_shows_the_move_and_the_day_still_checks_out(self):
        post(move(self.w, 1000, day=date(2026, 3, 10)), self.admin)
        rows = egg_svc.daily_reconciliation(self.w["flock"], date(2026, 3, 10), date(2026, 3, 10))
        by_shed = {r["shed"].name: r for r in rows}
        self.assertEqual(by_shed["Shed A"]["in"], -1000)
        self.assertEqual(by_shed["Shed B"]["in"], 1000)
        self.assertEqual(by_shed["Shed B"]["closing"], 1000)

    def test_the_screens_and_a_correction(self):
        self.client.force_login(self.admin)
        for name in ("layer_bird_transfer_list", "layer_bird_transfer_add"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        resp = self.client.post(reverse("layer_bird_transfer_add"), {
            "date": "2026-04-01", "flock": self.w["flock"].pk, "from_shed": self.w["shed_a"].pk,
            "to_shed": self.w["shed_b"].pk, "quantity": 800, "reason": "Moved", "then": "post"})
        t = LayerBirdTransfer.objects.get()
        self.assertEqual((resp.status_code, t.status), (302, WorkflowDocument.POSTED))
        self.assertEqual(self.client.get(reverse("layer_bird_transfer_detail", args=[t.pk])).status_code, 200)
        self.client.post(reverse("layer_bird_transfer_edit", args=[t.pk]), {
            "date": "2026-04-01", "flock": self.w["flock"].pk, "from_shed": self.w["shed_a"].pk,
            "to_shed": self.w["shed_b"].pk, "quantity": 500, "reason": "Moved", "amend_reason": "Miscounted"})
        self.assertEqual((birds(self.w, self.w["shed_a"]), birds(self.w, self.w["shed_b"])), (5500, 500))


class EggTransferTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]
        self.farm2 = LayerFarm.objects.create(name="Receiving Farm", branch=self.w["branch"],
                                              egg_store=Warehouse.objects.create(name="Receiving Egg Store"))
        self.store2 = self.farm2.egg_store

    def _held(self, code, store):
        return warehouse_item_stock(self.w["grades"][code].item_id, store.pk)

    def _transfer(self, qty, ungraded=0, frm=None, to=None):
        t = LayerEggTransfer.objects.create(date=date(2026, 4, 1), from_farm=frm or self.w["farm"],
                                            to_farm=to or self.farm2, ungraded_qty=ungraded)
        for code, n in qty.items():
            LayerEggTransferLine.objects.create(transfer=t, grade=self.w["grades"][code], quantity=n)
        t.save()
        return t

    def test_eggs_leave_one_store_and_arrive_in_the_other(self):
        post(self._transfer({"M": 500, "L": 200}), self.admin)
        self.assertEqual((self._held("M", self.w["egg_store"]), self._held("M", self.store2)),
                         (Decimal("1000"), Decimal("500")))
        self.assertEqual((self._held("L", self.w["egg_store"]), self._held("L", self.store2)),
                         (Decimal("1100"), Decimal("200")))

    def test_value_is_carried_not_created(self):
        t = post(self._transfer({"M": 500}), self.admin)
        out = t.stock_links().get(kind=LayerStockLink.ISSUE)
        into = t.stock_links().get(kind=LayerStockLink.RECEIPT)
        self.assertEqual((out.quantity, out.rate, out.amount), (into.quantity, into.rate, into.amount))

    def test_ungraded_eggs_can_move_too(self):
        from layer.models import LayerStockSettings, LayerEggCollection
        post(LayerEggCollection.objects.create(date=date(2026, 3, 11), flock=self.w["flock"], shed=self.w["shed_a"],
                                               round=self.w["morning"], good=400), self.admin)
        ung = LayerStockSettings.get_solo().ungraded_egg_item_id
        post(self._transfer({}, ungraded=300), self.admin)
        self.assertEqual(warehouse_item_stock(ung, self.store2.pk), Decimal("300"))

    def test_more_eggs_than_the_store_holds_moves_nothing(self):
        with self.assertRaises(ValidationError):
            post(self._transfer({"M": 5000}), self.admin)
        self.assertEqual(self._held("M", self.store2), 0)
        self.assertEqual(self._held("M", self.w["egg_store"]), Decimal("1500"))

    def test_the_same_farm_or_a_farm_without_a_store_is_refused(self):
        with self.assertRaises(ValidationError):
            self._transfer({"M": 5}, to=self.w["farm"]).full_clean()
        bare = LayerFarm.objects.create(name="No Store Farm", branch=self.w["branch"])
        with self.assertRaises(ValidationError) as ctx:
            post(self._transfer({"M": 5}, to=bare), self.admin)
        self.assertIn("no egg store", str(ctx.exception))
        self.assertEqual(self._held("M", self.w["egg_store"]), Decimal("1500"))

    def test_two_farms_sharing_one_egg_store_have_nothing_to_move(self):
        twin = LayerFarm.objects.create(name="Twin Farm", branch=self.w["branch"], egg_store=self.w["egg_store"])
        with self.assertRaises(ValidationError) as ctx:
            post(self._transfer({"M": 5}, to=twin), self.admin)
        self.assertIn("same egg store", str(ctx.exception))
        self.assertEqual(self._held("M", self.w["egg_store"]), Decimal("1500"))

    def test_cancelling_sends_them_back_and_is_refused_once_the_eggs_were_used(self):
        first = post(self._transfer({"M": 500}), self.admin)
        workflow.transition(first, "cancel", self.admin, reason="Wrong farm")
        self.assertEqual((self._held("M", self.w["egg_store"]), self._held("M", self.store2)),
                         (Decimal("1500"), Decimal("0")))
        second = post(self._transfer({"M": 500}), self.admin)
        post(self._transfer({"M": 500}, frm=self.farm2, to=self.w["farm"]), self.admin)   # sent back out
        with self.assertRaises(ValidationError):
            workflow.transition(second, "cancel", self.admin, reason="Too late")

    def test_the_screens(self):
        self.client.force_login(self.admin)
        m = self.w["grades"]["M"]
        resp = self.client.post(reverse("layer_egg_transfer_add"), {
            "date": "2026-04-01", "from_farm": self.w["farm"].pk, "to_farm": self.farm2.pk,
            f"qty_{m.pk}": 250, "ungraded_qty": 0, "then": "post"})
        t = LayerEggTransfer.objects.get()
        self.assertEqual((resp.status_code, t.status, t.total_eggs), (302, WorkflowDocument.POSTED, 250))
        self.assertEqual(self.client.get(reverse("layer_egg_transfer_detail", args=[t.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("layer_egg_transfer_list")).status_code, 200)
        resp = self.client.post(reverse("layer_egg_transfer_add"), {
            "date": "2026-04-01", "from_farm": self.w["farm"].pk, "to_farm": self.farm2.pk, "ungraded_qty": 0})
        self.assertContains(resp, "Enter the eggs to move")


class StockVerificationTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]
        self.farm = self.w["farm"]

    def _count(self, counts, day=date(2026, 4, 1)):
        v = LayerStockVerification.objects.create(date=day, farm=self.farm)
        for item, qty in counts.items():
            LayerStockVerificationLine.objects.create(verification=v, item=item, counted_qty=Decimal(qty))
        return v

    def _egg(self, code):
        return warehouse_item_stock(self.w["grades"][code].item_id, self.w["egg_store"].pk)

    def test_a_shortage_is_written_off_and_a_surplus_written_on(self):
        v = post(self._count({self.w["grades"]["M"].item: 1400, self.w["grades"]["L"].item: 1350}), self.admin)
        self.assertEqual((self._egg("M"), self._egg("L")), (Decimal("1400"), Decimal("1350")))   # books 1500 / 1300
        by_item = {l.item_id: l for l in v.lines.all()}
        m, l = by_item[self.w["grades"]["M"].item_id], by_item[self.w["grades"]["L"].item_id]
        self.assertEqual((m.book_qty, m.difference), (Decimal("1500"), Decimal("-100")))
        self.assertEqual((l.book_qty, l.difference), (Decimal("1300"), Decimal("50")))
        self.assertEqual(sorted(x.kind for x in v.stock_links()), ["issue", "receipt"])

    def test_items_not_counted_are_left_alone(self):
        post(self._count({self.w["grades"]["M"].item: 1400}), self.admin)
        self.assertEqual(self._egg("S"), Decimal("300"))
        self.assertEqual(self._egg("L"), Decimal("1300"))

    def test_a_count_equal_to_the_books_moves_nothing(self):
        v = post(self._count({self.w["grades"]["M"].item: 1500}), self.admin)
        self.assertFalse(v.stock_links().exists())
        self.assertIn("no differences", v.narration)

    def test_a_feed_item_is_counted_against_the_feed_store(self):
        from layer.models import LayerFeedConsumption
        post(LayerFeedConsumption.objects.create(date=date(2026, 3, 10), flock=self.w["flock"],
                                                 shed=self.w["shed_a"], item=self.w["feed"], quantity_kg=100), self.admin)
        before = warehouse_item_stock(self.w["feed"].pk, self.farm.feed_store_id)
        post(self._count({self.w["feed"]: before - 25}), self.admin)
        self.assertEqual(warehouse_item_stock(self.w["feed"].pk, self.farm.feed_store_id), before - 25)

    def test_cancelling_restores_the_books(self):
        v = post(self._count({self.w["grades"]["M"].item: 1400}), self.admin)
        workflow.transition(v, "cancel", self.admin, reason="Recount")
        self.assertEqual(self._egg("M"), Decimal("1500"))

    def test_a_count_with_no_lines_cannot_be_posted(self):
        with self.assertRaises(ValidationError):
            post(LayerStockVerification.objects.create(date=date(2026, 4, 1), farm=self.farm), self.admin)

    def test_a_count_not_yet_posted_shows_no_books_and_a_posted_one_does(self):
        from layer import record_page
        v = self._count({self.w["grades"]["M"].item: 1400})
        table = record_page._counted(v)
        self.assertEqual(table["rows"][0][2:], ["-", "-"])             # not a false zero
        post(v, self.admin)
        table = record_page._counted(LayerStockVerification.objects.get(pk=v.pk))
        self.assertEqual([str(c) for c in table["rows"][0][1:3]], ["1400.000", "1500.000"])

    def test_the_form_offers_a_box_per_egg_item_and_the_farms_feed_items(self):
        self.client.force_login(self.admin)
        from layer.models import LayerFeedConsumption
        post(LayerFeedConsumption.objects.create(date=date(2026, 3, 10), flock=self.w["flock"],
                                                 shed=self.w["shed_a"], item=self.w["feed"], quantity_kg=10), self.admin)
        without = self.client.get(reverse("layer_stock_verification_add")).context["form"]
        withfarm = self.client.get(reverse("layer_stock_verification_add"), {"farm": self.farm.pk}).context["form"]
        self.assertNotIn(f"count_{self.w['feed'].pk}", without.fields)
        self.assertIn(f"count_{self.w['feed'].pk}", withfarm.fields)
        for g in self.w["grades"].values():
            self.assertIn(f"count_{g.item_id}", without.fields)

    def test_the_screens_post_in_one_step_and_reject_an_empty_count(self):
        self.client.force_login(self.admin)
        m = self.w["grades"]["M"]
        resp = self.client.post(reverse("layer_stock_verification_add"), {
            "date": "2026-04-01", "farm": self.farm.pk, f"count_{m.item_id}": "1450", "then": "post"})
        v = LayerStockVerification.objects.get()
        self.assertEqual((resp.status_code, v.status), (302, WorkflowDocument.POSTED))
        self.assertEqual(self._egg("M"), Decimal("1450"))
        self.assertEqual(self.client.get(reverse("layer_stock_verification_detail", args=[v.pk])).status_code, 200)
        resp = self.client.post(reverse("layer_stock_verification_add"), {"date": "2026-04-01", "farm": self.farm.pk})
        self.assertContains(resp, "at least one item")
