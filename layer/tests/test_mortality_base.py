"""The overall loss % of the Mortality report: against the birds at the start of the period, allowing for
the birds that arrived during it (the owner's choice, 2026-12-02)."""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from layer.models import LayerBirdTransfer, LayerDailyRecord
from layer.tests.factories import housed_world, post

D = date(2026, 3, 10)


class LossBaseTests(TestCase):
    def setUp(self):
        self.w = housed_world()
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)
        self.w["flock"].hatch_date = date(2026, 3, 1)
        self.w["flock"].save()

    def record(self, day, shed, dead, culls=0):
        return post(LayerDailyRecord.objects.create(date=day, flock=self.w["flock"], shed=shed,
                                                    mortality=dead, culls=culls), self.admin)

    def move(self, day, birds, back=False):
        a, b = self.w["shed_a"], self.w["shed_b"]
        return post(LayerBirdTransfer.objects.create(date=day, flock=self.w["flock"], from_shed=b if back else a,
                                                     to_shed=a if back else b, quantity=birds), self.admin)

    def card(self):
        reply = self.client.get(reverse("layer_mortality_report"))
        self.assertEqual(reply.status_code, 200)
        return dict((label, value) for label, value in reply.context["totals"]), reply

    def test_one_shed_is_measured_against_the_birds_there_at_the_start(self):
        self.record(D, self.w["shed_a"], 8, 2)
        shown, reply = self.card()
        self.assertEqual(shown["Dead + culled % of birds at start"], "0.17%")        # 10 of 6,000
        self.assertContains(reply, "birds at start")

    def test_birds_that_arrive_during_the_period_are_added_to_the_base(self):
        self.record(D, self.w["shed_a"], 8, 2)
        self.move(D + timedelta(days=2), 1000)
        self.record(D + timedelta(days=2), self.w["shed_b"], 5)
        shown, _ = self.card()
        # Shed A began with 6,000; Shed B began with none and 1,000 arrived on its first day: 15 of 7,000
        self.assertEqual(shown["Dead + culled % of birds at start"], "0.21%")

    def test_birds_that_were_already_there_before_the_first_record_count_once(self):
        self.record(D, self.w["shed_a"], 8, 2)
        self.move(D + timedelta(days=1), 1000)
        self.record(D + timedelta(days=2), self.w["shed_b"], 5)
        shown, _ = self.card()
        self.assertEqual(shown["Dead + culled % of birds at start"], "0.21%")        # 15 of 6,000 + 1,000

    def test_a_cancelled_arrival_is_not_counted(self):
        from layer import workflow
        self.record(D, self.w["shed_a"], 8, 2)
        self.move(D + timedelta(days=1), 1000)
        wrong = self.move(D + timedelta(days=2), 500, back=True)                    # 500 arrive in Shed A ...
        self.record(D + timedelta(days=3), self.w["shed_a"], 5)
        shown, _ = self.card()
        self.assertEqual(shown["Dead + culled % of birds at start"], "0.23%")        # 15 of 6,500
        workflow.transition(wrong, "cancel", self.admin, reason="Moved by mistake")  # ... and then do not
        shown, _ = self.card()
        self.assertEqual(shown["Dead + culled % of birds at start"], "0.25%")        # 15 of 6,000

    def test_excel_is_unchanged(self):
        self.record(D, self.w["shed_a"], 8, 2)
        reply = self.client.get(reverse("layer_mortality_report") + "?export=excel")
        self.assertIn("spreadsheetml", reply["Content-Type"])
