"""The duplicate-entry alert the Add pages ask.

What is pinned here is what makes two entries "the same": a rule that is too
loose cries wolf on every busy day and gets ignored, and one that is too
tight misses the double entry it exists to catch.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from broiler.models import (BirdSale, Branch, BroilerBatch, BroilerFarm,
                            Farmer, Region, Supervisor)
from inventory.models import Item, ItemCategory, StockTransfer, Warehouse
from sales.models import Customer

URL = "/duplicate-check/{}/"


class DuplicateAlertTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        region = Region.objects.create(description="East")
        branch = Branch.objects.create(branch_name="Akbarpur", region=region, prefix="AKB")
        supervisor = Supervisor.objects.create(branch=branch, name="R. Verma")
        farmer = Farmer.objects.create(farmer_name="S. Yadav")
        self.farm = BroilerFarm.objects.create(
            branch=branch, supervisor=supervisor, farmer=farmer, region=region,
            line="L1", farm_name="Green Valley", farm_capacity=9000)
        self.other_farm = BroilerFarm.objects.create(
            branch=branch, supervisor=supervisor, farmer=farmer, region=region,
            line="L1", farm_name="Blue Valley", farm_capacity=9000)
        self.batch = BroilerBatch.objects.create(
            broiler_farm=self.farm, batch_name="B1", start_date=self.today)
        self.customer = Customer.objects.create(name="Metro Poultry", mobile="9000000001")
        self.other_customer = Customer.objects.create(name="City Birds", mobile="9000000002")
        self.item = Item.objects.create(
            description="Pre-starter", category=ItemCategory.objects.create(name="Feed"),
            valuation_method="Weighted Average", standard_cost_per_unit=40,
            usage="Produced", source="Purchased", type="Raw Material", item_account="Expense")
        self.warehouse = Warehouse.objects.create(name="Main Store")
        self.sale = BirdSale.objects.create(
            date=self.today, sale_type="customer", customer=self.customer,
            farm=self.farm, batch=self.batch, birds=1250,
            net_weight=Decimal("2625.00"), rate=Decimal("102.00"))
        self.transfer = StockTransfer.objects.create(
            date=self.today, item=self.item, quantity=Decimal("50"),
            from_location_type="warehouse", from_warehouse=self.warehouse,
            to_location_type="farm", to_farm=self.farm)
        user = get_user_model().objects.create_superuser("dup", "d@x.com", "Str0ngPass!")
        self.client.force_login(user)

    def ask(self, key, **params):
        response = self.client.get(URL.format(key), params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["matches"]

    # -- bird sale ----------------------------------------------------------

    def sale_params(self, **over):
        p = dict(date=self.today.isoformat(), farm=self.farm.id,
                 customer=self.customer.id, net_weight="2625")
        p.update(over)
        return p

    def test_the_same_lifting_is_flagged(self):
        matches = self.ask("bird_sale", **self.sale_params())
        self.assertEqual([m["id"] for m in matches], [self.sale.id])
        self.assertIn(self.sale.sale_no, matches[0]["text"])

    def test_a_different_weight_party_farm_or_day_is_not(self):
        for over in ({"net_weight": "2600"}, {"customer": self.other_customer.id},
                     {"farm": self.other_farm.id},
                     {"date": (self.today - timedelta(days=1)).isoformat()}):
            self.assertEqual(self.ask("bird_sale", **self.sale_params(**over)), [], over)

    def test_a_half_filled_row_asks_nothing(self):
        # No weight and no bird count yet: every lifting on the farm would match.
        self.assertEqual(self.ask("bird_sale", **self.sale_params(net_weight="")), [])
        self.assertEqual(self.ask("bird_sale", date=self.today.isoformat()), [])

    def test_bird_count_stands_in_until_a_weight_is_typed(self):
        p = self.sale_params(net_weight="")
        self.assertEqual(self.ask("bird_sale", **p, birds=1250)[0]["id"], self.sale.id)
        self.assertEqual(self.ask("bird_sale", **p, birds=900), [])

    def test_the_record_being_edited_is_not_its_own_twin(self):
        self.assertEqual(self.ask("bird_sale", **self.sale_params(), exclude=self.sale.id), [])

    # -- stock transfer -----------------------------------------------------

    def transfer_params(self, **over):
        p = dict(date=self.today.isoformat(), item=self.item.id, quantity="50",
                 from_warehouse=self.warehouse.id, to_farm=self.farm.id)
        p.update(over)
        return p

    def test_the_same_transfer_is_flagged(self):
        matches = self.ask("stock_transfer", **self.transfer_params())
        self.assertEqual([m["id"] for m in matches], [self.transfer.id])

    def test_another_destination_or_quantity_is_not(self):
        self.assertEqual(self.ask("stock_transfer",
                                  **self.transfer_params(to_farm=self.other_farm.id)), [])
        self.assertEqual(self.ask("stock_transfer", **self.transfer_params(quantity="51")), [])

    def test_a_transfer_with_no_route_chosen_asks_nothing(self):
        p = self.transfer_params()
        del p["from_warehouse"], p["to_farm"]
        self.assertEqual(self.ask("stock_transfer", **p), [])

    # -- the endpoint -------------------------------------------------------

    def test_an_unknown_screen_is_a_404_and_junk_input_is_harmless(self):
        self.assertEqual(self.client.get(URL.format("nope")).status_code, 404)
        self.assertEqual(self.ask("bird_sale", date="not-a-date", farm="x", customer="y",
                                  net_weight="abc"), [])

    def test_signed_out_users_are_sent_to_log_in(self):
        self.client.logout()
        response = self.client.get(URL.format("bird_sale"), self.sale_params())
        self.assertEqual(response.status_code, 302)

    def test_every_rule_runs_without_error_on_a_complete_query(self):
        # A rule that names a field that does not exist only fails when asked.
        from Hitech_BIMS.duplicate_check import RULES
        d = self.today.isoformat()
        full = dict(date=d, farm=self.farm.id, batch=self.batch.id, item=self.item.id,
                    customer=self.customer.id, quantity="5", net_weight="5", amount="5",
                    reference_no="R1", from_warehouse=self.warehouse.id,
                    to_farm=self.farm.id, warehouse=self.warehouse.id)
        for key in RULES:
            self.ask(key, **full)
