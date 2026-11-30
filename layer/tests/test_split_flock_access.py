"""A flock split between two farms, as someone held to one farm sees it, and as a Farm, Shed or Unit filter
shows it. Figures added up shed by shed must cover only the sheds in view: those the user may see, narrowed by
the filters. LAYER_MODULE.md 5b: farm pages, the dashboard, bird population, hen-day and the shed-wise reports
count only the permitted sheds.

2,000 of 6,000 birds move from Shed A (first farm) to Second House (second farm) on 15 March. On the 17th,
1,000 eggs are collected in Shed A and 200 in Second House: hen-day 25% and 10%."""
from django.urls import reverse

from layer.models import LayerDailyRecord, LayerEggCollection
from layer.tests.test_cross_farm import AFTER, BASE, CrossBase


class SplitBase(CrossBase):
    def setUp(self):
        super().setUp()
        self.move(2000)
        for shed, eggs, dead in ((self.shed_a, 1000, 3), (self.house, 200, 7)):
            self.file(self.entry(LayerEggCollection, shed, round=self.w["morning"], good=eggs))
            self.file(self.entry(LayerDailyRecord, shed, mortality=dead, culls=0))
        self.period = {"from": AFTER.isoformat(), "to": AFTER.isoformat(), "flock": self.flock.pk}

    def report(self, name, **query):
        reply = self.client.get(reverse(name), {**self.period, **query})
        self.assertEqual(reply.status_code, 200)
        return reply

    def rows(self, name, **query):
        reply = self.report(name, **query)
        headers = reply.context["headers"]
        return [dict(zip(headers, r)) for r in reply.context["body_rows"]]

    def production(self, **query):
        (row,) = self.rows("layer_egg_production_report", **query)
        return row["Eggs laid"], row["Hen-day"]

    def reconciled_sheds(self, **query):
        return {r["Shed"] for r in self.rows("layer_reconciliation_report", **query)}


class HeldToOneFarmTests(SplitBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.limited("a_only", farms=[self.a]))

    def test_hen_day_is_worked_out_from_their_farms_eggs_and_birds_alone(self):
        eggs, hen_day = self.production()
        # about 4,000 birds in Shed A laid 1,000 eggs
        self.assertEqual((eggs, hen_day[:3]), (1000, "25."))

    def test_the_reconciliation_has_no_row_for_the_other_farms_shed(self):
        self.assertEqual(self.reconciled_sheds(), {"Shed A"})

    def test_the_phones_live_birds_are_their_farms(self):
        figures = {f["label"]: f["value"] for f in self.client.get(f"{BASE}/summary").json()["data"]}
        self.assertEqual(figures["Live Birds"], 4000 - 3)

    def test_the_flock_page_shows_only_their_sheds_shed_by_shed(self):
        reply = self.client.get(reverse("layer_flock_detail", args=[self.flock.pk]))
        self.assertEqual({a["shed"].name for a in reply.context["allocations"]}, {"Shed A"})
        self.assertEqual({row.shed.name for row in reply.context["ledger"]}, {"Shed A"})


class FilteredByPlaceTests(SplitBase):
    def test_with_nothing_chosen_the_whole_flock_is_counted(self):
        eggs, hen_day = self.production()
        self.assertEqual((eggs, hen_day[:3]), (1200, "20."))

    def test_a_farm_filter_narrows_hen_day_with_the_eggs(self):
        self.assertEqual((self.production(farm=self.a.pk)[0], self.production(farm=self.a.pk)[1][:3]),
                         (1000, "25."))
        self.assertEqual((self.production(farm=self.b.pk)[0], self.production(farm=self.b.pk)[1][:3]),
                         (200, "10."))
