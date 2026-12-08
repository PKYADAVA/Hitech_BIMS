"""The phone's Chicks Placement list: the web columns, its filters and the papers on a placement."""
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from inventory.models import Item, ItemCategory, StockTransfer, Warehouse
from user.models import GroupTabPermission
from user.services import mobile_access
from user.tests.test_record_reach import ReachTestCase

LIST = "/api/v1/inventory/stock-transfers/"


class PlacementTestCase(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)
        self.farm = self.site["A"]["farm"]
        self.store = Warehouse.objects.create(name="Main Store")
        chicks = ItemCategory.objects.create(name="Chicks Test")
        feed = ItemCategory.objects.create(name="Feed Test")
        stocked = dict(valuation_method="Weighted Average", standard_cost_per_unit=30,
                       usage="Consumed", source="Purchased", type="Raw Material",
                       item_account="Expense")
        self.chick = Item.objects.create(description="Broiler Chicks", category=chicks, **stocked)
        self.feed = Item.objects.create(description="Starter Feed", category=feed, **stocked)
        self.placement = self.transfer(self.chick)

    def transfer(self, item, **extra):
        values = dict(date=self.today, item=item, quantity=Decimal("980"), rate=Decimal("30"),
                      from_location_type="warehouse", from_warehouse=self.store,
                      to_location_type="farm", to_farm=self.farm)
        values.update(extra)
        # bulk_create: no stock is held here, and posting is not what is tested.
        return StockTransfer.objects.bulk_create(
            [StockTransfer(trnum="T%s" % StockTransfer.objects.count(), **values)])[0]

    def rows(self, **params):
        response = self.phone.get(LIST, {"to_location_type": "farm", "item_family": "chicks", **params})
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["data"]


class ListTests(PlacementTestCase):
    def test_a_row_carries_the_web_columns(self):
        [row] = self.rows()
        self.assertEqual(row["from_warehouse_label"], "Main Store")
        self.assertIn("Farm A", row["to_farm_label"])
        self.assertEqual(row["files"], [])
        self.assertIn("source_name", row)

    def test_the_filters_are_answered_by_the_server(self):
        old = self.transfer(self.chick, date=self.today - timedelta(days=40))
        recent = (self.today - timedelta(days=6)).isoformat()
        self.assertEqual([r["id"] for r in self.rows(from_date=recent)], [self.placement.id])
        self.assertEqual({r["id"] for r in self.rows(farm=self.farm.id)}, {old.id, self.placement.id})
        self.assertEqual(len(self.rows(branch=self.farm.branch_id)), 2)
        self.assertEqual(len(self.rows(warehouse=self.store.id)), 2)
        self.assertEqual(self.rows(warehouse=self.store.id + 999), [])

    def test_the_filter_offers_all_three_places(self):
        places = self.phone.get("/api/v1/broiler/chicks-placement-filters").json()["data"]["places"]
        self.assertEqual(sorted(places), ["branch", "farm", "warehouse"])
        self.assertIn({"id": self.farm.id, "name": "Farm A"}, places["farm"])


class FileTests(PlacementTestCase):
    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)

    def url(self, transfer):
        return f"/api/v1/broiler/chicks-placement/{transfer.pk}/attachments"

    def upload(self, transfer):
        return self.phone.post(self.url(transfer), {"files": SimpleUploadedFile(
            "dc.jpg", b"\xff\xd8\xff", content_type="image/jpeg")}, format="multipart")

    def grant(self, *actions):
        GroupTabPermission.objects.filter(
            group=self.role, tab_code__in=["chicks_placement_list", "stock_transfer_list"]).delete()
        GroupTabPermission.objects.create(group=self.role, tab_code="chicks_placement_list",
                                          **{"can_%s" % a: True for a in actions})
        cache.clear()

    def test_a_paper_is_added_with_chicks_placement_rights_alone(self):
        self.grant("view", "add", "upload")
        with self.settings(MEDIA_ROOT=self.media):
            response = self.upload(self.placement)
            self.assertEqual(response.status_code, 201, response.content)
            self.assertEqual(len(self.phone.get(self.url(self.placement)).json()["data"]), 1)

    def test_without_add_it_is_refused(self):
        self.grant("view")
        self.assertEqual(self.upload(self.placement).status_code, 403)

    def test_a_feed_dispatch_is_not_reached_this_way(self):
        self.grant("view", "add", "upload")
        feed = self.transfer(self.feed)
        self.assertEqual(self.phone.get(self.url(feed)).status_code, 404)
        self.assertEqual(self.upload(feed).status_code, 404)

    def test_the_screen_offers_upload_on_mobile_access(self):
        self.assertIn("upload", mobile_access.screen_actions("chicks_placement_list"))
