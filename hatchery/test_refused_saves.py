"""A save that is refused changes nothing, and a challan line takes both discounts.

The hatchery's saves caught their own errors inside ``transaction.atomic``, so
the database kept whatever had been written before the error: a new header with
no rows, or on an edit the old rows already deleted.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from hatchery.models import (ChangeRequest, DeliveryChallan, DeliveryChallanItem,
                             EggGrading, EggGradingHatchItem, EggPurchase)
from inventory.models import Item, ItemCategory, Warehouse
from purchase.models import Supplier
from sales.models import Customer


class RefusedSaveTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            "refused", "r@x.com", "Str0ngPass!")
        self.client.force_login(self.user)
        self.day = date(2026, 8, 22)
        self.store = Warehouse.objects.create(name="Egg Room")
        self.supplier = Supplier.objects.create(name="Breeder Farm")
        category = ItemCategory.objects.create(name="Hatching Eggs")
        self.eggs, self.grade_a = [Item.objects.create(
            item_code=code, description=code, category=category, standard_cost_per_unit=0)
            for code in ("EGG-1", "EGG-A")]
        self.invoice = EggPurchase.objects.create(
            date=self.day, supplier=self.supplier, warehouse=self.store)

    def grading(self, *rows, **changes):
        return dict({"date": self.day.isoformat(), "storage_location": self.store.id,
                     "supplier": self.supplier.id, "item": self.eggs.id,
                     "purchase_invoice": self.invoice.id, "quantity": "1000",
                     "hatch_items": list(rows) or [
                         {"hatch_item": self.grade_a.id, "quantity": "990"}]}, **changes)

    def bad_grading(self, **changes):
        """The second row names an item that does not exist, after the header
        and the first row have been written."""
        return self.grading({"hatch_item": self.grade_a.id, "quantity": "1"},
                            {"hatch_item": 999999, "quantity": "1"}, **changes)

    def saved(self):
        response = self.client.post(reverse("egg_grading_api_list"), self.grading(),
                                    content_type="application/json")
        self.assertEqual(response.status_code, 201, response.content)
        return EggGrading.objects.get(pk=response.json()["id"])

    def assert_untouched(self, record):
        record.refresh_from_db()
        self.assertEqual(record.quantity, Decimal("1000"))
        self.assertEqual(list(record.hatch_items.values_list("quantity", flat=True)),
                         [Decimal("990")])

    def test_a_refused_new_record_is_not_kept(self):
        response = self.client.post(reverse("egg_grading_api_list"), self.bad_grading(),
                                    content_type="application/json")
        self.assertGreaterEqual(response.status_code, 400)
        self.assertFalse(EggGrading.objects.exists())
        self.assertFalse(EggGradingHatchItem.objects.exists())

    def test_a_refused_edit_keeps_the_record_and_its_rows(self):
        record = self.saved()
        response = self.client.put(
            reverse("egg_grading_api_detail", args=[record.pk]),
            self.bad_grading(quantity="500"), content_type="application/json")
        self.assertGreaterEqual(response.status_code, 400)
        self.assert_untouched(record)

    def test_a_refused_approval_changes_nothing_and_stays_pending(self):
        record = self.saved()
        request = ChangeRequest.objects.create(
            module="egg_grading", object_id=record.pk, action="edit",
            payload=self.bad_grading(quantity="500"), requested_by=self.user)
        response = self.client.post(
            reverse("change_request_api_review", args=[request.pk, "approve"]),
            {}, content_type="application/json")
        self.assertGreaterEqual(response.status_code, 400, response.content)
        self.assert_untouched(record)
        request.refresh_from_db()
        self.assertEqual(request.status, "pending")


class ChallanDiscountTests(TestCase):
    def setUp(self):
        self.challan = DeliveryChallan.objects.create(
            date=date(2026, 8, 22), customer=Customer.objects.create(code="C1", name="Ramesh"),
            warehouse=Warehouse.objects.create(name="Main Store"))
        self.item = Item.objects.create(
            item_code="FD-1", description="Feed", standard_cost_per_unit=0,
            category=ItemCategory.objects.create(name="Feed"))

    def line(self, **extra):
        return DeliveryChallanItem.objects.create(
            challan=self.challan, item=self.item, quantity=Decimal("100"),
            price=Decimal("50"), tax_percent=Decimal("5"), **extra)

    def test_a_rupee_discount_on_the_line_comes_off_before_tax(self):
        row = self.line(discount_percent=Decimal("10"), discount_amount=Decimal("500"))
        row.refresh_from_db()
        self.assertEqual(row.amount, Decimal("4200.00"))          # (5000-500-500) x 1.05
        self.assertEqual(self.challan.total_tax(), Decimal("200"))

    def test_a_per_unit_discount_is_taken_on_every_unit(self):
        row = self.line(discount_amount=Decimal("2"), discount_basis="unit")
        row.refresh_from_db()
        self.assertEqual(row.amount, Decimal("5040.00"))          # (5000-200) x 1.05

    def test_a_discount_larger_than_the_line_gives_nothing_not_a_minus(self):
        self.assertEqual(self.line(discount_amount=Decimal("9000")).amount, 0)
