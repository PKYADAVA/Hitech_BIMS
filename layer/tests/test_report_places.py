"""Unit and Shed filters on the reports.

Two worlds, each with its own unit, farm, sheds and a flock of 6,000 birds in its Shed A. On the cost and
profit reports a place may only choose which flocks are listed: it must never divide a flock's own figures."""
from datetime import date

from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from layer.models import LayerBranchAccess, LayerDailyRecord, LayerFlockBudget
from layer.tests.factories import housed_world, plain_user, post
from layer.tests.test_split_flock_access import SplitBase

DAY = date(2026, 3, 10)
BASE = "/api/v1/layer"
#: report -> the place filters it offers
OFFERS = {
    "layer_flock_register_report": ("unit", "farm"),
    "layer_placement_report": ("unit", "farm", "shed"),
    "layer_population_report": ("unit", "farm", "shed"),
    "layer_mortality_report": ("unit", "farm", "shed"),
    "layer_feed_report": ("unit", "farm", "shed"),
    "layer_weight_report": ("unit", "farm", "shed"),
    "layer_vaccination_due_report": ("unit", "farm"),
    "layer_egg_production_report": ("unit", "farm", "shed"),
    "layer_egg_grading_report": ("unit", "farm"),
    "layer_egg_stock_report": ("unit", "farm"),
    "layer_egg_wastage_report": ("unit", "farm", "shed"),
    "layer_reconciliation_report": ("unit", "shed"),
    "layer_sales_report": ("unit", "farm"),
    "layer_flock_profit_report": ("unit", "farm"),
    "layer_budget_report": ("unit",),
    "layer_customer_outstanding_report": (),
    "layer_flock_cost_ledger_report": (),
    "layer_weekly_cost_report": (),
    "layer_feed_plan_report": (),
}


class TwoUnits(TestCase):
    def setUp(self):
        cache.clear()
        self.one, self.two = housed_world(), housed_world()
        self.admin = self.one["admin"]
        self.client.force_login(self.admin)
        for world, dead in ((self.one, 3), (self.two, 7)):
            post(LayerDailyRecord.objects.create(date=DAY, flock=world["flock"], shed=world["shed_a"],
                                                 mortality=dead, culls=0), self.admin)

    def report(self, name, **query):
        reply = self.client.get(reverse(name), query)
        self.assertEqual(reply.status_code, 200, name)
        return reply

    def column(self, name, heading, **query):
        reply = self.report(name, **query)
        at = reply.context["headers"].index(heading)
        return [row[at] for row in reply.context["body_rows"]]


class OfferedTests(TwoUnits):
    def test_each_report_offers_the_place_filters_that_mean_something_on_it(self):
        self.assertEqual(len(OFFERS), 19)
        for name, wanted in OFFERS.items():
            with self.subTest(report=name):
                html = self.report(name).content.decode()
                for place in ("unit", "farm", "shed"):
                    self.assertEqual(f'id="rf-{place}"' in html, place in wanted, place)
                named = self.client.get(reverse(name), {"export": "json"}).json()["filters"]
                self.assertEqual({p for p in ("unit", "farm", "shed") if p in named}, set(wanted))

    def test_the_phone_is_told_how_to_draw_them(self):
        """The app draws filters from this description, so a new one needs no new app."""
        got = self.client.get(f"{BASE}/reports/layer_mortality_report/").json()["data"]["filters"]
        described = {f["name"]: (f["label"], f["type"], f.get("options_url")) for f in got}
        self.assertEqual(described["unit"], ("Unit", "select", "layer/lookups/units"))
        self.assertEqual(described["shed"], ("Shed", "select", "layer/lookups/sheds"))
        self.assertEqual([f["name"] for f in got][:3], ["unit", "farm", "shed"])

    def test_no_report_fails_whatever_place_is_asked_for(self):
        for name in OFFERS:
            for query in ({"unit": self.one["branch"].pk, "shed": self.two["shed_a"].pk},
                          {"unit": "x", "shed": "-1", "farm": "999999"}):
                with self.subTest(report=name, query=query):
                    self.report(name, flock=self.one["flock"].pk, **query)


class NarrowingTests(TwoUnits):
    def test_a_unit_keeps_to_its_own_farms(self):
        mine = self.one["branch"].pk
        self.assertEqual(self.column("layer_mortality_report", "Dead", unit=mine), [3])
        self.assertEqual(self.column("layer_population_report", "Flock", unit=mine), [self.one["flock"].name])
        self.assertEqual(self.column("layer_placement_report", "Flock", unit=mine), [self.one["flock"].name])
        for name in ("layer_flock_register_report", "layer_flock_profit_report"):
            self.assertEqual(self.column(name, "Flock", unit=mine), [self.one["flock"].name], name)

    def test_a_shed_keeps_to_itself(self):
        self.assertEqual(self.column("layer_mortality_report", "Dead", shed=self.two["shed_a"].pk), [7])
        self.assertEqual(self.column("layer_population_report", "Flock", shed=self.two["shed_a"].pk),
                         [self.two["flock"].name])
        self.assertEqual(self.column("layer_mortality_report", "Dead", shed=self.two["shed_b"].pk), [])

    def test_a_unit_and_a_shed_outside_it_show_nothing(self):
        self.assertEqual(self.column("layer_mortality_report", "Dead", unit=self.one["branch"].pk,
                                     shed=self.two["shed_a"].pk), [])

    def test_the_budget_report_lists_the_units_flocks(self):
        for world in (self.one, self.two):
            LayerFlockBudget.objects.create(flock=world["flock"])
        self.assertEqual(self.column("layer_budget_report", "Flock", unit=self.two["branch"].pk),
                         [self.two["flock"].name])

    def test_the_heading_says_a_place_only_when_one_is_chosen(self):
        self.assertNotIn("Unit:", self.report("layer_mortality_report").context["criteria"])
        shown = self.report("layer_mortality_report", unit=self.one["branch"].pk,
                            shed=self.one["shed_a"].pk).context["criteria"]
        self.assertIn(f"Unit: {self.one['branch'].name}", shown)
        self.assertIn(f"Shed: Shed A ({self.one['farm'].name})", shown)

    def test_the_chosen_place_stays_chosen(self):
        for name in ("layer_reconciliation_report", "layer_budget_report", "layer_mortality_report"):
            with self.subTest(report=name):
                html = self.report(name, unit=self.one["branch"].pk).content.decode()
                self.assertRegex(html, rf'<option value="{self.one["branch"].pk}" selected>')


class AccessTests(TwoUnits):
    def held(self):
        group = Group.objects.create(name="unit one")
        LayerBranchAccess.objects.create(group=group).branches.set([self.one["branch"]])
        self.client.force_login(plain_user("held", [group]))
        cache.clear()

    def test_only_their_own_places_are_offered_and_anothers_names_nothing(self):
        self.held()
        reply = self.report("layer_mortality_report", unit=self.two["branch"].pk, shed=self.two["shed_a"].pk)
        self.assertEqual(reply.context["body_rows"], [])
        self.assertIn("Unit: not available", reply.context["criteria"])
        self.assertIn("Shed: not available", reply.context["criteria"])
        self.assertNotContains(reply, self.two["branch"].name)
        for name in ("units", "sheds"):
            rows = self.client.get(f"{BASE}/lookups/{name}/").json()["data"]
            self.assertTrue(rows, name)
            labels = " ".join(r["label"] for r in rows)
            self.assertNotIn(self.two["farm"].name, labels)
            self.assertNotIn(self.two["branch"].name, labels)

    def test_the_new_phone_choices_need_a_report_too(self):
        from user.models import GroupTabPermission

        group = Group.objects.create(name="no reports")
        GroupTabPermission.objects.create(group=group, tab_code="layer_daily_record_list", can_view=True)
        self.client.force_login(plain_user("clerk", [group]))
        cache.clear()
        for name in ("units", "sheds"):
            self.assertEqual(self.client.get(f"{BASE}/lookups/{name}/").status_code, 403, name)


class CostsStayWholeTests(SplitBase):
    """A flock on two farms: choosing one farm or the unit lists the flock with the same figures."""

    def test_a_place_never_divides_a_flocks_cost_or_profit(self):
        def line(**query):
            reply = self.client.get(reverse("layer_flock_profit_report"), query)
            return [row for row in reply.context["body_rows"] if row[0] == self.flock.name]

        whole = line()
        self.assertEqual(len(whole), 1)
        for query in ({"farm": self.a.pk}, {"farm": self.b.pk}, {"unit": self.w["branch"].pk}):
            with self.subTest(query=query):
                # the farm column and every figure, exactly as with no filter
                self.assertEqual(line(**query), whole)
