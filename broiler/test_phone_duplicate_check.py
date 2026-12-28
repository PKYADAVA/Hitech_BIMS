"""The duplicate check as the phone asks it: same rules as the website's Add pages, over the token API.

The rules themselves are pinned in test_duplicate_alert / test_duplicate_numbers. What is pinned here is
that the phone's address answers with those same rules, in the phone's envelope, and that the one rule the
phone feeds differently (a farmer's sale carries no farmer on the phone) finds its twin.
"""
from __future__ import annotations

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from broiler.models import BirdSale, Branch, BroilerBatch, BroilerFarm, Farmer, Region, Supervisor
from inventory.models import Item, ItemCategory, StockTransfer, Warehouse
from sales.models import Customer

URL = "/api/v1/duplicate-check/{}"


class PhoneDuplicateCheckTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        region = Region.objects.create(description="East")
        branch = Branch.objects.create(branch_name="Akbarpur", region=region, prefix="AKB")
        supervisor = Supervisor.objects.create(branch=branch, name="R. Verma")
        self.farmer = Farmer.objects.create(farmer_name="S. Yadav")
        self.farm = BroilerFarm.objects.create(
            branch=branch, supervisor=supervisor, farmer=self.farmer, region=region,
            line="L1", farm_name="Green Valley", farm_capacity=9000)
        self.batch = BroilerBatch.objects.create(
            broiler_farm=self.farm, batch_name="B1", start_date=self.today)
        self.customer = Customer.objects.create(name="Metro Poultry", mobile="9000000001")
        self.sale = BirdSale.objects.create(
            date=self.today, sale_type="customer", customer=self.customer,
            farm=self.farm, batch=self.batch, birds=1250,
            net_weight=Decimal("2625.00"), rate=Decimal("102.00"))
        self.farmer_sale = BirdSale.objects.create(
            date=self.today, sale_type="farmer", farmer=self.farmer,
            farm=self.farm, batch=self.batch, birds=300,
            net_weight=Decimal("640.00"), rate=Decimal("90.00"))
        item = Item.objects.create(
            description="Pre-starter", category=ItemCategory.objects.create(name="Feed"),
            valuation_method="Weighted Average", standard_cost_per_unit=40,
            usage="Produced", source="Purchased", type="Raw Material", item_account="Expense")
        self.item = item
        self.warehouse = Warehouse.objects.create(name="Main Store")
        self.transfer = StockTransfer.objects.create(
            date=self.today, item=item, quantity=Decimal("50"),
            from_location_type="warehouse", from_warehouse=self.warehouse,
            to_location_type="farm", to_farm=self.farm)
        self.user = get_user_model().objects.create_user("phoneuser", "p@x.com", "Str0ngPass!")
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)

    def ask(self, key, **params):
        response = self.phone.get(URL.format(key), params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["data"]["matches"]

    def test_the_same_lifting_is_flagged_in_the_phones_shape(self):
        matches = self.ask("bird_sale", date=self.today.isoformat(), farm=self.farm.id,
                           customer=self.customer.id, net_weight="2625")
        self.assertEqual([m["id"] for m in matches], [self.sale.id])
        self.assertEqual(set(matches[0]), {"id", "date", "text", "number"})  # no web address leaks out
        self.assertFalse(matches[0]["number"])
        self.assertIn(self.sale.sale_no, matches[0]["text"])

    def test_a_farmers_sale_is_found_from_the_farm_alone(self):
        """The phone does not send a farmer: the server reads it off the farm, as the save does."""
        matches = self.ask("bird_sale", date=self.today.isoformat(), farm=self.farm.id,
                           sale_type="farmer", net_weight="640")
        self.assertEqual([m["id"] for m in matches], [self.farmer_sale.id])

    def test_a_farm_alone_without_saying_farmer_asks_nothing(self):
        self.assertEqual(self.ask("bird_sale", date=self.today.isoformat(), farm=self.farm.id,
                                  net_weight="640"), [])

    def test_a_stock_transfer_is_found_the_way_the_phone_describes_its_places(self):
        matches = self.ask("stock_transfer", date=self.today.isoformat(), item=self.item.id,
                           quantity="50", from_warehouse=self.warehouse.id, to_farm=self.farm.id)
        self.assertEqual([m["id"] for m in matches], [self.transfer.id])

    def test_the_record_being_edited_is_not_its_own_twin(self):
        matches = self.ask("stock_transfer", date=self.today.isoformat(), item=self.item.id,
                           quantity="50", to_farm=self.farm.id, exclude=self.transfer.id)
        self.assertEqual(matches, [])

    def test_a_used_number_is_marked_as_a_number(self):
        BirdSale.objects.filter(pk=self.sale.pk).update(doc_no="LIFT-77")
        matches = self.ask("bird_sale", customer=self.customer.id, doc_no="LIFT-77")
        self.assertEqual([m["id"] for m in matches], [self.sale.id])
        self.assertTrue(matches[0]["number"])

    def test_an_unknown_entry_type_is_refused_and_a_signed_out_phone_is_turned_away(self):
        self.assertEqual(self.phone.get(URL.format("no_such_thing")).status_code, 404)
        self.assertIn(APIClient().get(URL.format("bird_sale")).status_code, (401, 403))

    def test_every_rule_answers_on_the_phone_address(self):
        from Hitech_BIMS.duplicate_check import RULES

        for key in RULES:
            with self.subTest(key=key):
                self.assertEqual(self.phone.get(URL.format(key), {"date": self.today.isoformat()}).status_code, 200)
