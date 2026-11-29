"""What the Daily Entry endpoints must hold to, whatever the screen does.

Daily Entry and Single Batch Daily Entry save through the same urls. A save
takes every row or none, each action needs its own right on either of the two
tabs, and a user limited to some farms cannot reach another farm's entries.
"""
import json
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from broiler.models import (Branch, BroilerBatch, BroilerFarm, DailyEntry,
                            Farmer, Region, Supervisor)
from inventory.models import Item, ItemCategory, StockTransfer, Warehouse
from user.models import GroupAccessProfile, GroupTabPermission

TABS = ("daily_entry_list", "daily_entry_single_list")


class DailyEntryEndpointTestCase(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        region = Region.objects.create(description="East")
        branch = Branch.objects.create(branch_name="Akbarpur", region=region, prefix="AKB")
        self.sup = Supervisor.objects.create(branch=branch, name="R. Verma")
        farmer = Farmer.objects.create(farmer_name="S. Yadav")
        self.farm, self.other_farm = [
            BroilerFarm.objects.create(
                branch=branch, supervisor=self.sup, farmer=farmer, region=region,
                line="L1", farm_name=name, farm_capacity=9000)
            for name in ("Green Valley Farm", "Second Farm")]
        self.batch, self.other_batch = [
            BroilerBatch.objects.create(broiler_farm=farm, batch_name=name,
                                        start_date=self.today - timedelta(days=20))
            for farm, name in ((self.farm, "B-1"), (self.other_farm, "B-2"))]
        warehouse = Warehouse.objects.create(name="Store")
        category = ItemCategory.objects.create(name="Broiler Feed")
        self.feed = Item.objects.create(item_code="ITM-0001", description="Pre-Starter Feed",
                                        category=category, standard_cost_per_unit=0)
        StockTransfer.objects.create(
            date=self.today - timedelta(days=15), item=self.feed, quantity=100,
            from_location_type="warehouse", from_warehouse=warehouse,
            to_location_type="farm", to_farm=self.farm)

    def login(self, *tabs, farms=None, **rights):
        """A user holding ``rights`` on ``tabs``, optionally limited to ``farms``."""
        group = Group.objects.create(name="role-%d" % Group.objects.count())
        profile = GroupAccessProfile.objects.create(group=group)
        if farms is not None:
            profile.all_farms = False
            profile.save()
            profile.farms.set(farms)
        for tab in tabs:
            GroupTabPermission.objects.create(
                group=group, tab_code=tab,
                **{"can_%s" % right: True for right, on in rights.items() if on})
        user = User.objects.create_user("user-%d" % User.objects.count(), password="pw")
        user.groups.add(group)
        self.client.force_login(user)

    def day(self, ago):
        return (self.today - timedelta(days=ago)).isoformat()

    def entry(self, ago=5, farm=None, batch=None, **fields):
        return DailyEntry.objects.create(
            farm=farm or self.farm, batch=batch or self.batch, supervisor=self.sup,
            date=self.today - timedelta(days=ago), **fields)

    # Sent as the pages send them: asking for JSON, so a refusal is a status.
    def send(self, method, url, body=None):
        extra = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
        if body is not None:
            extra.update(data=json.dumps(body), content_type="application/json")
        return getattr(self.client, method)(url, **extra)

    def add(self, rows, farm=None):
        return self.send("post", reverse("daily_entry_api_list"), {
            "supervisor": self.sup.id, "farm": (farm or self.farm).id, "rows": rows})

    def change(self, entry, **body):
        body.setdefault("date", entry.date.isoformat())
        body.setdefault("batch", entry.batch_id)
        return self.send("put", reverse("daily_entry_api", args=[entry.id]), body)

    def remove(self, entry):
        return self.send("delete", reverse("daily_entry_api", args=[entry.id]))

    def remove_batch(self, batch):
        return self.send("delete", "%s?batch=%d" % (reverse("daily_entry_group_delete"), batch.id))


class AllRowsOrNoneTests(DailyEntryEndpointTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(User.objects.create_superuser("boss", "b@test.local", "pw"))

    def row(self, ago, kg):
        return {"date": self.day(ago), "batch": self.batch.id,
                "feed_1": self.feed.id, "feed_1_qty": kg}

    def test_a_refused_row_leaves_nothing_saved(self):
        response = self.add([self.row(5, "60"), self.row(4, "60")])
        self.assertEqual(response.status_code, 400)
        self.assertIn("only 40", response.json()["error"])
        self.assertEqual(DailyEntry.objects.count(), 0)

    def test_a_row_that_cannot_be_read_leaves_nothing_saved(self):
        response = self.add([self.row(5, "10"), self.row(4, "ten")])
        self.assertGreaterEqual(response.status_code, 400)
        self.assertEqual(DailyEntry.objects.count(), 0)

    def test_the_corrected_sheet_saves_once(self):
        self.add([self.row(5, "60"), self.row(4, "60")])
        self.assertEqual(self.add([self.row(5, "60"), self.row(4, "40")]).status_code, 201)
        self.assertEqual(DailyEntry.objects.count(), 2)

    def test_a_refused_edit_changes_nothing(self):
        saved = self.entry(feed_1=self.feed, feed_1_qty=Decimal("50"))
        response = self.change(saved, mortality="3", feed_1=self.feed.id, feed_1_qty="500")
        self.assertEqual(response.status_code, 400)
        saved.refresh_from_db()
        self.assertEqual((saved.feed_1_qty, saved.mortality), (Decimal("50"), 0))


class RightPerActionTests(DailyEntryEndpointTestCase):
    def row(self):
        return [{"date": self.day(4), "batch": self.batch.id}]

    def test_view_alone_cannot_write(self):
        saved = self.entry()
        for tab in TABS:
            with self.subTest(tab=tab):
                self.login(tab, view=True)
                self.assertEqual(self.add(self.row()).status_code, 403)
                self.assertEqual(self.change(saved, mortality="9").status_code, 403)
                self.assertEqual(self.remove(saved).status_code, 403)
                self.assertEqual(self.remove_batch(self.batch).status_code, 403)
                self.assertEqual(self.send("get", reverse("daily_entry_api_list")).status_code, 200)
        saved.refresh_from_db()
        self.assertEqual((DailyEntry.objects.count(), saved.mortality), (1, 0))

    def test_either_tab_alone_does_what_it_is_ticked_for(self):
        for tab in TABS:
            with self.subTest(tab=tab):
                self.login(tab, view=True, add=True, edit=True, delete=True)
                farm_lookup = "%s?farm=%d" % (reverse("daily_entry_farm_lookup"), self.farm.id)
                stock_lookup = "%s?farm=%d&item=%d&date=%s" % (
                    reverse("daily_entry_stock_lookup"), self.farm.id, self.feed.id, self.day(0))
                self.assertEqual(self.send("get", farm_lookup).status_code, 200)
                self.assertEqual(self.send("get", stock_lookup).status_code, 200)
                self.assertEqual(self.send("get", reverse("daily_entry_api_list")).status_code, 200)
                self.assertEqual(self.add(self.row()).status_code, 201)
                saved = DailyEntry.objects.get()
                self.assertEqual(self.change(saved, mortality="2").status_code, 200)
                self.assertEqual(self.remove(saved).status_code, 200)
                self.entry()
                self.assertEqual(self.remove_batch(self.batch).status_code, 200)

    def test_add_does_not_carry_edit_or_delete(self):
        saved = self.entry()
        self.login("daily_entry_list", view=True, add=True)
        self.assertEqual(self.add(self.row()).status_code, 201)
        self.assertEqual(self.change(saved).status_code, 403)
        self.assertEqual(self.remove(saved).status_code, 403)

    def test_an_unrelated_tab_opens_nothing(self):
        saved = self.entry()
        self.login("bird_sale_list", view=True, add=True, edit=True, delete=True)
        for url in (reverse("daily_entry_api_list"),
                    reverse("daily_entry_attachments", args=[saved.id]),
                    "%s?farm=%d" % (reverse("daily_entry_farm_lookup"), self.farm.id)):
            with self.subTest(url=url):
                self.assertEqual(self.send("get", url).status_code, 403)
        self.assertEqual(self.add(self.row()).status_code, 403)


class FarmLimitTests(DailyEntryEndpointTestCase):
    def setUp(self):
        super().setUp()
        self.theirs = self.entry(farm=self.other_farm, batch=self.other_batch)
        self.login(*TABS, farms=[self.farm], view=True, add=True, edit=True, delete=True)

    def test_their_own_farm_still_works(self):
        self.assertEqual(self.add([{"date": self.day(4), "batch": self.batch.id}]).status_code, 201)
        saved = DailyEntry.objects.get(farm=self.farm)
        self.assertEqual(self.change(saved, mortality="1").status_code, 200)
        self.assertEqual(self.remove(saved).status_code, 200)

    def test_another_farm_cannot_be_added_to(self):
        response = self.add([{"date": self.day(4), "batch": self.other_batch.id}],
                            farm=self.other_farm)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(DailyEntry.objects.count(), 1)

    def test_one_outside_row_refuses_the_whole_sheet(self):
        response = self.add([
            {"farm": self.farm.id, "date": self.day(4), "batch": self.batch.id},
            {"farm": self.other_farm.id, "date": self.day(4), "batch": self.other_batch.id}])
        self.assertEqual(response.status_code, 403)
        self.assertEqual(DailyEntry.objects.count(), 1)

    def test_another_farm_s_entry_cannot_be_edited_or_deleted(self):
        self.assertEqual(self.change(self.theirs, mortality="9").status_code, 404)
        self.assertEqual(self.remove(self.theirs).status_code, 404)
        self.assertEqual(self.remove_batch(self.other_batch).status_code, 403)
        self.theirs.refresh_from_db()
        self.assertEqual(self.theirs.mortality, 0)

    def test_an_entry_cannot_be_moved_to_another_farm(self):
        saved = self.entry()
        response = self.change(saved, farm=self.other_farm.id, batch=self.other_batch.id)
        self.assertEqual(response.status_code, 403)
        saved.refresh_from_db()
        self.assertEqual(saved.farm_id, self.farm.id)

    def test_another_farm_cannot_be_looked_up(self):
        for url in (
                "%s?farm=%d" % (reverse("daily_entry_farm_lookup"), self.other_farm.id),
                "%s?farm=%d&item=%d&date=%s" % (reverse("daily_entry_stock_lookup"),
                                                self.other_farm.id, self.feed.id, self.day(0))):
            with self.subTest(url=url):
                self.assertEqual(self.send("get", url).status_code, 403)
        attachments = reverse("daily_entry_attachments", args=[self.theirs.id])
        self.assertEqual(self.send("get", attachments).status_code, 404)
