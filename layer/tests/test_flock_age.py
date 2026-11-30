"""A flock with no hatch date counts its age from its first placement - the first that still stands.

The bird ledger is append-only: cancelling or correcting a placement leaves the old line and adds its opposite.
"""
from datetime import date

from django.test import TestCase

from layer import workflow
from layer.models import LayerFlock, LayerVaccinationSchedule
from layer.services.rearing import vaccinations_due
from layer.tests.factories import make_placement, make_receipt, make_world, post, superuser


class AgeFromPlacementTests(TestCase):
    def setUp(self):
        self.admin = superuser()
        self.w = make_world()
        self.receipt = post(make_receipt(self.w), self.admin)

    def place(self, day, birds=1000, shed="shed_a"):
        return post(make_placement(self.w, self.receipt, self.w[shed], birds, on=day), self.admin)

    def base(self):
        return LayerFlock.objects.get(pk=self.w["flock"].pk).age_base_date()

    def move_to(self, placement, day):
        placement.date = day
        workflow.amend(placement, self.admin, "Wrong date", placement.save)

    def test_the_first_of_several_placements_counts(self):
        self.place(date(2026, 3, 5), shed="shed_b")
        self.place(date(2026, 3, 2))
        self.assertEqual(self.base(), date(2026, 3, 2))

    def test_a_placement_corrected_to_a_later_date_moves_the_age_with_it(self):
        made = self.place(date(2026, 3, 2))
        self.move_to(made, date(2026, 3, 6))
        self.assertEqual(self.base(), date(2026, 3, 6))

    def test_a_placement_corrected_to_an_earlier_date_moves_the_age_with_it(self):
        made = self.place(date(2026, 3, 6))
        self.move_to(made, date(2026, 3, 2))
        self.assertEqual(self.base(), date(2026, 3, 2))

    def test_a_cancelled_placement_no_longer_counts(self):
        first = self.place(date(2026, 3, 2))
        self.place(date(2026, 3, 6), shed="shed_b")
        workflow.transition(first, "cancel", self.admin, reason="Entered twice")
        self.assertEqual(self.base(), date(2026, 3, 6))

    def test_another_placement_on_the_same_day_still_counts(self):
        first = self.place(date(2026, 3, 2))
        self.place(date(2026, 3, 2), shed="shed_b")
        workflow.transition(first, "cancel", self.admin, reason="Entered twice")
        self.assertEqual(self.base(), date(2026, 3, 2))

    def test_a_deleted_placement_no_longer_counts(self):
        made = self.place(date(2026, 3, 2))
        workflow.remove(made, self.admin, "Never happened")
        self.assertIsNone(self.base())

    def test_vaccinations_before_the_standing_placement_are_not_asked_for(self):
        """A cancelled early placement must not make the flock look housed since then."""
        self.w["flock"].hatch_date = date(2026, 3, 1)
        self.w["flock"].save()
        LayerVaccinationSchedule.objects.create(name="Day 7", age_days=7)
        LayerVaccinationSchedule.objects.create(name="Day 25", age_days=25)
        wrong = self.place(date(2026, 3, 2))
        workflow.transition(wrong, "cancel", self.admin, reason="Wrong date")
        self.place(date(2026, 3, 20))
        flock = LayerFlock.objects.get(pk=self.w["flock"].pk)
        due = [r["schedule"].name for r in vaccinations_due(flock, date(2026, 3, 27))]
        self.assertEqual(due, ["Day 25"])

    def test_the_flocks_own_hatch_date_still_comes_first(self):
        self.w["flock"].hatch_date = date(2026, 3, 1)
        self.w["flock"].save()
        self.place(date(2026, 3, 2))
        self.assertEqual(self.base(), date(2026, 3, 1))
