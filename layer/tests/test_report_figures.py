"""The added report figures, their colours and the words beside them. Every percentage is the report's own
calculation carried over all its rows, and says on the page how it is worked out."""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse

from layer.models import (LayerDailyRecord, LayerEggCollection, LayerEggGrading, LayerEggGradingLine,
                          LayerFlockBudget, LayerVaccinationSchedule)
from layer.services import eggs as egg_svc
from layer.tests.factories import housed_world, make_egg_world, post, sales_world

DAY = date(2026, 3, 10)


class Base(TestCase):
    def open(self, name, **query):
        reply = self.client.get(reverse(name), query)
        self.assertEqual(reply.status_code, 200)
        return reply

    def cards(self, reply):
        return {label: str(value) for label, value in reply.context["totals"]}


class MortalityTests(Base):
    def setUp(self):
        self.one, self.two = housed_world(), housed_world()
        self.client.force_login(self.one["admin"])
        for world, dead, culls in ((self.one, 3, 1), (self.two, 7, 0)):
            post(LayerDailyRecord.objects.create(date=DAY, flock=world["flock"], shed=world["shed_a"],
                                                 mortality=dead, culls=culls), self.one["admin"])

    def test_the_column_says_it_counts_the_culled_too(self):
        """The figure always took dead and culled off the opening birds; the heading said "Dead %"."""
        reply = self.open("layer_mortality_report")
        self.assertIn("Dead + culled %", reply.context["headers"])
        self.assertNotIn("Dead %", reply.context["headers"])
        record = LayerDailyRecord.objects.get(flock=self.one["flock"])
        page = self.client.get(reverse("layer_daily_record_detail", args=[record.pk]))
        self.assertContains(page, "Dead and culled % of opening")

    def test_each_flock_has_its_own_total_when_there_are_several(self):
        shown = self.cards(self.open("layer_mortality_report"))
        self.assertEqual((shown["Dead"], shown["Culled"]), ("10", "1"))
        self.assertEqual(shown[self.one["flock"].name], "3 dead, 1 culled")
        self.assertEqual(shown[self.two["flock"].name], "7 dead, 0 culled")

    def test_one_flock_is_not_said_twice(self):
        shown = self.cards(self.open("layer_mortality_report", flock=self.one["flock"].pk))
        self.assertEqual(sorted(shown), ["Culled", "Dead", "Dead + culled % of birds at start"])   # no flock tiles


class EggFigureTests(Base):
    def setUp(self):
        self.w = sales_world()
        self.client.force_login(self.w["admin"])

    def collect(self, day, shed, good, cracked=0):
        return post(LayerEggCollection.objects.create(date=day, flock=self.w["flock"], shed=shed,
                                                      round=self.w["morning"], good=good, cracked=cracked),
                    self.w["admin"])

    def test_average_hen_day_is_all_the_eggs_over_all_the_bird_days_counted(self):
        reply = self.open("layer_egg_production_report")
        eggs = birds = Decimal("0")
        for c_day in {c.date for c in LayerEggCollection.objects.all()}:
            laid, held = egg_svc.hen_day_parts(self.w["flock"], c_day)
            eggs += laid
            birds += held
        expected = (eggs * 100 / birds).quantize(Decimal("0.1"))
        self.assertEqual(self.cards(reply)["Average hen-day"], f"{expected}%")
        self.assertIn("divided by the birds on those flock-days added together", reply.context["method"])

    def test_one_day_alone_gives_that_days_own_hen_day(self):
        days = sorted({c.date for c in LayerEggCollection.objects.all()})
        reply = self.open("layer_egg_production_report", **{"from": days[0].isoformat(), "to": days[0].isoformat()})
        at = reply.context["headers"].index("Hen-day")
        (row,) = reply.context["body_rows"]
        self.assertEqual(self.cards(reply)["Average hen-day"], row[at])

    def test_wastage_is_a_share_of_every_egg_laid_not_only_of_collections_with_waste(self):
        later = max(c.date for c in LayerEggCollection.objects.all()) + timedelta(days=1)
        self.collect(later, self.w["shed_a"], good=90, cracked=10)
        self.collect(later + timedelta(days=1), self.w["shed_a"], good=900)
        reply = self.open("layer_egg_wastage_report", **{"from": later.isoformat()})
        self.assertEqual(len(reply.context["body_rows"]), 1)               # only the one with waste is listed
        self.assertEqual(self.cards(reply)["Of all eggs laid"], "1.00%")   # 10 of 1,000

    def test_the_grade_mix_adds_to_the_graded_eggs_and_waste_is_a_share_of_the_eggs_used(self):
        grading = LayerEggGrading.objects.create(date=date(2026, 4, 2), farm=self.w["farm"], ungraded_used=200,
                                                 wastage=2)
        for code, n in (("M", 150), ("L", 48)):
            LayerEggGradingLine.objects.create(grading=grading, grade=self.w["grades"][code], quantity=n)
        LayerEggGrading.objects.filter(pk=grading.pk).update(status="posted")
        shown = self.cards(self.open("layer_egg_grading_report", **{"from": "2026-04-02", "to": "2026-04-02"}))
        m, large = (f"Grade {self.w['grades'][code].code}" for code in ("M", "L"))
        self.assertEqual((shown["Ungraded used"], shown[m], shown[large], shown["Wasted"]),
                         ("200", "150 (75.8% of graded)", "48 (24.2% of graded)", "2 (1.0% of eggs used)"))


class ColourAndWordTests(Base):
    def test_vaccinations_are_counted_and_coloured_by_how_late_they_are(self):
        w = housed_world()
        self.client.force_login(w["admin"])
        for name, age in (("Old", 1), ("Older", 2)):
            LayerVaccinationSchedule.objects.create(name=name, age_days=age)
        reply = self.open("layer_vaccination_due_report")
        self.assertEqual(self.cards(reply), {"Overdue": "2", "Due": "0", "Upcoming": "0"})
        self.assertContains(reply, '<span class="badge bg-danger">Overdue</span>', count=2)
        self.assertEqual(self.client.get(reverse("layer_vaccination_due_report") + "?export=json").json()["rows"][0][6],
                         "Overdue")                              # exports and the phone keep the plain word

    def test_only_spending_past_the_budget_is_marked_as_a_warning(self):
        w = housed_world()
        self.client.force_login(w["admin"])
        LayerFlockBudget.objects.create(flock=w["flock"], chicks=Decimal("1"), feed=Decimal("999999999"),
                                        eggs=1000, revenue=Decimal("1000"))
        reply = self.open("layer_budget_report", flock=w["flock"].pk)
        words = {}
        for cells in reply.context["styled_rows"]:
            mark = cells[3][1]
            words[cells[0][0]] = (mark["note"], mark["tone"])
        self.assertEqual(words["Chicks"], ("over budget", "text-danger"))
        self.assertEqual(words["Feed"], ("under budget", "text-muted"))
        self.assertEqual(words["Eggs laid"], ("below budget", "text-muted"))    # not yet laid is not a warning
        self.assertEqual(words["Revenue"], ("below budget", "text-muted"))
        self.assertContains(reply, "over budget")
        self.assertContains(reply, "data-order=")                    # the figure still sorts as a number

    def test_the_budget_list_marks_each_flocks_cost(self):
        w = housed_world()
        self.client.force_login(w["admin"])
        LayerFlockBudget.objects.create(flock=w["flock"], chicks=Decimal("1"))
        reply = self.open("layer_budget_report")
        (cells,) = reply.context["styled_rows"]
        self.assertEqual((cells[3][1]["note"], cells[3][1]["tone"]), ("over budget", "text-danger"))

    def test_a_report_with_nothing_to_mark_is_shown_as_before(self):
        w = housed_world()
        self.client.force_login(w["admin"])
        reply = self.open("layer_flock_register_report")
        self.assertTrue(all(mark is None for cells in reply.context["styled_rows"] for _value, mark in cells))
