"""Saving Farmer Rearing Charges on the website: the Birds Shortage amount
follows the rate on screen, and a save with no scheme is refused in words."""
import json
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from broiler import views
from broiler.models import GrowingChargeScheme, GrowingChargeSettlement
from broiler.test_gc_posting_wiring import WiringTestCase

REAL_AUTOFILL = views._gc_settlement_autofill


def ten_birds_short(*args, **kwargs):
    """The real figures, with 10 birds short at a scheme rate of 90."""
    fields = REAL_AUTOFILL(*args, **kwargs)
    fields.update(shortage=Decimal("10"), birds_shortage_rate=Decimal("90"),
                  birds_shortage_amount=Decimal("900"))
    return fields


@patch("broiler.views._gc_settlement_autofill", ten_birds_short)
class WebRearingChargesSaveTests(WiringTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)
        self.scheme = GrowingChargeScheme.objects.create(
            region=self.region, schema_name="S1", is_active=True,
            from_date=date(2026, 1, 1), to_date=date(2026, 12, 31),
            standard_gc_cost=Decimal("7.50"), standard_mortality=Decimal("5"),
            standard_fcr=Decimal("1.55"), standard_avg_weight=Decimal("2.00"),
            chick_cost=Decimal("35"), feed_cost=Decimal("42"),
            std_production_cost=Decimal("86.28"), farmer_admin_cost=Decimal("1"))

    def body(self, **over):
        payload = {"batch": self.batch.id, "scheme": self.scheme.id, "gc_date": "2026-06-01",
                   "birds_shortage_rate": 90}
        payload.update(over)
        return json.dumps(payload)

    def create(self, **over):
        return self.client.post("/create-gc-settlement/", self.body(**over),
                                content_type="application/json")

    def edit(self, settlement, **over):
        response = self.client.put(f"/gc_settlement/{settlement.id}/", self.body(**over),
                                   content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content[:300])
        settlement.refresh_from_db()

    def assertShortage(self, settlement, amount):
        self.assertEqual(settlement.birds_shortage_amount, Decimal(amount))
        self.assertEqual(settlement.total_deduction, Decimal(amount))

    def test_a_changed_rate_is_what_gets_saved(self):
        self.assertEqual(self.create(birds_shortage_rate=50).status_code, 201)
        self.assertShortage(GrowingChargeSettlement.objects.get(), "500.00")

    def test_editing_the_rate_moves_the_amount(self):
        self.create()
        saved = GrowingChargeSettlement.objects.get()
        self.assertShortage(saved, "900.00")
        self.edit(saved, birds_shortage_rate=40)
        self.assertShortage(saved, "400.00")
        self.edit(saved, birds_shortage_rate=40, refresh_derived=True)
        self.assertShortage(saved, "400.00")

    def test_editing_something_else_leaves_a_stored_amount_alone(self):
        self.create()
        saved = GrowingChargeSettlement.objects.get()
        GrowingChargeSettlement.objects.filter(pk=saved.pk).update(birds_shortage_amount=123)
        self.edit(saved, remarks="note only")
        self.assertShortage(saved, "123.00")

    def test_no_scheme_is_refused_in_words(self):
        response = self.create(scheme="")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"], "Select a Scheme Name.")
        self.batch.refresh_from_db()
        self.assertFalse(self.batch.is_closed)
