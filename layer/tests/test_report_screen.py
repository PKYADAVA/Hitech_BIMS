"""The report screens: filters with names, a heading that reads as a sentence, totals on top, and no error
page for a date typed wrongly into the address."""
from datetime import date

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from layer.registry import MODULE
from layer.tests import test_commercial
from layer.tests.factories import housed_world
from layer.tests.test_ui_audit_faults import ReportBase

REPORTS = [code for section in MODULE["sections"] if section["label"] == "Reports"
           for code, *_ in section["tabs"]]
REGISTERS = ["layer_daily_record_list", "layer_egg_collection_list", "layer_egg_sale_list"]
BAD = {"from": "yesterday", "to": "31-02-2026", "as_of": "2026-13-45"}


class WrongDateTests(ReportBase):
    def test_no_report_fails_on_a_date_that_is_not_a_date(self):
        self.days(2)
        flock = self.w["flock"].pk
        self.assertEqual(len(REPORTS), 19)
        for name in REPORTS:
            for query in (BAD, {"export": "json", **BAD}):
                with self.subTest(report=name, query=sorted(query)):
                    self.assertEqual(self.report(name, flock=flock, **query).status_code, 200)

    def test_no_register_fails_on_one_either(self):
        for name in REGISTERS:
            with self.subTest(register=name):
                self.assertEqual(self.client.get(reverse(name), BAD).status_code, 200)

    def test_a_wrong_date_is_left_out_and_the_heading_does_not_claim_it(self):
        self.days(2)
        reply = self.report(**{"from": "yesterday"})
        self.assertIn("Dates: all", reply.context["criteria"])
        self.assertEqual(reply.context["line_count"], 2)


class HeadingTests(ReportBase):
    def heading(self, name="layer_mortality_report", **query):
        return self.report(name, **query).context["criteria"]

    def test_dates_read_as_words_with_no_empty_blanks(self):
        for name in ("layer_mortality_report", "layer_placement_report", "layer_egg_grading_report",
                     "layer_sales_report"):
            with self.subTest(report=name):
                self.assertIn("Dates: all", self.heading(name))
                self.assertNotIn(": -", self.heading(name))
                self.assertIn("Dates: from 10-Mar-2026", self.heading(name, **{"from": "2026-03-10"}))
                self.assertIn("Dates: up to 12-Mar-2026", self.heading(name, to="2026-03-12"))
                self.assertIn("Dates: 10-Mar-2026 to 12-Mar-2026",
                              self.heading(name, **{"from": "2026-03-10", "to": "2026-03-12"}))

    def test_each_part_of_the_heading_is_set_apart(self):
        self.assertIn("Dates: all  |  Farm: All  |  Flock: All", self.heading())

    def test_an_as_of_date_is_always_a_real_date_written_one_way(self):
        today = f"As of: {timezone.localdate():%d-%b-%Y}"
        for name in ("layer_population_report", "layer_customer_outstanding_report"):
            with self.subTest(report=name):
                self.assertIn(today, self.heading(name))
                self.assertIn("As of: 28-Mar-2026", self.heading(name, as_of="2026-03-28"))

    def test_the_date_box_keeps_the_form_a_browser_needs(self):
        html = self.report("layer_population_report", as_of="2026-03-28").content.decode()
        self.assertIn('name="as_of" value="2026-03-28"', html)


class FilterBarTests(ReportBase):
    def test_every_filter_has_a_name_a_person_can_read(self):
        wanted = {"layer_mortality_report": ("Farm", "Flock", "From Date", "To Date"),
                  "layer_flock_register_report": ("Farm", "Breed", "Status"),
                  "layer_sales_report": ("Farm", "Customer", "From Date", "To Date"),
                  "layer_population_report": ("Farm", "As of Date")}
        for name, labels in wanted.items():
            html = self.report(name).content.decode()
            for label in labels:
                with self.subTest(report=name, label=label):
                    self.assertRegex(html, rf'<label class="form-label small mb-1" for="rf-\w+">{label}</label>')
            self.assertIn('href="?">Clear</a>', html, name)


class TotalsOnTopTests(ReportBase):
    def test_the_totals_stand_as_cards(self):
        self.days(3)
        html = self.report().content.decode()
        self.assertIn("Totals for all 3 rows", html)
        self.assertRegex(html, r'report-totals[\s\S]*?>Dead</div>\s*<div class="fs-5 fw-semibold text-break">3</div>')

    def test_one_farms_population_is_not_said_twice(self):
        self.assertEqual(self.report("layer_population_report").context["totals"], [("Live birds", 6000)])

    def test_bird_population_is_totalled_by_farm(self):
        other = housed_world()
        cards = dict(self.report("layer_population_report").context["totals"])
        self.assertEqual((cards["Live birds"], cards[f"Birds at {self.w['farm'].name}"],
                          cards[f"Birds at {other['farm'].name}"]), (12000, 6000, 6000))


class SalesCardTests(TestCase):
    # one egg sale of 700, 50 eggs returned, 10 spent hens sold and a receipt
    setUp = test_commercial.ReportAndPageTests.setUp

    def test_the_sales_register_shows_eggs_returns_hens_and_the_net(self):
        reply = self.client.get(reverse("layer_sales_report"))
        self.assertEqual([(label, str(value)) for label, value in reply.context["totals"]],
                         [("Eggs sold", "700"), ("Eggs returned", "50"), ("Spent hens sold", "10"),
                          ("Net amount", "4,450.00")])

    def test_the_exports_and_the_phone_keep_the_same_rows(self):
        data = self.client.get(reverse("layer_sales_report"), {"export": "json"}).json()
        self.assertEqual((len(data["rows"]), data["rows"][-1][0], data["rows"][-1][6]), (4, "Net", "4,450.00"))


class MethodNoteTests(ReportBase):
    def test_the_long_method_waits_behind_a_heading_on_screen(self):
        for name in ("layer_flock_profit_report", "layer_weekly_cost_report", "layer_weight_report"):
            with self.subTest(report=name):
                reply = self.report(name)
                self.assertContains(reply, "<summary>How this is worked out</summary>")
                self.assertNotIn(reply.context["method"], reply.context["criteria"])

    def test_exports_and_the_phone_still_carry_it(self):
        data = self.report("layer_flock_profit_report", export="json").json()
        self.assertIn("an allocation, not a measurement", data["criteria"])

    def test_a_report_with_nothing_to_explain_has_no_note(self):
        self.assertNotContains(self.report("layer_flock_register_report"), "How this is worked out")
        self.assertContains(self.report(), "How this is worked out")          # the Mortality total explains itself


class ColumnNameTests(ReportBase):
    def test_the_reconciliation_names_its_net_column_for_what_it_holds(self):
        headers = self.report("layer_reconciliation_report", flock=self.w["flock"].pk).context["headers"]
        self.assertIn("Other changes", headers)
        self.assertNotIn("In", headers)
