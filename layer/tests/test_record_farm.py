"""A record belongs to the farm of the shed where it happened. These tests change the flock's own farm behind
the system's back - what a move would do - and check that nothing already recorded moves with it."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from inventory.models import Warehouse, warehouse_item_stock

from layer import views, workflow
from layer.models import (LayerBirdSale, LayerEggCollection, LayerEggSale, LayerEggSaleLine, LayerFarm,
                          LayerFarmAccess, LayerFeedConsumption, LayerFlock, LayerHealthEvent, LayerShed)
from layer.scoping import scope
from layer.services import costing
from layer.tests.factories import plain_user, post, sales_world

DAY = date(2026, 3, 12)


class MovedAway(TestCase):
    """Entries are made on the first farm; then the flock's farm becomes the second one."""

    def setUp(self):
        w = self.w = sales_world()
        self.admin, self.farm, self.flock, self.shed = w["admin"], w["farm"], w["flock"], w["shed_a"]
        self.client.force_login(self.admin)
        self.other = LayerFarm.objects.create(
            name="Second Farm", branch=w["branch"], feed_store=Warehouse.objects.create(name="Second Feed Store"),
            egg_store=Warehouse.objects.create(name="Second Egg Store"))
        LayerShed.objects.create(farm=self.other, name="Second House", capacity=9000)

    def move_flock(self):
        LayerFlock.objects.filter(pk=self.flock.pk).update(farm=self.other)
        self.flock.refresh_from_db()

    def stock(self, item, farm, kind="feed_store"):
        return warehouse_item_stock(item.pk, getattr(farm, kind).pk)

    def feed(self, kg="20"):
        return post(LayerFeedConsumption.objects.create(date=DAY, flock=self.flock, shed=self.shed,
                                                        item=self.w["feed"], quantity_kg=Decimal(kg)), self.admin)

    def test_correcting_old_feed_still_draws_on_the_old_farms_store(self):
        before = self.stock(self.w["feed"], self.farm)
        record = self.feed("20")
        self.move_flock()
        record = type(record).objects.get(pk=record.pk)
        record.quantity_kg = Decimal("30")
        workflow.amend(record, self.admin, "Wrong weight", record.save)
        self.assertEqual(self.stock(self.w["feed"], self.farm), before - 30)
        self.assertEqual(self.stock(self.w["feed"], self.other), 0)
        self.assertIn(self.farm.feed_store.name, record.build_narration())

    def test_correcting_old_eggs_still_puts_them_in_the_old_farms_store(self):
        # not yet graded: eggs already graded cannot be taken back out, moved flock or not
        collection = post(LayerEggCollection.objects.create(
            date=DAY, flock=self.flock, shed=self.shed, round=self.w["evening"], good=60), self.admin)
        item = self.w["ungraded"]
        before = self.stock(item, self.farm, "egg_store")
        self.move_flock()
        collection = LayerEggCollection.objects.get(pk=collection.pk)
        collection.good += 40
        workflow.amend(collection, self.admin, "Recounted", collection.save)
        self.assertEqual(self.stock(item, self.farm, "egg_store"), before + 40)
        self.assertEqual(self.stock(item, self.other, "egg_store"), 0)

    def sale(self, farm):
        sale = LayerEggSale.objects.create(date=DAY, farm=farm, customer=self.w["customer"])
        LayerEggSaleLine.objects.create(sale=sale, grade=self.w["grades"]["M"], quantity=100, rate=Decimal("5"))
        sale.recalculate()
        sale.save()
        return sale

    def test_the_withdrawal_hold_stays_on_the_farm_where_the_eggs_were_collected(self):
        post(LayerHealthEvent.objects.create(date=date(2026, 3, 11), flock=self.flock, shed=self.shed,
                                             item=self.w["medicine"], kind="medicine", quantity=Decimal("1"),
                                             birds_treated=100, withdrawal_days=5), self.admin)
        sale = self.sale(self.farm)
        self.assertEqual([f for f, _until in sale.held_flocks()], [self.flock])
        self.move_flock()
        self.assertEqual([f for f, _until in sale.held_flocks()], [self.flock])
        with self.assertRaisesMessage(Exception, "withdrawal"):
            post(sale, self.admin)

    def test_egg_revenue_and_unsold_stock_stay_with_the_farm_that_laid_the_eggs(self):
        post(self.sale(self.farm), self.admin)
        before = costing.summary(self.flock)
        self.assertGreater(before["egg_revenue"], 0)
        self.assertGreater(before["stock_value"], 0)
        self.move_flock()
        after = costing.summary(self.flock)
        self.assertEqual((after["egg_revenue"], after["stock_value"]),
                         (before["egg_revenue"], before["stock_value"]))

    def test_a_flock_that_laid_on_two_farms_sharing_a_store_is_not_given_the_store_twice(self):
        whole = costing.summary(self.flock)["stock_value"]
        second = LayerShed.objects.get(farm=self.other)
        LayerFarm.objects.filter(pk=self.other.pk).update(egg_store=self.farm.egg_store)
        row = LayerEggCollection.objects.filter(flock=self.flock, status="posted").get()
        row.pk, row.collection_no, row.shed = None, "", second
        row._state.adding = True
        LayerEggCollection.objects.bulk_create([row])
        self.assertEqual(costing.summary(self.flock)["stock_value"], whole)

    def test_an_entry_is_still_refused_for_a_farm_the_flock_has_not_been_on(self):
        record = LayerFeedConsumption(date=DAY, flock=self.flock, shed=LayerShed.objects.get(farm=self.other),
                                      item=self.w["feed"], quantity_kg=Decimal("1"))
        with self.assertRaisesMessage(Exception, "different farm than the flock was on"):
            record.full_clean()

    def test_old_records_stay_visible_to_the_old_farms_staff_and_not_the_new_farms(self):
        record = self.feed()
        self.move_flock()
        people = {}
        for name, farm in (("old", self.farm), ("new", self.other)):
            group = Group.objects.create(name=f"{name} farm")
            LayerFarmAccess.objects.create(group=group).farms.add(farm)
            people[name] = plain_user(f"{name}_hand", [group])
        for key in ("feed_consumption", "egg_collection", "daily_record"):
            model = views.DOCS[key]["model"]
            self.assertTrue(scope(people["old"], model.objects.all()).exists(), key)
            self.assertFalse(scope(people["new"], model.objects.all()).exists(), key)
        self.assertEqual(record.farm, self.farm)

    def test_a_spent_hen_sale_is_reported_under_the_farm_it_was_sold_from(self):
        post(LayerBirdSale.objects.create(date=DAY, flock=self.flock, shed=self.shed, customer=self.w["customer"],
                                          birds=10, rate=Decimal("90")), self.admin)
        self.move_flock()

        def rows(farm):
            url = reverse("layer_sales_report") + f"?export=json&farm={farm.pk}"
            return [r for r in self.client.get(url).json()["rows"] if r[2] == "Spent hens"]

        self.assertEqual([r[3] for r in rows(self.farm)], [self.farm.name])
        self.assertEqual(rows(self.other), [])
