"""Stock entry offers open batches, and farms that have one.

A closed batch is settled; stock booked against it is stock nobody is counting.
It was offered all the same, beside the running one. Checked on every screen
that books stock against a batch: Stock Transfer, Medicine Transfer, Inventory
Adjustment, Stock Issued, Stock Received, Chicks Placement and the phone.
"""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from account.models import ChartOfAccount
from broiler.models import (Branch, BroilerBatch, BroilerFarm, Farmer, Region,
                            Supervisor)
from inventory.models import (InventoryAdjustment, Item, ItemCategory,
                              MedicineTransfer, StockIssue, StockIssueItem,
                              StockReceive, StockReceiveItem, Warehouse)

LOOKUPS = ("stock_transfer_farm_batches", "medicine_transfer_farm_batches",
           "inventory_adjustment_farm_batches", "stock_issue_farm_batches",
           "stock_receive_farm_batches")
ADD_FORMS = ("stock_transfer_add", "medicine_transfer_add", "inventory_adjustment_add",
             "stock_issue_add", "stock_receive_add", "chicks_placement_add")


class OpenBatchTestCase(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        region = Region.objects.create(description="East")
        branch = Branch.objects.create(branch_name="Akbarpur", region=region, prefix="AKB")
        supervisor = Supervisor.objects.create(branch=branch, name="R. Verma")
        farmer = Farmer.objects.create(farmer_name="S. Yadav")
        self.running, self.finished, self.empty = [
            BroilerFarm.objects.create(
                branch=branch, supervisor=supervisor, farmer=farmer, region=region,
                line="L1", farm_name=name, farm_capacity=5000)
            for name in ("Running Farm", "Finished Farm", "Empty Farm")]
        self.open = self.batch(self.running, "OPEN-1")
        self.ended = self.batch(self.running, "ENDED-1", end_date=self.today)
        # Closed by settlement, with no end date written.
        self.settled = self.batch(self.running, "SETTLED-1", is_closed=True)
        self.done = self.batch(self.finished, "DONE-1", end_date=self.today, is_closed=True)
        self.client.force_login(User.objects.create_superuser("boss", "b@test.local", "pw"))

    def batch(self, farm, name, **extra):
        return BroilerBatch.objects.create(
            broiler_farm=farm, batch_name=name,
            start_date=self.today - timedelta(days=40), **extra)

    def batches(self, url_name, **params):
        response = self.client.get(reverse(url_name),
                                   {"farm": self.running.id, **params})
        return {b["batch_name"]: b["is_active"] for b in response.json()}

    def farms_offered(self, url_name, query=""):
        response = self.client.get(reverse(url_name) + query)
        self.assertEqual(response.status_code, 200)
        return [f.farm_name for f in response.context["farms"]]


class BatchLookupTests(OpenBatchTestCase):
    def test_entry_is_offered_open_batches_only(self):
        for name in LOOKUPS:
            with self.subTest(lookup=name):
                self.assertEqual(self.batches(name), {"OPEN-1": True})

    def test_a_saved_record_keeps_its_closed_batch(self):
        for name in LOOKUPS:
            with self.subTest(lookup=name):
                self.assertEqual(self.batches(name, keep=self.ended.id),
                                 {"OPEN-1": True, "ENDED-1": False})

    def test_several_saved_batches_can_be_kept(self):
        kept = "%d,%d" % (self.ended.id, self.settled.id)
        self.assertEqual(self.batches(LOOKUPS[0], keep=kept),
                         {"OPEN-1": True, "ENDED-1": False, "SETTLED-1": False})

    def test_a_kept_batch_must_belong_to_the_farm(self):
        self.assertEqual(self.batches(LOOKUPS[0], keep=self.done.id), {"OPEN-1": True})

    def test_junk_answers_empty_or_is_ignored(self):
        self.assertEqual(self.batches(LOOKUPS[0], keep="x,;"), {"OPEN-1": True})
        response = self.client.get(reverse(LOOKUPS[0]), {"farm": "abc"})
        self.assertEqual(response.json(), [])

    def test_the_phone_gets_the_same_list(self):
        for params in ({}, {"keep": self.ended.id}):
            with self.subTest(params=params):
                query = {"farm": self.running.id, **params}
                phone = self.client.get("/api/v1/inventory/farm-batches", query)
                web = self.client.get(reverse(LOOKUPS[0]), query)
                if phone.status_code in (401, 403):
                    from rest_framework_simplejwt.tokens import RefreshToken

                    token = RefreshToken.for_user(User.objects.get()).access_token
                    phone = self.client.get("/api/v1/inventory/farm-batches", query,
                                            HTTP_AUTHORIZATION="Bearer %s" % token)
                self.assertEqual(phone.json()["data"], web.json())


class FarmListTests(OpenBatchTestCase):
    def test_add_forms_list_farms_with_a_running_batch(self):
        for name in ADD_FORMS:
            with self.subTest(page=name):
                self.assertEqual(self.farms_offered(name), ["Running Farm"])

    def test_registers_filter_every_farm_but_mark_closed_ones_for_editing(self):
        html = self.client.get(reverse("stock_transfer_list")).content.decode()
        for farm in (self.running, self.finished, self.empty):
            self.assertIn('value="farm:%d"' % farm.id, html)
        for farm in (self.finished, self.empty):
            self.assertIn('value="farm:%d" data-closed="1"' % farm.id, html)
        self.assertNotIn('value="farm:%d" data-closed="1"' % self.running.id, html)

    def test_the_chicks_placement_register_marks_them_in_its_edit_dialog(self):
        html = self.client.get(reverse("chicks_placement_list")).content.decode()
        dialog = html[html.index('id="edit-farm"'):]
        dialog = dialog[:dialog.index("</select>")]
        for farm in (self.finished, self.empty):
            self.assertIn('value="%d" data-closed="1"' % farm.id, dialog)
        self.assertIn('value="%d">' % self.running.id, dialog)


class ChicksPlacementBatchChoiceTests(OpenBatchTestCase):
    def test_the_form_does_not_pick_between_two_open_batches(self):
        """Every open batch used to be marked selected, which leaves the browser
        on the last one listed -- the oldest -- without asking."""
        html = self.client.get(reverse("chicks_placement_add")).content.decode()
        self.assertNotIn("b.is_active ? 'selected'", html)
        self.assertIn("batches.length === 1 ? String(batches[0].id) : ''", html)
        self.assertIn("Select the Batch on row", html)


class EditingAnOldRecordTests(OpenBatchTestCase):
    """The four inventory screens edit on their add form, opened with ?id=."""

    def setUp(self):
        super().setUp()
        self.account = ChartOfAccount.objects.create(
            code="5001", description="Feed Expense", type="Expense")
        self.item = Item.objects.create(
            description="Tonic", category=ItemCategory.objects.create(name="Medicine"),
            valuation_method="Weighted Average", standard_cost_per_unit=40,
            usage="Consumed", source="Purchased", type="Raw Material",
            item_account="Expense")
        self.store = Warehouse.objects.create(name="Main Store")

    def check(self, url_name, record):
        offered = self.farms_offered(url_name, "?id=%d" % record.id)
        self.assertEqual(offered, ["Finished Farm", "Running Farm"])
        # An id that is nonsense or unknown adds nothing.
        for query in ("?id=abc", "?id=999999"):
            self.assertEqual(self.farms_offered(url_name, query), ["Running Farm"])

    def test_medicine_transfer_keeps_its_farm(self):
        record = MedicineTransfer.objects.create(
            date=self.today, from_location_type="farm", from_farm=self.finished,
            from_batch=self.done, to_location_type="warehouse", to_warehouse=self.store)
        self.check("medicine_transfer_add", record)

    def test_inventory_adjustment_keeps_its_farm(self):
        record = InventoryAdjustment.objects.create(
            date=self.today, location_type="farm", farm=self.finished,
            batch=self.done, chart_of_account=self.account)
        self.check("inventory_adjustment_add", record)

    def test_stock_issued_keeps_its_lines_farm(self):
        record = StockIssue.objects.create(date=self.today, chart_of_account=self.account)
        StockIssueItem.objects.create(issue=record, item=self.item, quantity=1,
                                      location_type="farm", farm=self.finished,
                                      batch=self.done)
        self.check("stock_issue_add", record)

    def test_stock_received_keeps_its_lines_farm(self):
        record = StockReceive.objects.create(date=self.today, chart_of_account=self.account)
        StockReceiveItem.objects.create(receive=record, item=self.item, quantity=1,
                                        location_type="farm", farm=self.finished,
                                        batch=self.done)
        self.check("stock_receive_add", record)

    def test_each_screen_that_edits_asks_for_the_saved_batch(self):
        """Four edit on their add form. Stock Transfer and Chicks Placement
        edit in a dialog on their register; their add forms only create."""
        for name, asks in (("medicine_transfer_add", "&keep="),
                           ("inventory_adjustment_add", "&keep="),
                           ("stock_issue_add", "&keep="),
                           ("stock_receive_add", "&keep="),
                           ("stock_transfer_list", "keep: keep"),
                           ("chicks_placement_list", "&keep=")):
            with self.subTest(page=name):
                self.assertIn(asks, self.client.get(reverse(name)).content.decode())
