"""Numbers somebody types by hand -- Doc No, DC No, Bill No -- are checked alone.

A typed number is the one thing on a document that should not repeat, so it
raises the alert even when nothing else about the entry matches. It is only a
repeat inside its natural scope, though: a delivery challan can cover several
items, and two suppliers can both have a bill number 101.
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
from purchase.models import GeneralPurchase, Supplier
from sales.models import Customer, SalesInvoice

URL = "/duplicate-check/{}/"


class TypedNumberTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        region = Region.objects.create(description="East")
        branch = Branch.objects.create(branch_name="Akbarpur", region=region, prefix="AKB")
        supervisor = Supervisor.objects.create(branch=branch, name="R. Verma")
        farmer = Farmer.objects.create(farmer_name="S. Yadav")
        self.farm = BroilerFarm.objects.create(
            branch=branch, supervisor=supervisor, farmer=farmer, region=region,
            line="L1", farm_name="Green Valley", farm_capacity=9000)
        batch = BroilerBatch.objects.create(
            broiler_farm=self.farm, batch_name="B1", start_date=self.today)
        self.customer = Customer.objects.create(name="Metro Poultry", mobile="9000000001")
        self.other = Customer.objects.create(name="City Birds", mobile="9000000002")
        cat = ItemCategory.objects.create(name="Feed")
        mk = lambda d: Item.objects.create(
            description=d, category=cat, valuation_method="Weighted Average",
            standard_cost_per_unit=40, usage="Produced", source="Purchased",
            type="Raw Material", item_account="Expense")
        self.feed, self.other_item = mk("Pre-starter"), mk("Starter")
        self.warehouse = Warehouse.objects.create(name="Main Store")
        self.sale = BirdSale.objects.create(
            date=self.today, sale_type="customer", customer=self.customer, farm=self.farm,
            batch=batch, birds=1250, net_weight=Decimal("2625.00"), rate=Decimal("102"),
            doc_no="DOC-77")
        self.transfer = StockTransfer.objects.create(
            date=self.today, item=self.feed, quantity=Decimal("50"), dc_no="DC-9",
            from_location_type="warehouse", from_warehouse=self.warehouse,
            to_location_type="farm", to_farm=self.farm)
        self.supplier = Supplier.objects.create(name="Agro Feeds")
        self.other_supplier = Supplier.objects.create(name="Bharat Feeds")
        self.purchase = GeneralPurchase.objects.create(
            supplier=self.supplier, date=self.today, bill_no="B-101",
            net_amount=Decimal("5000.00"))
        self.invoice = SalesInvoice.objects.create(
            customer=self.customer, date=self.today, reference_no="PO-5",
            eway_bill_no="EW-1", net_amount=Decimal("9000.00"))
        user = get_user_model().objects.create_superuser("num", "n@x.com", "Str0ngPass!")
        self.client.force_login(user)

    def ask(self, key, **params):
        response = self.client.get(URL.format(key), params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["matches"]

    # -- Doc No on a bird sale ------------------------------------------------

    def test_doc_no_alone_is_flagged_for_the_same_party(self):
        matches = self.ask("bird_sale", customer=self.customer.id, doc_no="doc-77")
        self.assertEqual([m["id"] for m in matches], [self.sale.id])
        self.assertIn("Doc No doc-77 is already used on", matches[0]["text"])
        self.assertTrue(matches[0]["number"])

    def test_doc_no_of_another_party_or_a_blank_one_is_not(self):
        self.assertEqual(self.ask("bird_sale", customer=self.other.id, doc_no="DOC-77"), [])
        self.assertEqual(self.ask("bird_sale", customer=self.customer.id, doc_no=""), [])

    def test_doc_no_is_not_asked_before_a_party_is_chosen(self):
        self.assertEqual(self.ask("bird_sale", doc_no="DOC-77"), [])

    def test_editing_the_sale_does_not_flag_its_own_doc_no(self):
        self.assertEqual(self.ask("bird_sale", customer=self.customer.id, doc_no="DOC-77",
                                  exclude=self.sale.id), [])

    def test_the_rule_and_the_number_do_not_list_one_record_twice(self):
        matches = self.ask("bird_sale", date=self.today.isoformat(), farm=self.farm.id,
                           customer=self.customer.id, net_weight="2625", doc_no="DOC-77")
        self.assertEqual([m["id"] for m in matches], [self.sale.id])

    # -- DC No on a stock transfer ---------------------------------------------

    def test_dc_no_is_a_repeat_only_for_the_same_item(self):
        same = self.ask("stock_transfer", dc_no="dc-9", item=self.feed.id)
        self.assertEqual([m["id"] for m in same], [self.transfer.id])
        # One challan covering a second item is normal, not a duplicate.
        self.assertEqual(self.ask("stock_transfer", dc_no="DC-9", item=self.other_item.id), [])

    def test_a_dc_no_on_its_own_row_still_asks_when_the_route_is_incomplete(self):
        matches = self.ask("stock_transfer", date=self.today.isoformat(), item=self.feed.id,
                           dc_no="DC-9")
        self.assertEqual([m["id"] for m in matches], [self.transfer.id])

    # -- Bill No on a purchase ---------------------------------------------------

    def test_a_bill_no_is_a_repeat_for_the_same_supplier_only(self):
        matches = self.ask("general_purchase", supplier=self.supplier.id, bill_no="b-101")
        self.assertEqual([m["id"] for m in matches], [self.purchase.id])
        self.assertEqual(self.ask("general_purchase", supplier=self.other_supplier.id,
                                  bill_no="B-101"), [])

    def test_same_supplier_day_and_amount_is_flagged_without_any_number(self):
        matches = self.ask("general_purchase", supplier=self.supplier.id,
                           date=self.today.isoformat(), amount="5000")
        self.assertEqual([m["id"] for m in matches], [self.purchase.id])
        self.assertEqual(self.ask("general_purchase", supplier=self.supplier.id,
                                  date=self.today.isoformat(), amount="5001"), [])
        self.assertEqual(self.ask("general_purchase", supplier=self.supplier.id,
                                  date=(self.today - timedelta(days=1)).isoformat(),
                                  amount="5000"), [])

    # -- a sales invoice -----------------------------------------------------------

    def test_e_way_bill_no_is_checked_on_its_own_and_reference_by_customer(self):
        self.assertEqual(len(self.ask("sales_invoice", eway_bill_no="ew-1")), 1)
        self.assertEqual(len(self.ask("sales_invoice", customer=self.customer.id,
                                      reference_no="PO-5")), 1)
        self.assertEqual(self.ask("sales_invoice", customer=self.other.id,
                                  reference_no="PO-5"), [])

    # -- every screen -----------------------------------------------------------------

    def test_every_key_answers_a_complete_and_an_empty_query(self):
        """A rule naming a column that does not exist only fails when asked."""
        from Hitech_BIMS.duplicate_check import RULES
        d = self.today.isoformat()
        full = dict(
            date=d, farm=self.farm.id, supplier=self.supplier.id, customer=self.customer.id,
            employee=1, item=self.feed.id, quantity="5", net_weight="5", amount="5",
            reference_no="R1", doc_no="D1", dc_no="D1", bill_no="B1", eway_bill_no="E1",
            transport_document_no="T1", from_warehouse=self.warehouse.id, to_farm=self.farm.id,
            warehouse=self.warehouse.id, exclude=1)
        for key in RULES:
            self.ask(key, **full)
            self.ask(key)
