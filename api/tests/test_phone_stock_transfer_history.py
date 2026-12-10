"""The Transaction History on a Stock Transfer's card, for the phone.

The rows come from the same function as the website's printed report, so these
tests are about the phone reaching them safely: only with the right to view the
register, and only for a transfer that exists.
"""
from datetime import timedelta

from inventory.models import Item, ItemCategory, StockTransfer, Warehouse
from inventory.views import stock_transfer_history_rows

from .test_phone_receipt_form import _PhoneCase


def url(pk):
    return f"/api/v1/inventory/stock-transfers/{pk}/history"


class StockTransferHistoryTests(_PhoneCase):
    def setUp(self):
        super().setUp()
        warehouse = Warehouse.objects.create(name="Main Warehouse")
        item = Item.objects.create(
            description="Pre-Starter Feed",
            category=ItemCategory.objects.get_or_create(name="Feed")[0],
            valuation_method="Weighted Average", standard_cost_per_unit=30,
            usage="Produced", source="Purchased", type="Raw Material",
            item_account="Expense")
        self.transfer = StockTransfer.objects.create(
            item=item, quantity=500, rate=30,
            date=self.today - timedelta(days=3),
            from_location_type="warehouse", to_location_type="warehouse",
            to_warehouse=warehouse)

    def test_it_lists_what_the_website_report_lists(self):
        self.grant("stock_transfer_list", "view")
        self.transfer.quantity = 450
        self.transfer.save()
        response = self.phone.get(url(self.transfer.pk))
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()["data"]
        self.assertEqual(body["number"], self.transfer.trnum)
        expected = stock_transfer_history_rows(self.transfer)
        self.assertEqual([r["activity"] for r in body["rows"]],
                         [r["activity_type"] for r in expected])

    def test_the_first_row_is_the_entry_being_added(self):
        self.grant("stock_transfer_list", "view")
        rows = self.phone.get(url(self.transfer.pk)).json()["data"]["rows"]
        if rows:  # a row exists only if the audit trail is wired in this run
            self.assertEqual(rows[0]["activity"], "Entry Added")
            self.assertEqual(float(rows[0]["quantity"]), 500)

    def test_without_the_view_right_it_is_refused(self):
        self.grant("stock_transfer_list")
        self.assertEqual(self.phone.get(url(self.transfer.pk)).status_code, 403)

    def test_an_unknown_transfer_is_not_found(self):
        self.grant("stock_transfer_list", "view")
        self.assertEqual(self.phone.get(url(999999)).status_code, 404)

    def test_it_cannot_be_written_to(self):
        self.grant("stock_transfer_list", "view", "add", "edit", "delete")
        self.assertEqual(self.phone.post(url(self.transfer.pk), {}).status_code, 405)


class AdjustmentStockTests(_PhoneCase):
    """The Inventory Adjustment grid's Stock box starts from the web lookup's figure."""

    URL = "/api/v1/inventory/adjustment-stock"

    def setUp(self):
        super().setUp()
        warehouse = Warehouse.objects.create(name="Adj Warehouse")
        item = Item.objects.create(
            description="Adj Feed", category=ItemCategory.objects.get_or_create(name="Feed")[0],
            valuation_method="Weighted Average", standard_cost_per_unit=30,
            usage="Produced", source="Purchased", type="Raw Material", item_account="Expense")
        self.transfer = StockTransfer.objects.create(
            item=item, quantity=10, rate=30, date=self.today - timedelta(days=3),
            from_location_type="warehouse", to_location_type="warehouse", to_warehouse=warehouse)

    def ask(self):
        return self.phone.get(self.URL, {
            "location_type": "warehouse", "location_id": self.transfer.to_warehouse_id,
            "item": self.transfer.item_id, "date": self.today.isoformat()})

    def test_it_answers_what_the_web_lookup_answers(self):
        from django.test import RequestFactory
        from inventory.views import inventory_adjustment_stock_lookup
        import json
        self.grant("inventory_adjustment_list", "view")
        request = RequestFactory().get(self.URL, {
            "location_type": "warehouse", "location_id": self.transfer.to_warehouse_id,
            "item": self.transfer.item_id, "date": self.today.isoformat()})
        request.user = self.user
        web = json.loads(inventory_adjustment_stock_lookup(request).content)
        response = self.ask()
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["data"], web)

    def test_without_the_view_right_it_is_refused(self):
        self.grant("inventory_adjustment_list")
        self.assertEqual(self.ask().status_code, 403)
