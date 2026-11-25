"""Business formulas and bird-age arithmetic."""
from datetime import date
from decimal import Decimal

from django.test import TestCase

from layer.services.flock import closing_birds
from layer.tests.factories import make_receipt, make_world, superuser


class ClosingBirdsTests(TestCase):
    def test_opening_plus_in_minus_out_mortality_culling(self):
        # 20,000 housed; a week with 14 dead, 6 culled, 500 moved in, 300 moved out.
        self.assertEqual(closing_birds(20000, transfers_in=500, transfers_out=300,
                                       mortality=14, culling=6), 20180)

    def test_defaults_leave_opening_unchanged(self):
        self.assertEqual(closing_birds(1234), 1234)


class ReceiptArithmeticTests(TestCase):
    def setUp(self):
        self.w = make_world()

    def test_net_birds_counts_free_and_removes_dead_on_arrival(self):
        r = make_receipt(self.w, qty=10000, free=100, dead=50)
        self.assertEqual(r.net_birds, 10050)

    def test_amount_charges_only_chargeable_birds(self):
        r = make_receipt(self.w, qty=10000, free=100, rate="38.50")
        self.assertEqual(r.amount, Decimal("385000.00"))

    def test_mortality_cannot_exceed_birds_received(self):
        from django.core.exceptions import ValidationError
        r = make_receipt(self.w, qty=100, free=0, dead=0)
        r.initial_mortality = 101
        with self.assertRaises(ValidationError):
            r.full_clean()


class FlockAgeTests(TestCase):
    def setUp(self):
        self.w = make_world()

    def test_age_from_hatch_date(self):
        f = self.w["flock"]
        f.hatch_date = date(2026, 1, 1)
        f.save()
        self.assertEqual(f.age_days(as_of=date(2026, 1, 30)), 29)
        self.assertEqual(f.age_weeks(as_of=date(2026, 1, 30)), 4)

    def test_age_is_none_until_there_is_a_date_to_count_from(self):
        self.assertIsNone(self.w["flock"].age_days())

    def test_age_never_negative_before_hatch(self):
        f = self.w["flock"]
        f.hatch_date = date(2026, 6, 1)
        f.save()
        self.assertEqual(f.age_days(as_of=date(2026, 5, 1)), 0)

    def test_age_falls_back_to_first_placement_date(self):
        from layer import workflow
        from layer.tests.factories import make_placement, post
        admin = superuser()
        r = post(make_receipt(self.w), admin)
        post(make_placement(self.w, r, self.w["shed_a"], 1000, on=date(2026, 3, 2)), admin)
        f = self.w["flock"]
        f.refresh_from_db()
        self.assertIsNone(f.hatch_date)
        self.assertEqual(f.age_days(as_of=date(2026, 3, 16)), 14)
